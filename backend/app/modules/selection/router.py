"""Selection 模块: 学生选题 + 教师/管理员审核.

并发控制(roadmap 八十三 / D27):
1. 一个流程实例(学年)一条 active 选题 → UNIQUE(cycle_id, active_flag) 数据库约束
2. 审核通过时 SELECT ... FOR UPDATE 锁题目行, 再用**锁定读**复查已通过人数。
   只锁行不够: REPEATABLE READ 下普通 SELECT COUNT(*) 读的是事务开始时的快照,
   两个并发审核会都看到"还差一个名额"从而超额录取。锁定读(SELECT ... FOR UPDATE)
   读最新已提交版本, 与行锁配合才能保证名额不被突破。
3. 状态变更全部走 state_machine.transition(SELECTION 表块), 条件更新 rowcount!=1 即失败。
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.exceptions import BusinessException, ConflictException, ResourceNotFoundException
from app.core.permissions import CurrentUser, require_admin, require_student, require_teacher
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.business import GraduationCycle, GraduationTopic, TopicSelection
from app.models.enums import BusinessType
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.shared import audit
from app.shared import state_machine as sm
from app.shared.events import add_review_record, now
from app.shared.progress import ProgressService
from app.shared.query import paginate
from app.shared.review_list import review_page
from app.shared.task_book_queue import needs_task_book
from app.shared.topic_capacity import close_if_full, pending_for_topic, released_by_capacity
from app.shared.topic_proposals import pending_proposals
from app.shared.workflow import GraduationWorkflowService
from app.shared.workflow_notifications import notify_workflow

router = APIRouter(prefix="/student/selections", tags=["Selection-Student"])
teacher_router = APIRouter(prefix="/teacher/selections", tags=["Selection-Teacher"])
admin_router = APIRouter(prefix="/admin/selections", tags=["Selection-Admin"])


class ApplyRequest(BaseModel):
    topic_id: int
    reason: str = Field(min_length=10, max_length=2000, description="选题理由")


REVIEW_DECISION = Literal["approve", "reject", "request_revision"]


class ReviewRequest(BaseModel):
    """审核请求体.

    decision 显式表达审核结论(与 stages 模块 P1-A 对齐), 不再靠"comment 是否为空"推断;
    缺省时按端点语义取值(approve 端点=approve, reject 端点=reject), 保持旧调用兼容。
    选题状态机只有 approve/reject 两个审核动作, 显式 request_revision 由业务层明确报错。
    """

    comment: str | None = Field(default=None, max_length=500)
    decision: REVIEW_DECISION | None = Field(
        default=None, description="审核结论: approve/reject; 选题不支持 request_revision")


def _selection_items(db: Session, selections: list[TopicSelection]) -> list[dict]:
    if not selections:
        return []
    teacher = aliased(SysUser)
    reviewer = aliased(SysUser)
    # 每个题目只汇总一次，不用当前搜索页的行数推断名额。仅用于展示，写入时仍锁定复查。
    topic_ids = {s.topic_id for s in selections}
    occupied = dict(db.execute(select(TopicSelection.topic_id, func.count()).where(
        TopicSelection.topic_id.in_(topic_ids), TopicSelection.active_flag == 1,
        TopicSelection.status == "APPROVED").group_by(TopicSelection.topic_id)).all())
    queued = dict(db.execute(select(TopicSelection.topic_id, func.count()).where(
        TopicSelection.topic_id.in_(topic_ids), *pending_for_topic()).group_by(TopicSelection.topic_id)).all())
    details = db.execute(
        _list_stmt().with_only_columns(
            TopicSelection.id, GraduationTopic.title.label("topic_title"), GraduationTopic.max_students,
            SysUser.real_name.label("student_name"), StudentProfile.student_no,
            teacher.real_name.label("teacher_name"), reviewer.real_name.label("reviewer_name"),
        )
        .outerjoin(TeacherProfile, TeacherProfile.id == TopicSelection.teacher_id)
        .outerjoin(teacher, teacher.id == TeacherProfile.user_id)
        .outerjoin(reviewer, reviewer.id == TopicSelection.reviewer_id)
        .where(TopicSelection.id.in_([s.id for s in selections]))
    ).mappings()
    info = {row["id"]: dict(row) for row in details}
    return [{
        **info[s.id], "cycle_id": s.cycle_id, "topic_id": s.topic_id,
        "remaining_slots": max(0, (info[s.id]["max_students"] or 0) - occupied.get(s.topic_id, 0)),
        "pending_for_topic": queued.get(s.topic_id, 0), "released_by_capacity": released_by_capacity(s),
        "teacher_id": s.teacher_id, "status": s.status, "student_reason": s.student_reason,
        "review_comment": s.review_comment, "review_time": s.review_time.isoformat() if s.review_time else None,
        "student_id": s.student_id, "created_at": s.created_at.isoformat() if s.created_at else None,
    } for s in selections]


def _selection_item(db: Session, s: TopicSelection) -> dict:
    return _selection_items(db, [s])[0]


# ---------- 列表过滤(§9/D10: 全量下推 SQL, 先过滤后分页) ----------

# keyword 模糊匹配三条路径: 学生姓名(real_name) / 学号(student_no) / 题目名(topic.title).
# 关联路径: topic_selection.student_id → student_profile.id → sys_user.id,
#           topic_selection.topic_id   → graduation_topic.id(最短路径, 不经 cycle).
KEYWORD_FIELDS = (SysUser.real_name, StudentProfile.student_no, GraduationTopic.title)


def _list_stmt():
    """教师/管理员列表基础语句: 学生姓名/学号/题目名既要展示也要能关键字过滤(§9)."""
    return (
        select(TopicSelection)
        .outerjoin(StudentProfile, StudentProfile.id == TopicSelection.student_id)
        .outerjoin(SysUser, SysUser.id == StudentProfile.user_id)
        .outerjoin(GraduationTopic, GraduationTopic.id == TopicSelection.topic_id)
        .order_by(TopicSelection.id.desc())
    )


def _approved_selection_ids(db: Session, topic_id: int) -> list[int]:
    """该题目已占用名额的选题 id —— **锁定读**, 读最新已提交版本(D27).

    不能用 select(func.count(...)): 聚合查询在 REPEATABLE READ 下走一致性快照,
    并发审核时两个事务都会读到"未满"; 锁定读(当前读)才能看到对方刚提交的 APPROVED 行。
    """
    return list(db.execute(
        select(TopicSelection.id).where(
            TopicSelection.topic_id == topic_id,
            TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1,
        ).with_for_update()
    ).scalars().all())


# ---------- 学生 ----------

@router.post("")
def apply_selection(body: ApplyRequest, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    from app.shared.cycle import academic_year_for, ensure_cycle
    from app.shared.task_policy import ensure_task_submission_open

    # 同一学生可能同时申请不同题目；先锁学生档案，串行复查资格并创建当年流程。
    student = db.execute(select(StudentProfile.id).where(StudentProfile.id == user.profile_id).with_for_update()).scalar_one_or_none()
    if student is None:
        raise ResourceNotFoundException("学生档案不存在")
    GraduationWorkflowService.require_can_apply_selection(db, user.profile_id)
    if db.scalar(pending_proposals().where(GraduationTopic.proposer_student_id == user.profile_id)):
        raise ConflictException("已有自拟题目待审批。如需改选普通题目，请先在题目中心撤回自拟申报。")

    # 选题时间窗校验(roadmap 八十五章"允许选题时间"): 以当前激活学年配置为准
    ProgressService.ensure_selection_window_open(db)
    ensure_task_submission_open(db, user.profile_id, "SELECTION", academic_year_for(db))

    topic = db.execute(
        select(GraduationTopic).where(
            GraduationTopic.id == body.topic_id,
            GraduationTopic.status == "PUBLISHED", GraduationTopic.origin != "STUDENT",
            GraduationTopic.deleted_at.is_(None),
        ).with_for_update()
    ).scalar_one_or_none()
    if topic is None:
        raise ResourceNotFoundException("题目不存在或未发布")

    # 名额复查用锁定读, 不用快照聚合(D27)
    if len(_approved_selection_ids(db, topic.id)) >= topic.max_students:
        raise BusinessException("该题目名额已满")

    # 选题时即建立当前学年流程实例, 选题/材料/答辩全部归属该实例
    cycle = ensure_cycle(db, user.profile_id)

    # 将本流程实例内旧的 REJECTED/CANCELLED active 记录归档(active_flag → NULL), 并先 flush 释放唯一约束
    old = db.execute(
        select(TopicSelection).where(TopicSelection.cycle_id == cycle.id, TopicSelection.active_flag == 1).with_for_update()
    ).scalars().all()
    for o in old:
        if o.status not in ("REJECTED", "CANCELLED"):
            raise ConflictException("您已有进行中的选题申请, 请勿重复提交")
        o.active_flag = None
    if old:
        db.flush()

    # 新建对象以业务初始态落库(与 stages/engine 新建报告的先例一致), 随后由 transition 留痕
    selection = TopicSelection(
        student_id=user.profile_id, cycle_id=cycle.id, topic_id=topic.id, teacher_id=topic.teacher_id,
        status="PENDING", student_reason=body.reason, active_flag=1,
    )
    try:
        db.add(selection)
        db.flush()
        sm.transition(db, sm.SELECTION, selection, "submit", user, comment=body.reason)
        notify_workflow(db, teacher_id=topic.teacher_id, category="REVIEW_RESULT",
                        title=f"新选题申请: {topic.title}",
                        content=f"学生 {user.real_name} 申请选择您的题目, 请及时审核",
                        business_type=BusinessType.TOPIC_SELECTION.value, business_id=selection.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException("您已有进行中的选题申请, 请勿重复提交") from exc
    return ResponseUtil.success({"id": selection.id}, message="选题申请已提交,等待教师审核")


@router.get("")
def my_selections(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    from app.shared.cycle import academic_year_for, get_active_cycle

    cycle = get_active_cycle(db, user.profile_id)
    current_year = academic_year_for(db)
    rows = db.execute(
        select(TopicSelection).where(TopicSelection.student_id == user.profile_id).order_by(TopicSelection.id.desc())
    ).scalars().all()
    return ResponseUtil.success([
        {**item, "is_current": bool(cycle and s.cycle_id == cycle.id and s.active_flag == 1),
         "blocks_application": bool(cycle and cycle.academic_year == current_year and s.cycle_id == cycle.id
                                    and s.active_flag == 1 and s.status in ("PENDING", "APPROVED"))}
        for s, item in zip(rows, _selection_items(db, rows), strict=True)
    ])


@router.post("/{selection_id}/cancel")
def cancel_selection(selection_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    s = db.get(TopicSelection, selection_id)
    if s is None or s.student_id != user.profile_id:
        raise ResourceNotFoundException("选题记录不存在")
    if s.status != "PENDING":
        raise BusinessException("仅待审核状态可撤销")
    sm.transition(db, sm.SELECTION, s, "cancel", user, comment="学生撤销申请")
    s.active_flag = None
    # cancel 不在 state_machine._RECORD_ACTIONS 里, 撤销留痕由业务层补齐
    add_review_record(db, business_type=BusinessType.TOPIC_SELECTION.value, business_id=s.id,
                      student_id=s.student_id, reviewer_id=user.id, reviewer_role=user.role,
                      action="RETURN", before_status="PENDING", after_status="CANCELLED",
                      comment="学生撤销申请")
    db.commit()
    return ResponseUtil.success(message="已撤销选题申请")


# ---------- 教师审核 ----------

@teacher_router.get("")
def teacher_selections(status: str | None = None, keyword: str | None = None,
                       date_from: str | None = None, date_to: str | None = None,
                       page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                       user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db),
                       record_id: int | None = None, include_summary: bool = False, pending_first: bool = False):
    """教师选题审核列表.

    - keyword: 模糊匹配 学生姓名 / 学号 / 题目名(OR, 见 KEYWORD_FIELDS);
    - date_from / date_to: 按**申请提交时间** `topic_selection.created_at` 过滤
      (纯日期含当日整日, 带时刻按精确时刻比较; 非法日期 → 40002);
    - 归属约束始终生效: 只返回 teacher_id == 当前教师 的记录, 关键字/日期不会绕过它;
    - 过滤与分页全部在 SQL 内完成, total 是过滤后的总数(先过滤后分页).
    """
    filters = [TopicSelection.teacher_id == user.profile_id]
    if record_id is not None:
        filters.append(TopicSelection.id == record_id)
    return ResponseUtil.success(review_page(
        db, _list_stmt(), TopicSelection, _selection_items, filters=filters,
        page=page, page_size=page_size, status=status, keyword=keyword, keyword_fields=KEYWORD_FIELDS,
        timestamp=TopicSelection.created_at, date_from=date_from, date_to=date_to,
        include_summary=include_summary, pending_first=pending_first, pending="PENDING",
    ))


def _review_selection(db: Session, selection_id: int, user: CurrentUser,
                       decision: str, comment: str | None) -> dict:
    """审核核心: 行锁 + 名额锁定读复查 + state_machine 转移(允许 ADMIN 代审, 教师仅限本人题目).

    decision 为显式三值语义: approve / reject / request_revision。
    SELECTION 表块只有 approve/reject, 因此 request_revision 在这里给出明确业务错误,
    不用"猜"的方式降级(§4, D7)。
    """
    if decision == "request_revision":
        raise BusinessException("选题审核不支持 request_revision 结论, 请使用 reject(驳回后学生可重新申请)")
    if decision not in ("approve", "reject"):
        raise BusinessException("审核结论非法")
    approve = decision == "approve"
    s = db.get(TopicSelection, selection_id)
    if s is None:
        raise ResourceNotFoundException("选题记录不存在")
    if user.role != "ADMIN" and s.teacher_id != user.profile_id:
        raise BusinessException("只能审核自己题目的选题申请")
    if released_by_capacity(s):
        raise ConflictException("该题目名额已满，申请已自动结束")
    if s.status != "PENDING" or s.active_flag != 1:
        raise BusinessException("该申请已被处理")
    released = 0

    if approve:
        # 锁题目行 + 锁定读复查名额, 防止并发下超额通过(D27)
        topic = GraduationWorkflowService.get_topic_with_lock(db, s.topic_id)
        approved = len(_approved_selection_ids(db, topic.id))
        if approved >= topic.max_students:
            db.rollback()
            raise BusinessException("该题目名额已满, 无法通过")
        sm.transition(db, sm.SELECTION, s, "approve", user, comment=comment)
        s.reviewer_id = user.id
        s.review_time = now()
        GraduationWorkflowService.on_selection_approved(db, s)
        released = close_if_full(db, topic, approved + 1, user)
        message = "选题申请已通过"
    else:
        sm.transition(db, sm.SELECTION, s, "reject", user, comment=comment)
        s.reviewer_id = user.id
        s.review_time = now()
        s.active_flag = None  # 驳回后归档, 允许学生重新选题
        message = "选题申请已驳回"

    topic = db.get(GraduationTopic, s.topic_id)
    notify_workflow(db, student_id=s.student_id, category="REVIEW_RESULT",
                    title=f"选题审核结果: {topic.title if topic else ''}",
                    content=f"{'通过' if approve else '驳回'}。审核意见: {comment or '无'}",
                    business_type=BusinessType.TOPIC_SELECTION.value, business_id=s.id)
    task_cycle = s.cycle_id if approve and needs_task_book(db, s) else None
    if task_cycle and user.role == "ADMIN":
        notify_workflow(db, teacher_id=s.teacher_id, title="教务已通过选题，请下发任务书",
                        content="请上传任务书，预览核对后下发。学生签收后才能上传开题报告。",
                        business_type="TASK_BOOK_CYCLE", business_id=task_cycle)
    db.commit()
    return {"id": s.id, "status": s.status, "message": message, "released_count": released,
            "next_task_cycle": task_cycle if user.role == "TEACHER" else None}


@teacher_router.post("/{selection_id}/approve")
def approve_selection(selection_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_teacher),
                      db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "approve"
    return ResponseUtil.success(_review_selection(db, selection_id, user, decision, body.comment))


@teacher_router.post("/{selection_id}/reject")
def reject_selection(selection_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_teacher),
                     db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "reject"
    return ResponseUtil.success(_review_selection(db, selection_id, user, decision, body.comment))


# ---------- 管理员全局 ----------

@admin_router.get("")
def admin_selections(status: str | None = None, keyword: str | None = None,
                     date_from: str | None = None, date_to: str | None = None,
                     page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                     _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db),
                     record_id: int | None = None, include_summary: bool = False, pending_first: bool = False):
    """管理员全局选题列表(与 teacher_selections 同口径, 无归属约束).

    - keyword: 模糊匹配 学生姓名 / 学号 / 题目名(OR, 见 KEYWORD_FIELDS);
    - date_from / date_to: 按**申请提交时间** `topic_selection.created_at` 过滤;
    - 过滤与分页全部在 SQL 内完成, total 是过滤后的总数(先过滤后分页).
    """
    filters = []
    if record_id is not None:
        filters.append(TopicSelection.id == record_id)
    return ResponseUtil.success(review_page(
        db, _list_stmt(), TopicSelection, _selection_items, filters=filters,
        page=page, page_size=page_size, status=status, keyword=keyword, keyword_fields=KEYWORD_FIELDS,
        timestamp=TopicSelection.created_at, date_from=date_from, date_to=date_to,
        include_summary=include_summary, pending_first=pending_first, pending="PENDING",
    ))


@admin_router.post("/{selection_id}/approve")
def admin_approve(selection_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_admin),
                  db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "approve"
    return ResponseUtil.success(_review_selection(db, selection_id, user, decision, body.comment))


@admin_router.post("/{selection_id}/reject")
def admin_reject(selection_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_admin),
                 db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "reject"
    return ResponseUtil.success(_review_selection(db, selection_id, user, decision, body.comment))


class AllocateSelectionRequest(BaseModel):
    student_id: int
    topic_id: int
    reason: str | None = Field(default=None, max_length=500)


@admin_router.get("/unassigned-students")
def admin_unassigned_students(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: str | None = None,
    college_id: int | None = None,
    major_id: int | None = None,
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """查询当前学年尚未最终确定选题(无 APPROVED 生效选题)的在籍学生."""
    from app.shared.cycle import academic_year_for

    year = academic_year_for(db)
    approved_student_ids = (
        select(TopicSelection.student_id)
        .join(GraduationCycle, GraduationCycle.id == TopicSelection.cycle_id)
        .where(
            GraduationCycle.academic_year == year,
            TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1,
        )
    )
    conds = [
        SysUser.role == "STUDENT",
        SysUser.status == 1,
        SysUser.deleted_at.is_(None),
        StudentProfile.deleted_at.is_(None),
        StudentProfile.id.notin_(approved_student_ids),
    ]
    if college_id is not None:
        conds.append(StudentProfile.college_id == college_id)
    if major_id is not None:
        conds.append(StudentProfile.major_id == major_id)

    stmt = (
        select(StudentProfile)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .order_by(StudentProfile.id.asc())
    )
    rows, total = paginate(
        db, stmt, page=page, size=page_size, filters=conds,
        keyword=keyword, keyword_fields=(SysUser.real_name, StudentProfile.student_no, SysUser.username),
    )

    proposals = {t.proposer_student_id: t.title for t in db.scalars(pending_proposals().where(
        GraduationTopic.proposer_student_id.in_([sp.id for sp in rows])))} if rows else {}
    items = []
    for sp in rows:
        u = db.get(SysUser, sp.user_id)
        college_name = db.scalar(select(College.name).where(College.id == sp.college_id)) if sp.college_id else None
        major_name = db.scalar(select(Major.name).where(Major.id == sp.major_id)) if sp.major_id else None
        pending = db.execute(
            select(TopicSelection.id, GraduationTopic.title)
            .join(GraduationCycle, GraduationCycle.id == TopicSelection.cycle_id)
            .join(GraduationTopic, GraduationTopic.id == TopicSelection.topic_id)
            .where(
                GraduationCycle.academic_year == year,
                TopicSelection.student_id == sp.id,
                TopicSelection.status == "PENDING",
                TopicSelection.active_flag == 1,
            )
        ).first()
        items.append({
            "student_id": sp.id,
            "user_id": sp.user_id,
            "student_name": u.real_name if u else None,
            "student_no": sp.student_no,
            "grade": sp.grade,
            "college_id": sp.college_id,
            "college_name": college_name,
            "major_id": sp.major_id,
            "major_name": major_name,
            "pending_proposal_title": proposals.get(sp.id),
            "has_pending_selection": pending is not None,
            "pending_topic_title": pending.title if pending else None,
        })
    return ResponseUtil.page(items, total, page, page_size)


@admin_router.post("/allocate")
def admin_allocate_selection(body: AllocateSelectionRequest, user: CurrentUser = Depends(require_admin),
                             db: Session = Depends(get_db)):
    """教务管理员对未选题学生进行调剂分配: 直接立项生效并通知师生双方."""
    from app.shared.cycle import ensure_cycle

    sp = db.execute(
        select(StudentProfile).where(
            StudentProfile.id == body.student_id, StudentProfile.deleted_at.is_(None)
        ).with_for_update()
    ).scalar_one_or_none()
    if sp is None:
        raise ResourceNotFoundException("学生档案不存在")
    if db.scalar(pending_proposals().where(GraduationTopic.proposer_student_id == sp.id)):
        raise ConflictException("学生有待审的自拟申报，请先由导师处理或学生撤回，再调剂选题。")
    student_user = db.get(SysUser, sp.user_id)
    if student_user is None or student_user.deleted_at is not None or student_user.status != 1:
        raise BusinessException("该学生账号已停用或不存在")

    topic = db.execute(
        select(GraduationTopic).where(
            GraduationTopic.id == body.topic_id,
            GraduationTopic.status == "PUBLISHED", GraduationTopic.origin != "STUDENT",
            GraduationTopic.deleted_at.is_(None),
        ).with_for_update()
    ).scalar_one_or_none()
    if topic is None:
        raise ResourceNotFoundException("目标题目不存在或未处于已发布状态")

    approved = len(_approved_selection_ids(db, topic.id))
    if approved >= topic.max_students:
        raise BusinessException("目标题目名额已满, 请选择其他有余量的题目")

    cycle = ensure_cycle(db, sp.id)
    existing = db.execute(
        select(TopicSelection).where(
            TopicSelection.cycle_id == cycle.id, TopicSelection.active_flag == 1
        ).with_for_update()
    ).scalars().all()
    for o in existing:
        if o.status == "APPROVED":
            raise ConflictException("该学生当前学年已完成选题, 无需调剂")
        if o.status == "PENDING":
            sm.transition(db, sm.SELECTION, o, "reject", user, comment="教务管理员调剂分配，覆盖原待审申请")
            o.reviewer_id = user.id
            o.review_time = now()
        o.active_flag = None
    if existing:
        db.flush()

    note = (body.reason or "").strip() or "教务管理员未选题调剂分配"
    sel = TopicSelection(
        student_id=sp.id,
        cycle_id=cycle.id,
        topic_id=topic.id,
        teacher_id=topic.teacher_id,
        status="PENDING",
        student_reason=note,
        active_flag=1,
    )
    db.add(sel)
    db.flush()
    sm.transition(db, sm.SELECTION, sel, "approve", user, comment=note)
    sel.reviewer_id = user.id
    sel.review_time = now()
    GraduationWorkflowService.on_selection_approved(db, sel)
    released = close_if_full(db, topic, approved + 1, user)
    notify_workflow(
        db, student_id=sp.id, category="REVIEW_RESULT",
        title=f"教务选题调剂通知: {topic.title}",
        content=f"教务管理员已为您调剂分配题目「{topic.title}」。说明：{note}",
        business_type=BusinessType.TOPIC_SELECTION.value, business_id=sel.id,
    )
    needs_book = needs_task_book(db, sel)
    notify_workflow(
        db, teacher_id=topic.teacher_id, category="REVIEW_RESULT",
        title=f"教务调剂学生通知: {student_user.real_name}",
        content=f"教务管理员已将学生 {student_user.real_name}({sp.student_no}) 调剂至您的题目「{topic.title}」。说明：{note}",
        business_type="TASK_BOOK_CYCLE" if needs_book else BusinessType.TOPIC_SELECTION.value,
        business_id=sel.cycle_id if needs_book else sel.id,
    )
    audit.record(
        db, user, "SELECTION", "ALLOCATE_SELECTION", commit=False,
        detail={"selection_id": sel.id, "student_id": sp.id, "topic_id": topic.id, "reason": note},
    )
    db.commit()
    return ResponseUtil.success({**_selection_item(db, sel), "released_count": released}, message="调剂分配成功")
