"""阶段任务模块(roadmap P1.1): 按学年发布任务, 学生首页展示待办/逾期/提交状态.

任务范围(学年/学院/专业/班级)与服务端材料状态匹配; 修改版本化留痕。
"""
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import CurrentUser, require_student, require_teacher_or_admin
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.business import FinalDefense, GraduationCycle, GraduationMaterial, MidtermReport, OpeningReport
from app.models.defense import StageTask, StageTaskVersion
from app.models.enums import ProcessStage
from app.models.user import StudentProfile, SysUser
from app.shared import state_machine as sm
from app.shared.events import now, push_notification
from app.shared.lifecycle import build_full_lifecycle
from app.shared.query import paginate
from app.shared.task_policy import tasks_for_student
from app.shared.workflow import GraduationWorkflowService

router = APIRouter(tags=["StageTask"])

STAGE_CN = {s.value: v for s, v in {
    ProcessStage.SELECTION: "选题",
    ProcessStage.OPENING: "开题报告",
    ProcessStage.MIDTERM: "中期材料",
    ProcessStage.FINAL: "终期材料",
    ProcessStage.MATERIAL: "毕业材料",
}.items()}

# 阶段 → 该阶段流程材料模型(用于服务端匹配提交/审核状态)
_STAGE_MODEL = {
    "OPENING": OpeningReport,
    "MIDTERM": MidtermReport,
    "FINAL": FinalDefense,
    "MATERIAL": GraduationMaterial,
}
_TASK_FIELDS = ["academic_year", "stage", "title", "description", "requirements_json",
                "opens_at", "due_at", "late_policy", "college_id", "major_id", "class_id", "status"]


class TaskCreate(BaseModel):
    academic_year: str = Field(min_length=4, max_length=32)
    stage: str = Field(pattern="^(SELECTION|OPENING|MIDTERM|FINAL|MATERIAL)$")
    title: str = Field(min_length=2, max_length=255)
    description: str | None = None
    requirements: list[str] = Field(default_factory=list, description="所需材料清单")
    opens_at: str | None = None
    due_at: str | None = None
    late_policy: str = Field(default="ALLOW", pattern="^(ALLOW|DENY)$")
    college_id: int | None = None
    major_id: int | None = None
    class_id: int | None = None
    # D59: status 不再是"请求体想赋什么就赋什么"的目标状态, 而是创建动作语义:
    # 缺省/DRAFT = 建为草稿; PUBLISHED = 建为草稿后立刻经 state_machine.transition 发布。
    # 之后的发布/关闭只能走 POST /stage-tasks/{id}/publish|close。
    status: str | None = Field(default=None, pattern="^(DRAFT|PUBLISHED)$",
                               description="兼容字段: PUBLISHED=创建后立即发布(内部仍走状态机)")


class TaskPatch(TaskCreate):
    pass


def _parse_dt(v: str | None):
    from app.modules.schedule.router import to_naive

    return to_naive(v, "task")


def _task_times(body: TaskCreate):
    start, end = _parse_dt(body.opens_at), _parse_dt(body.due_at)
    if start and end and start >= end:
        raise BusinessException("任务开放时间必须早于截止时间", 40002)
    return start, end


def _task_item(t: StageTask) -> dict:
    return {
        "id": t.id, "academic_year": t.academic_year, "stage": t.stage, "stage_cn": STAGE_CN.get(t.stage, t.stage),
        "title": t.title, "description": t.description,
        "requirements": json.loads(t.requirements_json) if t.requirements_json else [],
        "opens_at": t.opens_at.isoformat() if t.opens_at else None,
        "due_at": t.due_at.isoformat() if t.due_at else None,
        "late_policy": t.late_policy,
        "college_id": t.college_id, "major_id": t.major_id, "class_id": t.class_id,
        "status": t.status, "current_version": t.current_version,
        "allowed_actions": sm.allowed_actions(sm.STAGE_TASK, t.status),
        "can_remind": t.status == "PUBLISHED",
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


@router.get("/stage-tasks")
def list_tasks(academic_year: str | None = None, stage: str | None = None, status: str | None = None,
               page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
               user: CurrentUser = Depends(require_teacher_or_admin), db: Session = Depends(get_db)):
    """教师与管理员查看任务配置; require_teacher 放行 TEACHER/ADMIN."""
    conds = []
    if user.role == "TEACHER":
        conds.append(StageTask.created_by == user.id)
    if academic_year:
        conds.append(StageTask.academic_year == academic_year)
    if stage:
        conds.append(StageTask.stage == stage)
    if status:
        conds.append(StageTask.status == status)
    rows, total = paginate(db, select(StageTask).order_by(StageTask.id.desc()),
                           page=page, size=page_size, filters=conds)
    return ResponseUtil.page([_task_item(t) for t in rows], total, page, page_size)


def _ensure_task_writable(t: StageTask, user: CurrentUser) -> None:
    """D58: 阶段任务的对象级权限——教师只能改自己创建的任务, 管理员不受限."""
    if user.role == "ADMIN":
        return
    if t.created_by is None or t.created_by != user.id:
        raise PermissionDeniedException("无权修改该任务(仅创建人与管理员可操作)")


def _load_task(db: Session, task_id: int, user: CurrentUser) -> StageTask:
    t = db.get(StageTask, task_id)
    if t is None:
        raise ResourceNotFoundException("任务不存在")
    _ensure_task_writable(t, user)
    return t


@router.post("/stage-tasks")
def create_task(body: TaskCreate, user: CurrentUser = Depends(require_teacher_or_admin), db: Session = Depends(get_db)):
    opens_at, due_at = _task_times(body)
    t = StageTask(
        academic_year=body.academic_year, stage=body.stage, title=body.title,
        description=body.description,
        requirements_json=json.dumps(body.requirements, ensure_ascii=False) if body.requirements else None,
        opens_at=opens_at, due_at=due_at,
        late_policy=body.late_policy, college_id=body.college_id, major_id=body.major_id,
        class_id=body.class_id, status="DRAFT", created_by=user.id, current_version=1,
    )
    db.add(t)
    db.flush()
    if body.status == "PUBLISHED":
        # 兼容旧请求体: 发布只能经状态机, 不接受直接赋值 status
        sm.transition(db, sm.STAGE_TASK, t, "publish", user)
    db.commit()
    return ResponseUtil.success(_task_item(t),
                                message="任务已发布" if t.status == "PUBLISHED" else "任务已创建")


@router.put("/stage-tasks/{task_id}")
def update_task(task_id: int, body: TaskPatch, user: CurrentUser = Depends(require_teacher_or_admin),
                db: Session = Depends(get_db)):
    """修改任务: 版本化保存修改前快照(docs §4 stage_task 版本化修改).

    D58: 只有创建人与管理员可改(教师互相改写是越权);
    D59: 本接口不动 status, 发布/关闭走 /publish、/close 两个动作端点。
    """
    t = _load_task(db, task_id, user)
    opens_at, due_at = _task_times(body)
    snapshot = {f: getattr(t, f).isoformat() if isinstance(getattr(t, f), datetime) else getattr(t, f)
                for f in _TASK_FIELDS}
    db.add(StageTaskVersion(task_id=t.id, version_no=t.current_version,
                            snapshot_json=json.dumps(snapshot, ensure_ascii=False, default=str),
                            changed_by=user.id))
    t.title = body.title
    t.academic_year = body.academic_year
    t.stage = body.stage
    t.description = body.description
    t.requirements_json = json.dumps(body.requirements, ensure_ascii=False) if body.requirements else None
    t.opens_at = opens_at
    t.due_at = due_at
    t.late_policy = body.late_policy
    t.college_id = body.college_id
    t.major_id = body.major_id
    t.class_id = body.class_id
    t.current_version += 1
    db.commit()
    return ResponseUtil.success(_task_item(t), message="任务已更新并留痕")


@router.get("/stage-tasks/{task_id}/versions")
def task_versions(task_id: int, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                  user: CurrentUser = Depends(require_teacher_or_admin), db: Session = Depends(get_db)):
    """D60: 版本历史分页(先校验任务归属, 再 SQL 层 count 取页)."""
    _load_task(db, task_id, user)
    rows, total = paginate(
        db,
        select(StageTaskVersion).where(StageTaskVersion.task_id == task_id)
        .order_by(StageTaskVersion.id.desc()),
        page=page, size=page_size,
    )
    return ResponseUtil.page([{
        "version_no": v.version_no, "snapshot": json.loads(v.snapshot_json),
        "created_at": v.created_at.isoformat() if v.created_at else None,
    } for v in rows], total, page, page_size)


@router.post("/stage-tasks/{task_id}/publish")
def publish_task(task_id: int, user: CurrentUser = Depends(require_teacher_or_admin),
                 db: Session = Depends(get_db)):
    """D59: DRAFT → PUBLISHED(发布只经 state_machine.transition)."""
    t = _load_task(db, task_id, user)
    sm.transition(db, sm.STAGE_TASK, t, "publish", user)
    db.commit()
    return ResponseUtil.success(_task_item(t), message="任务已发布")


@router.post("/stage-tasks/{task_id}/close")
def close_task(task_id: int, user: CurrentUser = Depends(require_teacher_or_admin),
               db: Session = Depends(get_db)):
    """D59: PUBLISHED → CLOSED(截止/撤回入口; 关闭后学生待办不再展示, 历史留痕保留)."""
    t = _load_task(db, task_id, user)
    sm.transition(db, sm.STAGE_TASK, t, "close", user)
    db.commit()
    return ResponseUtil.success(_task_item(t), message="任务已关闭")


class TaskReminder(BaseModel):
    model_config = {"str_strip_whitespace": True}
    content: str = Field(min_length=2, max_length=2000)


@router.post("/stage-tasks/{task_id}/remind")
def remind_task(task_id: int, body: TaskReminder,
                user: CurrentUser = Depends(require_teacher_or_admin), db: Session = Depends(get_db)):
    """向适用且仍需学生操作的任务接收人发送站内提醒，教师仅限本人指导学生。"""
    from app.models.business import TopicSelection
    from app.models.system import Reminder
    from app.models.user import TeacherProfile
    from app.shared import audit
    from app.shared.cycle import academic_year_for

    task = _load_task(db, task_id, user)
    if task.status != "PUBLISHED":
        raise BusinessException("仅已发布任务可提醒学生", 40003)

    candidates = select(StudentProfile, SysUser).join(SysUser, SysUser.id == StudentProfile.user_id).where(
        SysUser.role == "STUDENT", SysUser.status == 1, SysUser.deleted_at.is_(None),
        StudentProfile.deleted_at.is_(None),
    )
    if task.college_id is not None:
        candidates = candidates.where(StudentProfile.college_id == task.college_id)
    if task.major_id is not None:
        candidates = candidates.where(StudentProfile.major_id == task.major_id)
    if task.class_id is not None:
        candidates = candidates.where(StudentProfile.class_id == task.class_id)

    # 与 task_policy.tasks_for_student 同口径: 教师创建的任务只作用于该教师同学年指导学生
    creator_teacher_id: int | None = None
    if task.created_by is not None:
        creator = db.get(SysUser, task.created_by)
        if creator is not None and creator.role != "ADMIN":
            creator_teacher_id = db.execute(
                select(TeacherProfile.id).where(TeacherProfile.user_id == creator.id)
            ).scalar_one_or_none()
            if creator_teacher_id is None:
                audit.record(db, user, "TASK", "REMIND_TASK", commit=False,
                             detail={"task_id": task.id, "sent": 0})
                db.commit()
                return ResponseUtil.success({"sent": 0}, message="已向 0 名学生发送提醒")
            candidates = candidates.where(StudentProfile.id.in_(
                select(GraduationCycle.student_id).where(
                    GraduationCycle.teacher_id == creator_teacher_id,
                    GraduationCycle.status == "ACTIVE",
                    GraduationCycle.academic_year == task.academic_year,
                )
            ))
    if user.role == "TEACHER":
        own_students = select(GraduationCycle.student_id).where(
            GraduationCycle.teacher_id == user.profile_id, GraduationCycle.status == "ACTIVE",
            GraduationCycle.academic_year == task.academic_year)
        candidates = candidates.where(StudentProfile.id.in_(own_students))

    student_rows = db.execute(candidates).all()
    if not student_rows:
        audit.record(db, user, "TASK", "REMIND_TASK", commit=False,
                     detail={"task_id": task.id, "sent": 0})
        db.commit()
        return ResponseUtil.success({"sent": 0}, message="已向 0 名学生发送提醒")

    default_year = academic_year_for(db)
    student_ids = [s.id for s, _ in student_rows]
    # 每个学生取最新一条 ACTIVE 流程实例(与 get_active_cycle 同序)
    cycle_by_student: dict[int, GraduationCycle] = {}
    for cyc in db.execute(
        select(GraduationCycle)
        .where(GraduationCycle.student_id.in_(student_ids), GraduationCycle.status == "ACTIVE")
        .order_by(GraduationCycle.id.desc())
    ).scalars().all():
        cycle_by_student.setdefault(cyc.student_id, cyc)

    # 批量读取当前阶段状态, 替代逐生 get_stage_snapshot
    cycle_ids = [c.id for c in cycle_by_student.values() if c.academic_year == task.academic_year]
    done_cycle_ids: set[int] = set()
    if cycle_ids:
        if task.stage == "SELECTION":
            done_cycle_ids = set(db.execute(
                select(TopicSelection.cycle_id).where(
                    TopicSelection.cycle_id.in_(cycle_ids),
                    TopicSelection.active_flag == 1,
                    TopicSelection.status.in_(("APPROVED", "SUBMITTED", "PENDING")),
                )
            ).scalars().all())
        else:
            model = _STAGE_MODEL[task.stage]
            done_cycle_ids = set(db.execute(
                select(model.cycle_id).where(
                    model.cycle_id.in_(cycle_ids),
                    model.status.in_(("APPROVED", "SUBMITTED", "PENDING")),
                )
            ).scalars().all())

    sent = 0
    title = f"任务提醒：{task.title}"[:255]
    for student, account in student_rows:
        cyc = cycle_by_student.get(student.id)
        student_year = cyc.academic_year if cyc is not None else default_year
        if student_year != task.academic_year:
            continue
        if cyc is not None and cyc.id in done_cycle_ids:
            continue
        db.add(Reminder(sender_id=user.id, receiver_id=account.id, student_id=student.id,
                        title=title, content=body.content,
                        related_business_type="STAGE_TASK", related_business_id=task.id))
        push_notification(db, user_id=account.id, type="REMINDER", title=title, content=body.content,
                          business_type="STAGE_TASK", business_id=task.id)
        sent += 1
    audit.record(db, user, "TASK", "REMIND_TASK", commit=False,
                 detail={"task_id": task.id, "sent": sent})
    db.commit()
    return ResponseUtil.success({"sent": sent}, message=f"已向 {sent} 名学生发送提醒")


@router.get("/stage-tasks/mine")
def my_tasks(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    """学生待办: 匹配学年与适用范围, 携带该阶段材料的服务端提交/审核状态与逾期标记."""
    year, rows = tasks_for_student(db, user.profile_id)
    if not rows:
        return ResponseUtil.success({"academic_year": year, "tasks": [], "refresh_after_seconds": None})
    snap = GraduationWorkflowService.get_stage_snapshot(db, user.profile_id)
    lifecycle = build_full_lifecycle(db, user.profile_id, stage_snapshot=snap)
    action = lifecycle["next_action"]
    steps = {s["key"]: s for s in lifecycle["steps"]}
    material_of_stage = {"OPENING": snap["opening"], "MIDTERM": snap["midterm"],
                         "FINAL": snap["final"], "MATERIAL": snap["material"]}
    sel = snap["selection"]

    current = now()
    boundaries = []
    tasks = []
    for t in rows:
        if t.stage == "SELECTION":
            m_status = sel.status if sel else "NOT_SELECTED"
            m_submitted = sel.created_at if sel else None
            m_reviewed = sel.review_time if sel else None
            m_comment = sel.review_comment if sel else None
            done = bool(sel and sel.status == "APPROVED")
        else:
            m = material_of_stage[t.stage]
            m_status = m.status if m else "NOT_SUBMITTED"
            m_submitted = m.submitted_at if m else None
            m_reviewed = m.reviewed_at if m else None
            m_comment = m.review_comment if m else None
            done = bool(m and m.status == "APPROVED")

        step = steps[t.stage]
        if t.stage == "SELECTION" and not sel and step["status"] == "PENDING":
            m_status = "PENDING"
        submitted_for_review = m_status in ("SUBMITTED", "PENDING")
        # 迟交是已发生的事实。学生提交后，下一步属于审核人，不再计为待补交。
        submitted_late = bool(t.due_at and m_submitted and m_submitted > t.due_at and (submitted_for_review or done))
        not_opened = bool(t.opens_at and current < t.opens_at and not (done or submitted_for_review))
        if done:
            state = "DONE"
        elif submitted_for_review:
            state = "IN_REVIEW"
        elif step["locked"] or not_opened:
            state = "WAITING"
        elif t.due_at and current > t.due_at:
            state = "OVERDUE"
        else:
            state = "TODO"
        if not done and not submitted_for_review:
            boundaries.extend(at for at in (t.opens_at, t.due_at) if at and at >= current)
        # 待办未解锁时指向真正的前置操作；已完成或待审的材料始终能查看。
        task_action = None
        if not done and not submitted_for_review and (step["current"] or step["locked"]):
            task_action = action
        tasks.append({
            "id": t.id, "stage": t.stage, "stage_cn": STAGE_CN.get(t.stage, t.stage),
            "title": t.title, "description": t.description,
            "requirements": json.loads(t.requirements_json) if t.requirements_json else [],
            "opens_at": t.opens_at.isoformat() if t.opens_at else None,
            "due_at": t.due_at.isoformat() if t.due_at else None,
            "late_policy": t.late_policy,
            "material_status": m_status,
            "material_status_cn": _status_cn(m_status),
            "submitted_at": m_submitted.isoformat() if m_submitted else None,
            "reviewed_at": m_reviewed.isoformat() if m_reviewed else None,
            "review_comment": m_comment,
            "done": done, "overdue": state == "OVERDUE", "not_opened": not_opened,
            "work_state": state, "submitted_late": submitted_late,
            "waiting_reason": step.get("block_reason") if state == "WAITING" else None,
            "action": task_action or {"route": step["route"], "cta_label": "查看进度" if submitted_for_review else "查看材料"},
        })
    refresh = int((min(boundaries) - current).total_seconds()) + 1 if boundaries else None
    return ResponseUtil.success({"academic_year": year, "tasks": tasks, "refresh_after_seconds": refresh})


def _status_cn(s: str) -> str:
    return {
        "NOT_SUBMITTED": "未提交", "NOT_SELECTED": "未选题", "DRAFT": "草稿", "PENDING": "待审核",
        "SUBMITTED": "已提交待审核", "APPROVED": "已通过", "REJECTED": "已驳回", "RESUBMIT_REQUIRED": "需重新提交",
    }.get(s, s)
