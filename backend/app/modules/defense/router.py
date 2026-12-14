"""正式答辩 API: 排期管理(管理员) / 评审工作台(被指派教师) / 我的答辩(学生).

路径遵循 docs/project-design.md 第5节; 提交类接口在后端强校验状态与权限。
"""
import io
import json
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import CurrentUser, get_current_user, require_admin
from app.core.response import ResponseUtil, page_dict
from app.db.session import get_db
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TaskBook,
)
from app.models.defense import (
    DefenseAssignment,
    DefenseDeferralRequest,
    DefenseExaminer,
    DefenseResult,
    DefenseScheduleChange,
    DefenseSession,
    ExaminerScore,
    ReviewRubric,
    ThesisEvaluation,
)
from app.models.enums import ResultStatus, ScoreStatus, SeatStatus, SessionStatus
from app.models.system import OperationLog
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.defense.score_workflow import (
    build_preview,
    check_preview,
    draft_key,
    load_seat,
    notify_score_progress,
    verify_score,
)
from app.modules.defense.seat_state import mark_seat
from app.modules.defense.service import (
    RESULT_STATUS_CN,
    SCORE_STATUS_CN,
    SCORING_SESSION_STATES,
    SESSION_STATUS_CN,
    STAGE_CN,
    _notify_session_members,
    assignment_item,
    assignment_rubric,
    blind_masked_filename,
    ensure_anonymous_codes,
    get_effective_score,
    is_blind_viewer,
    load_session,
    mark_result_under_review,
    next_anonymous_code,
    session_item,
    session_preflight,
    validate_session,
)
from app.modules.defense.service import (
    calculate_result as calculate_result_flow,
)
from app.modules.defense.service import (
    cancel_session as cancel_session_flow,
)
from app.modules.defense.service import (
    finish_session as finish_session_flow,
)
from app.modules.defense.service import (
    publish_result as publish_result_flow,
)
from app.modules.defense.service import (
    publish_session as publish_session_flow,
)
from app.modules.defense.service import (
    start_session as start_session_flow,
)
from app.modules.defense.service import (
    withdraw_result as withdraw_result_flow,
)
from app.shared import state_machine as sm
from app.shared.cycle import attendance_phase
from app.shared.events import push_notification
from app.shared.query import paginate
from app.shared.workflow_notifications import notify_workflow

router = APIRouter(tags=["Defense"])
rubric_router = APIRouter(prefix="/review-rubrics", tags=["Defense-Rubric"])


# ---------- 权限辅助 ----------

def _ensure_admin(user: CurrentUser) -> None:
    if user.role != "ADMIN":
        raise PermissionDeniedException("仅管理员可执行排期管理操作")


def _ensure_examiner_of(db: Session, session_id: int, user: CurrentUser) -> DefenseExaminer:
    if user.role != "TEACHER":
        raise PermissionDeniedException("仅被指派评委可执行此操作")
    ex = db.execute(
        select(DefenseExaminer).where(
            DefenseExaminer.session_id == session_id, DefenseExaminer.teacher_id == user.profile_id)
    ).scalar_one_or_none()
    if ex is None:
        raise PermissionDeniedException("您未被指派为该场次评委")
    return ex


def _get_assignment_or_404(db: Session, assignment_id: int) -> DefenseAssignment:
    a = db.get(DefenseAssignment, assignment_id)
    if a is None:
        raise ResourceNotFoundException("答辩席位不存在")
    return a


def _ensure_student_own_assignment(db: Session, a: DefenseAssignment, user: CurrentUser) -> GraduationCycle:
    if user.role != "STUDENT":
        raise PermissionDeniedException("需要学生身份")
    cycle = db.get(GraduationCycle, a.cycle_id)
    if cycle is None or cycle.student_id != user.profile_id:
        raise PermissionDeniedException("只能操作自己的答辩席位")
    return cycle


def _load_body_scores(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        raise BusinessException("评分数据格式错误")


# ---------- 场次: 管理员 ----------

class SessionCreate(BaseModel):
    academic_year: str = Field(min_length=4, max_length=32)
    stage: str = Field(pattern="^(OPENING|MIDTERM|FINAL)$")
    title: str | None = Field(default=None, max_length=255)
    starts_at: datetime
    ends_at: datetime
    location: str | None = Field(default=None, max_length=255)
    online_link: str | None = Field(default=None, max_length=512)
    capacity: int = Field(default=10, ge=1, le=200)
    is_blind: bool = False


class SessionPatch(BaseModel):
    title: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    location: str | None = None
    online_link: str | None = None
    capacity: int | None = Field(default=None, ge=1, le=200)
    is_blind: bool | None = None
    revision: int = Field(description="乐观锁: 客户端持有的版本号")
    change_reason: str | None = Field(default=None, max_length=500, description="已发布场次改期必填")


@router.get("/defense-sessions")
def list_sessions(academic_year: str | None = None, stage: str | None = None, status: str | None = None,
                  keyword: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                  user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    conds = []
    if academic_year:
        conds.append(DefenseSession.academic_year == academic_year)
    if stage:
        conds.append(DefenseSession.stage == stage)
    if status:
        conds.append(DefenseSession.status == status)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        conds.append(or_(DefenseSession.title.ilike(pattern), DefenseSession.location.ilike(pattern)))
    rows, total = paginate(db, select(DefenseSession).order_by(DefenseSession.starts_at.desc(), DefenseSession.id.desc()),
                           filters=conds, page=page, size=page_size)
    items = [session_item(db, s) for s in rows]
    effective_total = db.scalar(select(func.count(DefenseSession.id))
                                .where(*conds, DefenseSession.status != SessionStatus.CANCELLED.value))
    return ResponseUtil.success({**page_dict(items, total, page, page_size), "effective_total": effective_total})


@router.post("/defense-sessions")
def create_session(body: SessionCreate, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    if body.starts_at >= body.ends_at:
        raise BusinessException("开始时间必须早于结束时间")
    s = DefenseSession(academic_year=body.academic_year, stage=body.stage, title=body.title,
                       starts_at=body.starts_at, ends_at=body.ends_at, location=body.location,
                       online_link=body.online_link, capacity=body.capacity,
                       is_blind=bool(body.is_blind),
                       status=SessionStatus.DRAFT.value, created_by=user.id)
    db.add(s)
    db.commit()
    return ResponseUtil.success(_admin_session_detail(db, s), message="场次草稿已创建")


@router.get("/defense-sessions/mine")
def my_sessions(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """学生: 我的答辩席位与场次; 教师: 被指派为评委的场次."""
    if user.role == "STUDENT":
        rows = db.execute(
            select(DefenseAssignment, DefenseSession, GraduationCycle)
            .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
            .join(GraduationCycle, GraduationCycle.id == DefenseAssignment.cycle_id)
            .where(GraduationCycle.student_id == user.profile_id, DefenseSession.status != SessionStatus.DRAFT.value,
                   DefenseSession.cancelled_as_draft.is_not(True))
            .order_by(DefenseSession.starts_at.desc())
        ).all()
        items = []
        for a, s, cycle in rows:
            item = session_item(db, s, with_members=True, student_id=user.profile_id)
            item["assignment"] = assignment_item(db, a, cycle)
            item["phase"] = attendance_phase(db, a, s) if s.status != SessionStatus.CANCELLED.value else "CANCELLED"
            result = db.execute(select(DefenseResult).where(DefenseResult.assignment_id == a.id)).scalar_one_or_none()
            if result and result.status == ResultStatus.PUBLISHED.value:
                item["result"] = {
                    "id": result.id,
                    "status": result.status,
                    "score": result.score, "decision": result.decision,
                    "published_at": result.published_at.isoformat() if result.published_at else None,
                }
            elif result:
                item["assignment"]["qa_minutes"] = None
                item["result"] = {"status": result.status,
                                  "status_cn": "复核中" if result.status == ResultStatus.WITHDRAWN.value else None}
            else:
                item["assignment"]["qa_minutes"] = None
                item["result"] = None
            items.append(item)
        return ResponseUtil.success(items)

    if user.role == "TEACHER":
        rows = db.execute(
            select(DefenseSession).join(DefenseExaminer, DefenseExaminer.session_id == DefenseSession.id)
            .where(DefenseExaminer.teacher_id == user.profile_id)
            .order_by(DefenseSession.starts_at.desc())
        ).scalars().all()
        return ResponseUtil.success([session_item(db, s) for s in rows])

    raise PermissionDeniedException("该接口面向学生与教师")


@router.get("/defense-sessions/retake-candidates")
def retake_candidates(
    academic_year: str | None = None,
    stage: str = Query(default="FINAL", pattern="^(OPENING|MIDTERM|FINAL)$"),
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """查询本学年指定阶段需安排二辩/重答辩的候选学生(上次未通过/延期/缺席且尚无新有效席位)."""
    from app.shared.cycle import academic_year_for

    year = academic_year or academic_year_for(db)
    rows = db.execute(
        select(DefenseAssignment, DefenseSession, GraduationCycle, DefenseResult)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .join(GraduationCycle, GraduationCycle.id == DefenseAssignment.cycle_id)
        .outerjoin(DefenseResult, DefenseResult.assignment_id == DefenseAssignment.id)
        .where(
            GraduationCycle.academic_year == year,
            GraduationCycle.status == "ACTIVE",
            DefenseSession.stage == stage,
            DefenseSession.status != SessionStatus.CANCELLED.value,
        )
        .order_by(DefenseAssignment.id.desc())
    ).all()

    latest_by_cycle: dict[int, tuple] = {}
    for a, s, c, r in rows:
        if c.id not in latest_by_cycle:
            latest_by_cycle[c.id] = (a, s, c, r)

    candidates = []
    for cycle_id, (a, s, c, r) in latest_by_cycle.items():
        # 若该学生最新席位仍处在未结束场次且状态为 SCHEDULED/ATTENDED, 则无需再次排入二辩
        if s.status in (
            SessionStatus.DRAFT.value,
            SessionStatus.READY.value,
            SessionStatus.PUBLISHED.value,
            SessionStatus.IN_PROGRESS.value,
        ) and a.seat_status in (SeatStatus.SCHEDULED.value, SeatStatus.ATTENDED.value):
            continue
        needs_retake = (
            (r is not None and r.status == ResultStatus.PUBLISHED.value and r.decision in ("FAIL", "POSTPONED"))
            or a.seat_status in (SeatStatus.ABSENT.value, SeatStatus.POSTPONED.value, SeatStatus.RETAKE.value)
        )
        if not needs_retake:
            continue
        info = assignment_item(db, a, c)
        reason = (
            "一辩未通过" if (r and r.decision == "FAIL")
            else "申请延期/缓答辩" if (a.seat_status == SeatStatus.POSTPONED.value or (r and r.decision == "POSTPONED"))
            else "答辩缺席" if a.seat_status == SeatStatus.ABSENT.value
            else "待重答辩"
        )
        candidates.append({
            "cycle_id": cycle_id,
            "student_id": c.student_id,
            "student_name": info["student_name"],
            "student_no": info["student_no"],
            "topic_title": info["topic_title"],
            "teacher_name": info["teacher_name"],
            "last_session_title": s.title or f"场次#{s.id}",
            "last_score": r.score if r else None,
            "reason": reason,
        })
    return ResponseUtil.success({"academic_year": year, "stage": stage, "items": candidates})


@router.get("/defense-sessions/eligibility-check")
def eligibility_check(
    academic_year: str | None = None,
    stage: str = Query(default="FINAL", pattern="^(OPENING|MIDTERM|FINAL)$"),
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """答辩资格审查「红绿灯」清单(G4): 批量核验选题/任务书/指导次数/前置阶段报告/查重率五项达标情况."""
    from app.shared import sysconfig
    from app.shared.cycle import academic_year_for

    year = academic_year or academic_year_for(db)
    cfg = sysconfig.get_all(db, use_cache=False)
    require_tb = cfg.get("require_task_book_ack") == "true"
    min_guidance = int(cfg.get("min_guidance_records") or 0)
    max_plag = float(cfg.get("max_plagiarism_rate") or 30)
    enforce_plag = cfg.get("enforce_plagiarism_gate") == "true"

    cycles = db.execute(
        select(GraduationCycle).where(
            GraduationCycle.academic_year == year,
            GraduationCycle.status == "ACTIVE",
            GraduationCycle.topic_id.is_not(None),
        ).order_by(GraduationCycle.id.asc())
    ).scalars().all()
    if not cycles:
        return ResponseUtil.success({
            "academic_year": year,
            "stage": stage,
            "thresholds": {
                "require_task_book_ack": require_tb,
                "min_guidance_records": min_guidance,
                "max_plagiarism_rate": max_plag,
                "enforce_plagiarism_gate": enforce_plag,
            },
            "summary": {"total": 0, "passed": 0, "unscheduled_passed": 0, "already_scheduled": 0},
            "items": [],
        })

    cycle_ids = [c.id for c in cycles]
    stu_ids = [c.student_id for c in cycles]
    tea_ids = {c.teacher_id for c in cycles if c.teacher_id}
    topic_ids = {c.topic_id for c in cycles if c.topic_id}

    stu_map = {
        sp.id: (u.real_name, sp.student_no)
        for sp, u in db.execute(
            select(StudentProfile, SysUser).join(SysUser, SysUser.id == StudentProfile.user_id)
            .where(StudentProfile.id.in_(stu_ids))
        ).all()
    }
    tea_map = dict(db.execute(
        select(TeacherProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(TeacherProfile.id.in_(tea_ids))
    ).all()) if tea_ids else {}
    topic_map = dict(db.execute(
        select(GraduationTopic.id, GraduationTopic.title).where(GraduationTopic.id.in_(topic_ids))
    ).all()) if topic_ids else {}

    tb_map = {
        tb.student_id: tb.status
        for tb in db.scalars(select(TaskBook).where(TaskBook.student_id.in_(stu_ids))).all()
    }
    guidance_counts = dict(db.execute(
        select(GuidanceRecord.student_id, func.count(GuidanceRecord.id))
        .where(GuidanceRecord.student_id.in_(stu_ids), GuidanceRecord.status == "CONFIRMED")
        .group_by(GuidanceRecord.student_id)
    ).all())
    opening_map = {
        r.student_id: r.status
        for r in db.scalars(select(OpeningReport).where(OpeningReport.student_id.in_(stu_ids))).all()
    }
    midterm_map = {
        r.student_id: r.status
        for r in db.scalars(select(MidtermReport).where(MidtermReport.student_id.in_(stu_ids))).all()
    }
    final_map = {
        r.student_id: r.status
        for r in db.scalars(select(FinalDefense).where(FinalDefense.student_id.in_(stu_ids))).all()
    }
    mat_map = {
        m.student_id: (m.status, float(m.plagiarism_rate) if m.plagiarism_rate is not None else None)
        for m in db.scalars(select(GraduationMaterial).where(GraduationMaterial.student_id.in_(stu_ids))).all()
    }
    scheduled_cycles = set(db.scalars(
        select(DefenseAssignment.cycle_id)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .where(
            DefenseAssignment.cycle_id.in_(cycle_ids),
            DefenseSession.stage == stage,
            DefenseSession.status != SessionStatus.CANCELLED.value,
            DefenseAssignment.seat_status.in_([SeatStatus.SCHEDULED.value, SeatStatus.ATTENDED.value]),
        )
    ).all())

    items = []
    passed_cnt = 0
    unscheduled_passed_cnt = 0
    for c in cycles:
        sname, sno = stu_map.get(c.student_id, ("—", "—"))
        topic_ok = c.topic_id is not None

        tb_status = tb_map.get(c.student_id)
        tb_acked = tb_status == "ACKNOWLEDGED"
        task_book_ok = tb_acked or (not require_tb)
        tb_detail = "已签收" if tb_acked else ("未签收(未开硬门槛)" if not require_tb else "未签收")

        g_cnt = int(guidance_counts.get(c.student_id, 0))
        guidance_ok = g_cnt >= min_guidance
        g_detail = f"{g_cnt}/{min_guidance} 次" if min_guidance > 0 else f"{g_cnt} 次"

        op_st = opening_map.get(c.student_id, "NOT_SUBMITTED")
        mid_st = midterm_map.get(c.student_id, "NOT_SUBMITTED")
        fin_st = final_map.get(c.student_id, "NOT_SUBMITTED")
        if stage == "OPENING":
            stage_reports_ok = op_st in ("SUBMITTED", "APPROVED")
            stage_detail = "开题已交" if stage_reports_ok else "开题未提交"
        elif stage == "MIDTERM":
            stage_reports_ok = (op_st == "APPROVED") and (mid_st in ("SUBMITTED", "APPROVED"))
            stage_detail = "开题通过且中期已交" if stage_reports_ok else (
                "开题未通过" if op_st != "APPROVED" else "中期未提交"
            )
        else:
            stage_reports_ok = (
                op_st == "APPROVED" and mid_st == "APPROVED" and fin_st in ("SUBMITTED", "APPROVED")
            )
            missing_parts = []
            if op_st != "APPROVED":
                missing_parts.append("开题未过")
            if mid_st != "APPROVED":
                missing_parts.append("中期未过")
            if fin_st not in ("SUBMITTED", "APPROVED"):
                missing_parts.append("终期未交")
            stage_detail = "前置阶段齐全" if stage_reports_ok else "、".join(missing_parts)

        _, plag_rate = mat_map.get(c.student_id, (None, None))
        if stage != "FINAL":
            plagiarism_ok = True
            plag_detail = "非终期免查"
        elif plag_rate is not None:
            plagiarism_ok = plag_rate <= max_plag
            plag_detail = f"{plag_rate:.1f}% (≤{max_plag:g}%)" if plagiarism_ok else f"{plag_rate:.1f}% 超标(>{max_plag:g}%)"
        else:
            plagiarism_ok = not enforce_plag
            plag_detail = "未登记(未开硬门槛)" if not enforce_plag else "未登记查重率"

        all_passed = topic_ok and task_book_ok and guidance_ok and stage_reports_ok and plagiarism_ok
        already_scheduled = c.id in scheduled_cycles
        if all_passed:
            passed_cnt += 1
            if not already_scheduled:
                unscheduled_passed_cnt += 1

        items.append({
            "cycle_id": c.id,
            "student_id": c.student_id,
            "student_name": sname,
            "student_no": sno,
            "topic_title": topic_map.get(c.topic_id, "—"),
            "teacher_name": tea_map.get(c.teacher_id, "—"),
            "already_scheduled": already_scheduled,
            "all_passed": all_passed,
            "checks": {
                "topic_ok": topic_ok,
                "task_book_ok": task_book_ok,
                "task_book_detail": tb_detail,
                "guidance_ok": guidance_ok,
                "guidance_count": g_cnt,
                "guidance_detail": g_detail,
                "stage_reports_ok": stage_reports_ok,
                "stage_reports_detail": stage_detail,
                "plagiarism_ok": plagiarism_ok,
                "plagiarism_rate": plag_rate,
                "plagiarism_detail": plag_detail,
            },
        })

    return ResponseUtil.success({
        "academic_year": year,
        "stage": stage,
        "thresholds": {
            "require_task_book_ack": require_tb,
            "min_guidance_records": min_guidance,
            "max_plagiarism_rate": max_plag,
            "enforce_plagiarism_gate": enforce_plag,
        },
        "summary": {
            "total": len(items),
            "passed": passed_cnt,
            "unscheduled_passed": unscheduled_passed_cnt,
            "already_scheduled": len(scheduled_cycles),
        },
        "items": items,
    })


@router.get("/defense-sessions/{session_id}")
def get_session(session_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.get(DefenseSession, session_id)
    if s is None:
        raise ResourceNotFoundException("场次不存在")
    if user.role == "ADMIN":
        return ResponseUtil.success(_admin_session_detail(db, s))
    if user.role == "STUDENT" and (s.status == SessionStatus.DRAFT.value or s.cancelled_as_draft):
        raise ResourceNotFoundException("场次尚未发布")
    # 学生/教师仅可见与自己相关的场次
    if user.role == "TEACHER":
        linked = db.execute(select(DefenseExaminer.id).where(
            DefenseExaminer.session_id == session_id, DefenseExaminer.teacher_id == user.profile_id)).scalar_one_or_none()
    else:
        linked = db.execute(
            select(DefenseAssignment.id)
            .join(GraduationCycle, GraduationCycle.id == DefenseAssignment.cycle_id)
            .where(DefenseAssignment.session_id == session_id, GraduationCycle.student_id == user.profile_id)
        ).scalar_one_or_none()
    if linked is None:
        raise PermissionDeniedException("无权查看该场次")
    return ResponseUtil.success(session_item(
        db, s, student_id=user.profile_id if user.role == "STUDENT" else None, viewer=user))


def _admin_session_detail(db: Session, session: DefenseSession) -> dict:
    data = session_item(db, session)
    if session.status == SessionStatus.DRAFT.value:
        data["preflight"] = session_preflight(db, session)
    return data


@router.post("/defense-sessions/{session_id}/validate")
def validate(session_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    s = db.get(DefenseSession, session_id)
    if s is None:
        raise ResourceNotFoundException("场次不存在")
    return ResponseUtil.success(session_preflight(db, s))


@router.post("/defense-sessions/{session_id}/publish")
def publish_session(session_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db),
                    expected_context: str | None = None):
    s = publish_session_flow(db, session_id, user, expected_context)  # DRAFT -> PUBLISHED, 非法状态由状态机抛 40003
    db.add(OperationLog(user_id=user.id, module="DEFENSE", action="PUBLISH_SESSION",
                        detail=f"发布场次#{s.id} {STAGE_CN.get(s.stage, s.stage)}"))
    _notify_session_members(db, s,
                            title=f"答辩安排发布: {STAGE_CN.get(s.stage, s.stage)}",
                            content=f"场次「{s.title or s.id}」已发布, 时间 {s.starts_at:%Y-%m-%d %H:%M}, 地点: {s.location or '线上'}")
    db.commit()
    return ResponseUtil.success(session_item(db, s), message="场次已发布并通知相关师生")


class SessionCancel(BaseModel):
    change_reason: str = Field(min_length=1, max_length=500)


@router.post("/defense-sessions/{session_id}/cancel")
def cancel_session(session_id: int, body: SessionCancel, user: CurrentUser = Depends(require_admin),
                   db: Session = Depends(get_db)):
    reason = body.change_reason
    s = cancel_session_flow(db, session_id, user, reason)  # 任意活态 -> CANCELLED, 原因必填
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="CANCEL_SESSION",
                        detail=f"取消场次#{s.id}: {reason or '未说明'}"))
    if not s.cancelled_as_draft:
        _notify_session_members(db, s, title=f"答辩场次取消: {STAGE_CN.get(s.stage, s.stage)}",
                                content=f"场次「{s.title or s.id}」已取消。原因: {reason}")
    db.commit()
    return ResponseUtil.success(session_item(db, s), message="场次已取消")


@router.post("/defense-sessions/{session_id}/start")
def start_session(session_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """开始答辩: PUBLISHED -> IN_PROGRESS; 未发布就 start 由状态机抛 40003."""
    s = start_session_flow(db, session_id, user)
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="START_SESSION",
                        detail=f"开始场次#{s.id} {STAGE_CN.get(s.stage, s.stage)}"))
    _notify_session_members(db, s, title=f"答辩已开始: {STAGE_CN.get(s.stage, s.stage)}",
                            content=f"场次「{s.title or s.id}」已开始, 请准时参加。")
    db.commit()
    return ResponseUtil.success(session_item(db, s), message="场次已开始")


@router.post("/defense-sessions/{session_id}/finish")
def finish_session(session_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """结束答辩: IN_PROGRESS -> FINISHED."""
    s = finish_session_flow(db, session_id, user)
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="FINISH_SESSION",
                        detail=f"结束场次#{s.id} {STAGE_CN.get(s.stage, s.stage)}"))
    db.commit()
    return ResponseUtil.success(session_item(db, s), message="场次已结束")


@router.patch("/defense-sessions/{session_id}")
def patch_session(session_id: int, body: SessionPatch, user: CurrentUser = Depends(require_admin),
                  db: Session = Depends(get_db)):
    """修改场次; 已发布场次的时间/地点变更必须留痕并通知(乐观锁防并发)."""
    s = load_session(db, session_id)
    if s.revision != body.revision:
        raise ConflictException("场次已被其他人修改, 请刷新后重试")
    if s.status in (SessionStatus.CANCELLED.value, SessionStatus.FINISHED.value):
        raise BusinessException("该场次已结束或取消, 不能修改")

    before = (s.starts_at, s.ends_at, s.location, s.online_link or "")
    if body.starts_at is not None:
        s.starts_at = body.starts_at
    if body.ends_at is not None:
        s.ends_at = body.ends_at
    if s.starts_at >= s.ends_at:
        raise BusinessException("开始时间必须早于结束时间")
    if body.location is not None:
        s.location = body.location
    if body.online_link is not None:
        s.online_link = body.online_link
    if body.capacity is not None:
        assigned = db.execute(select(func.count(DefenseAssignment.id)).where(
            DefenseAssignment.session_id == s.id)).scalar()
        if body.capacity < assigned:
            raise BusinessException(f"容量不能小于已排学生数({assigned})")
        s.capacity = body.capacity
    if body.title is not None:
        s.title = body.title
    if body.is_blind is not None and bool(body.is_blind) != bool(s.is_blind):
        if body.is_blind:
            # 开启盲审前校验是否已有直属导师在评委组
            conflict_sup = db.scalar(
                select(DefenseExaminer.id)
                .join(DefenseAssignment, DefenseAssignment.session_id == DefenseExaminer.session_id)
                .join(GraduationCycle, GraduationCycle.id == DefenseAssignment.cycle_id)
                .where(
                    DefenseExaminer.session_id == s.id,
                    GraduationCycle.teacher_id == DefenseExaminer.teacher_id,
                )
                .limit(1)
            )
            if conflict_sup is not None:
                raise ConflictException("盲审回避：当前场次存在学生直属导师担任评委，请先调整评委后再开启盲审")
            s.is_blind = True
            ensure_anonymous_codes(db, s)
        else:
            s.is_blind = False

    published = s.status == SessionStatus.PUBLISHED.value
    arrangement_changed = before != (s.starts_at, s.ends_at, s.location, s.online_link or "")
    if s.status == SessionStatus.IN_PROGRESS.value and arrangement_changed:
        raise BusinessException("答辩已经开始，不能改期")
    if published and arrangement_changed:
        if not (body.change_reason or "").strip():
            raise BusinessException("已发布场次改期必须填写变更原因")
        conflicts = validate_session(db, s)
        if conflicts:
            raise ConflictException("改期存在排期冲突：" + "；".join(c["detail"] for c in conflicts))
        db.execute(update(DefenseAssignment).where(
            DefenseAssignment.session_id == s.id, DefenseAssignment.seat_status == SeatStatus.SCHEDULED.value
        ).values(acknowledged_at=None))
        db.add(DefenseScheduleChange(
            session_id=s.id, revision_before=body.revision,
            before_starts_at=before[0], before_ends_at=before[1], before_location=before[2],
            after_starts_at=s.starts_at, after_ends_at=s.ends_at, after_location=s.location,
            reason=body.change_reason, operator_id=user.id,
        ))
        db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="RESCHEDULE_SESSION",
                            detail=f"场次#{s.id}从{before[0]}改为{s.starts_at}: {body.change_reason}"))
        _notify_session_members(db, s, title=f"答辩时间变更: {STAGE_CN.get(s.stage, s.stage)}",
                                content=f"场次「{s.title or s.id}」调整为 {s.starts_at:%Y-%m-%d %H:%M}~{s.ends_at:%Y-%m-%d %H:%M}, 地点: {s.location or '线上'}。原因: {body.change_reason}")
    s.revision += 1
    db.commit()
    return ResponseUtil.success(session_item(db, s), message="场次已更新")


# ---------- 席位与评委分配 ----------

class AssignmentAdd(BaseModel):
    cycle_ids: list[int] = Field(min_length=1, description="流程实例ID列表")


class ExaminerAdd(BaseModel):
    teacher_id: int
    examiner_role: str = Field(default="EXAMINER", pattern="^(CHAIR|EXAMINER|REVIEWER)$")


def _editable_roster(db: Session, session_id: int) -> DefenseSession:
    session = load_session(db, session_id)
    if session.status in (SessionStatus.CANCELLED.value, SessionStatus.FINISHED.value):
        raise BusinessException("场次已取消或结束，不能调整名单")
    return session


@router.post("/defense-sessions/{session_id}/assignments")
def add_assignments(session_id: int, body: AssignmentAdd, user: CurrentUser = Depends(require_admin),
                    db: Session = Depends(get_db)):
    s = _editable_roster(db, session_id)
    assigned = set(db.scalars(select(DefenseAssignment.cycle_id)
                              .where(DefenseAssignment.session_id == s.id).with_for_update()))
    new_ids = [cid for cid in dict.fromkeys(body.cycle_ids) if cid not in assigned]
    if len(assigned) + len(new_ids) > s.capacity:
        raise BusinessException(f"超出场次容量: 已排{len(assigned)}, 容量{s.capacity}")
    added = []
    for cycle_id in new_ids:
        cycle = db.get(GraduationCycle, cycle_id)
        if cycle is None:
            raise ResourceNotFoundException(f"流程实例#{cycle_id}不存在")
        if cycle.academic_year != s.academic_year or cycle.status != "ACTIVE":
            raise BusinessException("仅可排入本场次学年的在读学生")
        # 快速失败: 学生与其他有效场次时间冲突时直接拒绝(发布前仍会整体复检)
        student_conflicts = [c for c in _student_conflicts(db, s, cycle_id)]
        if student_conflicts:
            raise ConflictException(f"学生#{cycle.student_id}存在时间冲突: {student_conflicts[0]['detail']}")
        if s.is_blind and cycle.teacher_id is not None:
            sup_in_panel = db.scalar(
                select(DefenseExaminer.id).where(
                    DefenseExaminer.session_id == s.id,
                    DefenseExaminer.teacher_id == cycle.teacher_id,
                )
            )
            if sup_in_panel is not None:
                raise ConflictException("盲审回避：该学生的直属导师已在本场次评委名单中，请先调整评委或更换场次")
        anon_code = next_anonymous_code(db, s) if s.is_blind else None
        prior_same_stage = db.scalar(
            select(DefenseAssignment.id)
            .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
            .where(
                DefenseAssignment.cycle_id == cycle_id,
                DefenseSession.stage == s.stage,
                DefenseSession.status != SessionStatus.CANCELLED.value,
            )
            .limit(1)
        )
        a = DefenseAssignment(
            session_id=s.id, cycle_id=cycle_id, seat_status=SeatStatus.SCHEDULED.value,
            anonymous_code=anon_code, is_retake=prior_same_stage is not None,
        )
        db.add(a)
        db.flush()
        added.append(a.id)
        if s.status in (SessionStatus.PUBLISHED.value, SessionStatus.IN_PROGRESS.value):
            sp_user = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == cycle.student_id))
            if sp_user:
                push_notification(db, user_id=sp_user, type="SYSTEM", business_type="DEFENSE_SESSION", business_id=s.id,
                                  title=f"答辩排期通知: {STAGE_CN.get(s.stage, s.stage)}",
                                  content=f"您已安排参加 {s.starts_at:%Y-%m-%d %H:%M} 的答辩, 地点: {s.location or '线上'}")
    db.commit()
    return ResponseUtil.success({"added": added}, message=f"已排入 {len(added)} 名学生")


def _student_conflicts(db: Session, session: DefenseSession, cycle_id: int) -> list[dict]:
    rows = db.execute(
        select(DefenseSession)
        .join(DefenseAssignment, DefenseAssignment.session_id == DefenseSession.id)
        .where(
            DefenseAssignment.cycle_id == cycle_id,
            DefenseAssignment.session_id != session.id,
            DefenseAssignment.seat_status != SeatStatus.POSTPONED.value,
            DefenseSession.status != SessionStatus.CANCELLED.value,
            DefenseSession.starts_at < session.ends_at,
            DefenseSession.ends_at > session.starts_at,
        )
    ).scalars().all()
    return [{"type": "STUDENT", "detail": f"与场次「{o.title or o.id}」时间重叠"} for o in rows]


@router.delete("/defense-sessions/{session_id}/assignments/{assignment_id}")
def remove_assignment(session_id: int, assignment_id: int, user: CurrentUser = Depends(require_admin),
                      db: Session = Depends(get_db)):
    a = _get_assignment_or_404(db, assignment_id)
    if a.session_id != session_id:
        raise ResourceNotFoundException("席位不属于该场次")
    _editable_roster(db, session_id)
    if (a.seat_status != SeatStatus.SCHEDULED.value or
            db.scalar(select(ExaminerScore.id).where(ExaminerScore.assignment_id == a.id).limit(1)) is not None or
            db.scalar(select(DefenseResult.id).where(DefenseResult.assignment_id == a.id)) is not None):
        raise BusinessException("该席位已有出席、评审或结论记录，不能移除")
    db.delete(a)
    db.commit()
    return ResponseUtil.success(message="已移出该场次")


class SeatPatch(BaseModel):
    seat_status: str = Field(pattern="^(SCHEDULED|ATTENDED|ABSENT|POSTPONED|RETAKE)$")
    remark: str | None = Field(default=None, max_length=500)


@router.post("/defense-assignments/{assignment_id}/seat")
def patch_seat(assignment_id: int, body: SeatPatch, user: CurrentUser = Depends(require_admin),
               db: Session = Depends(get_db)):
    """签到/缺席/延期标记; 延期必须填写原因(remark), 关联新场次由重新排期完成."""
    a, session, _ = load_seat(db, assignment_id, lock=True)
    if body.seat_status == SeatStatus.POSTPONED.value and not body.remark:
        raise BusinessException("延期必须填写原因")
    # 席位状态只能经状态机流转(SCHEDULED -> ATTENDED/ABSENT); 其余目标态转移表未定义, 直接 40003
    mark_seat(db, a, body.seat_status, user, remark=body.remark)
    if body.seat_status == SeatStatus.ATTENDED.value:
        notify_score_progress(db, a, session, attendance=True)
    db.commit()
    cycle = db.get(GraduationCycle, a.cycle_id)
    return ResponseUtil.success(assignment_item(db, a, cycle), message="席位状态已更新")


@router.post("/defense-sessions/{session_id}/examiners")
def add_examiner(session_id: int, body: ExaminerAdd, user: CurrentUser = Depends(require_admin),
                 db: Session = Depends(get_db)):
    s = _editable_roster(db, session_id)
    tp = db.get(TeacherProfile, body.teacher_id)
    if tp is None:
        raise ResourceNotFoundException("教师不存在")
    exists = db.execute(select(DefenseExaminer.id).where(
        DefenseExaminer.session_id == s.id, DefenseExaminer.teacher_id == body.teacher_id)).scalar_one_or_none()
    if exists:
        raise BusinessException("该教师已在本场次评委名单中")
    if body.examiner_role == "CHAIR":
        chair = db.execute(select(DefenseExaminer.id).where(
            DefenseExaminer.session_id == s.id, DefenseExaminer.examiner_role == "CHAIR")).scalar_one_or_none()
        if chair:
            raise BusinessException("每场次只能有一名主席")
    if s.is_blind:
        supervised = db.scalar(
            select(DefenseAssignment.id)
            .join(GraduationCycle, GraduationCycle.id == DefenseAssignment.cycle_id)
            .where(DefenseAssignment.session_id == s.id, GraduationCycle.teacher_id == body.teacher_id)
            .limit(1)
        )
        if supervised is not None:
            raise ConflictException("盲审回避：该教师是本场次部分学生的直属导师，不能加入盲审评委组")
    if s.status in (SessionStatus.PUBLISHED.value, SessionStatus.IN_PROGRESS.value):
        conflict = db.scalar(select(DefenseSession).join(DefenseExaminer)
                             .where(DefenseExaminer.teacher_id == body.teacher_id, DefenseSession.id != s.id,
                                    DefenseSession.status != SessionStatus.CANCELLED.value,
                                    DefenseSession.starts_at < s.ends_at, DefenseSession.ends_at > s.starts_at)
                             .limit(1))
        if conflict is not None:
            raise ConflictException(f"该教师在场次「{conflict.title or conflict.id}」已有评审安排")
    db.add(DefenseExaminer(session_id=s.id, teacher_id=body.teacher_id, examiner_role=body.examiner_role))
    db.commit()
    return ResponseUtil.success(session_item(db, s), message="评委已加入")


@router.delete("/defense-sessions/{session_id}/examiners/{examiner_id}")
def remove_examiner(session_id: int, examiner_id: int, user: CurrentUser = Depends(require_admin),
                    db: Session = Depends(get_db)):
    _editable_roster(db, session_id)
    ex = db.get(DefenseExaminer, examiner_id)
    if ex is None or ex.session_id != session_id:
        raise ResourceNotFoundException("评委记录不存在")
    if ex.examiner_role == "CHAIR":
        raise BusinessException("主席需先移交或整场调整, 不能直接移除")
    if db.scalar(select(ExaminerScore.id).join(DefenseAssignment)
                 .where(DefenseAssignment.session_id == session_id, ExaminerScore.examiner_id == ex.teacher_id)
                 .limit(1)) is not None:
        raise BusinessException("该评委已有评审记录，不能移除")
    db.delete(ex)
    db.commit()
    return ResponseUtil.success(message="评委已移除")


# ---------- 评审工作台(被指派教师) ----------

@router.get("/defense-assignments/mine")
def my_review_queue(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "TEACHER":
        raise PermissionDeniedException("该接口面向评委教师")
    rows = db.execute(
        select(DefenseAssignment, DefenseSession)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .join(DefenseExaminer, DefenseExaminer.session_id == DefenseSession.id)
        .where(DefenseExaminer.teacher_id == user.profile_id,
               DefenseSession.status != SessionStatus.CANCELLED.value)
        .order_by(DefenseSession.starts_at)
    ).all()
    items = []
    for a, s in rows:
        cycle = db.get(GraduationCycle, a.cycle_id)
        blind = is_blind_viewer(s, cycle, user)
        item = assignment_item(db, a, cycle, blind=blind)
        item["session"] = {
            "id": s.id, "title": s.title, "stage": s.stage, "stage_cn": STAGE_CN.get(s.stage, s.stage),
            "starts_at": s.starts_at.isoformat() if s.starts_at else None,
            "ends_at": s.ends_at.isoformat() if s.ends_at else None,
            "location": s.location, "status": s.status, "status_cn": SESSION_STATUS_CN.get(s.status, s.status),
            "is_blind": bool(s.is_blind),
        }
        eff = get_effective_score(db, a.id, user.profile_id)
        item["my_score"] = {
            "id": eff.id, "status": eff.status, "status_cn": SCORE_STATUS_CN.get(eff.status, eff.status),
            "scores": _load_body_scores(eff.scores_json), "comment": eff.comment, "version": eff.version,
        } if eff else None
        items.append(item)
    return ResponseUtil.success(items)


def _ensure_examiner_can_review(db: Session, a: DefenseAssignment, user: CurrentUser) -> DefenseSession:
    """读接口: 管理员可读任意席位, 教师须是本场次被指派评委."""
    s = db.get(DefenseSession, a.session_id)
    if s is None:
        raise ResourceNotFoundException("场次不存在")
    if user.role == "ADMIN":
        return s
    _ensure_examiner_of(db, s.id, user)
    return s


def _ensure_scoring_owner(db: Session, s: DefenseSession, user: CurrentUser) -> None:
    """写接口(暂存/提交评分): 只允许被指派的评委教师.

    D19: 管理员 profile_id 与 DefenseExaminer.teacher_id 不同域, 管理员写评分会落出没有评委
    主体的评分行(examiner_id 对不上任何评委, 历史表现为 500 / 汇总结算漏算), 故写路径一律拒绝
    管理员; 管理员改分只能通过"复核重开"把评分交回原评委。
    """
    if user.role != "TEACHER":
        raise PermissionDeniedException("仅被指派评委教师可暂存/提交评分")
    _ensure_examiner_of(db, s.id, user)


def _authorized_materials(db: Session, a: DefenseAssignment, stage: str, *, blind: bool = False) -> dict:
    """评委可见的评审材料: 该场次阶段所需的流程材料(只读, 最小必要; 盲审模式服务端脱敏)."""
    from app.models.business import FinalDefense, GraduationMaterial, MidtermReport, OpeningReport
    from app.models.system import SysFile

    cycle = db.get(GraduationCycle, a.cycle_id)
    row = None
    if not blind:
        row = db.execute(
            select(SysUser, StudentProfile).join(StudentProfile, StudentProfile.user_id == SysUser.id)
            .where(StudentProfile.id == cycle.student_id)
        ).first()
    topic_title = db.execute(select(GraduationTopic.title).where(
        GraduationTopic.id == cycle.topic_id)).scalar() if cycle.topic_id else None

    REVIEW_FIELDS = {
        OpeningReport: ["title", "research_background", "research_content", "technical_route", "schedule_plan"],
        MidtermReport: ["progress_description", "completed_content", "remaining_content", "existing_problems", "next_plan"],
        FinalDefense: ["summary", "innovation", "technical_solution", "test_result"],
    }

    def _stage_payload(model):
        r = db.execute(select(model).where(model.cycle_id == cycle.id)).scalar_one_or_none()
        if r is None:
            return {"status": "NOT_SUBMITTED", "content": {}}
        return {"status": r.status, "content": {f: getattr(r, f) for f in REVIEW_FIELDS[model]}}

    code = a.anonymous_code or f"盲审席位#{a.id}"
    materials = {"topic_title": topic_title, "student": {
        "name": f"盲审候选人 {code}" if blind else (row[0].real_name if row else None),
        "student_no": code if blind else (row[1].student_no if row else None),
    }}
    include = {"OPENING": ["opening"], "MIDTERM": ["opening", "midterm"], "FINAL": ["opening", "midterm", "final"]}[stage]
    if "opening" in include:
        materials["opening"] = _stage_payload(OpeningReport)
    if "midterm" in include:
        materials["midterm"] = _stage_payload(MidtermReport)
    if "final" in include:
        materials["final"] = _stage_payload(FinalDefense)

    gm = db.execute(select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id)).scalar_one_or_none()
    files = []
    if gm and stage == "FINAL":
        from app.models.business import GraduationMaterialFile

        for mf, f in db.execute(
            select(GraduationMaterialFile, SysFile).join(SysFile, SysFile.id == GraduationMaterialFile.file_id)
            .where(GraduationMaterialFile.material_id == gm.id)
        ).all():
            display = blind_masked_filename(a.anonymous_code, mf.material_type, f.original_name) if blind else f.original_name
            files.append({"file_id": f.id, "material_type": mf.material_type,
                          "original_name": display, "size": f.size,
                          "url": f"/api/v1/files/{f.id}/download"})
    materials["graduation_files"] = files
    return materials


@router.get("/defense-assignments/{assignment_id}/review")
def get_review(assignment_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    a = _get_assignment_or_404(db, assignment_id)
    s = _ensure_examiner_can_review(db, a, user)
    cycle = db.get(GraduationCycle, a.cycle_id)
    blind = is_blind_viewer(s, cycle, user)
    eff = None
    if user.role == "TEACHER":
        eff = get_effective_score(db, a.id, user.profile_id)
    rubric = assignment_rubric(db, a, s)
    return ResponseUtil.success({
        "draft_key": draft_key(a.id, user.profile_id, eff, rubric),
        "assignment": assignment_item(db, a, cycle, blind=blind),
        "session": {"id": s.id, "stage": s.stage, "stage_cn": STAGE_CN.get(s.stage, s.stage),
                    "starts_at": s.starts_at.isoformat() if s.starts_at else None,
                    "location": s.location, "status": s.status, "is_blind": bool(s.is_blind)},
        "materials": _authorized_materials(db, a, s.stage, blind=blind),
        "rubric": {"id": rubric.id, "version": rubric.version, "weights": json.loads(rubric.weights_json),
                   "min_examiners": rubric.min_examiners, "pass_line": rubric.pass_line} if rubric else None,
        "my_score": {
            "id": eff.id, "status": eff.status, "status_cn": SCORE_STATUS_CN.get(eff.status, eff.status),
            "scores": _load_body_scores(eff.scores_json), "comment": eff.comment, "version": eff.version,
        } if eff else None,
    })


class MinutesSaveRequest(BaseModel):
    qa_minutes: str = Field(default="", max_length=8000)


@router.put("/defense-assignments/{assignment_id}/minutes")
def save_defense_minutes(
    assignment_id: int,
    body: MinutesSaveRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """保存正式答辩现场提问与回答纪要(该场次评委或教务管理员可编辑)."""
    a = _get_assignment_or_404(db, assignment_id)
    if user.role == "TEACHER":
        _ensure_examiner_of(db, a.session_id, user)
    elif user.role != "ADMIN":
        raise PermissionDeniedException("仅该场次评委或教务管理员可填写答辩问答纪要")
    a.qa_minutes = body.qa_minutes.strip() or None
    a.qa_updated_by = user.id
    a.qa_updated_at = datetime.now()
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="SAVE_QA_MINUTES",
        detail=f"更新席位#{a.id}答辩问答纪要({len(a.qa_minutes or '')}字)",
    ))
    db.commit()
    return ResponseUtil.success({
        "assignment_id": a.id,
        "qa_minutes": a.qa_minutes,
        "qa_updated_at": a.qa_updated_at.isoformat() if a.qa_updated_at else None,
    }, message="答辩问答纪要已保存")


class ReviewSave(BaseModel):
    expected_draft: str | None = Field(default=None, min_length=64, max_length=64)
    scores: dict[str, float] = Field(default_factory=dict)
    comment: str | None = Field(default=None, max_length=2000)


@router.put("/defense-assignments/{assignment_id}/review")
def save_review(assignment_id: int, body: ReviewSave, user: CurrentUser = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """评委暂存评审草稿. 已提交锁定的评分需管理员复核重开后方可修改."""
    a, s, _ = load_seat(db, assignment_id, lock=True)
    _ensure_scoring_owner(db, s, user)
    if s.status == SessionStatus.CANCELLED.value:
        raise BusinessException("场次已取消, 不能评审")
    rubric = assignment_rubric(db, a, s)
    eff = get_effective_score(db, a.id, user.profile_id)
    verify_score(db, a, user.profile_id, eff, rubric, body.expected_draft)
    if eff is not None and eff.status == ScoreStatus.SUBMITTED.value:
        raise BusinessException("评分已提交锁定, 如需修改请申请管理员复核重开")
    if eff is not None and eff.status == ScoreStatus.REOPENED.value:
        # 复核重开: 原版本置为 SUPERSEDED, 建立新版本草稿
        sm.transition(db, sm.SCORE, eff, "supersede", user)
        draft = ExaminerScore(assignment_id=a.id, examiner_id=user.profile_id, rubric_id=eff.rubric_id,
                              rubric_version=eff.rubric_version, version=eff.version + 1,
                              status=ScoreStatus.DRAFT.value)
        db.add(draft)
        eff = draft
    if eff is None:
        eff = ExaminerScore(assignment_id=a.id, examiner_id=user.profile_id,
                            rubric_id=rubric.id if rubric else None,
                            rubric_version=rubric.version if rubric else None,
                            version=1, status=ScoreStatus.DRAFT.value)
        db.add(eff)
    eff.scores_json = json.dumps(body.scores, ensure_ascii=False)
    eff.comment = body.comment
    db.commit()
    return ResponseUtil.success({"id": eff.id, "version": eff.version, "status": eff.status,
                                 "draft_key": draft_key(a.id, user.profile_id, eff, rubric)}, message="评审草稿已暂存")


@router.post("/defense-assignments/{assignment_id}/scores/submit")
def submit_score(assignment_id: int, body: ReviewSave, user: CurrentUser = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    """提交并锁定评分版本; 校验评分项与启用评分表一致, 禁止重复提交有效评分."""
    a, s, _ = load_seat(db, assignment_id, lock=True)
    _ensure_scoring_owner(db, s, user)
    if s.status not in SCORING_SESSION_STATES:
        raise BusinessException("请在场次开始后提交正式评分", 40003)
    rubric = assignment_rubric(db, a, s)
    if rubric is None:
        raise BusinessException("未配置启用的评分表, 请联系管理员")
    items = json.loads(rubric.weights_json)
    names = [it["name"] for it in items]
    missing = [n for n in names if n not in body.scores]
    if missing:
        raise BusinessException(f"评分项不完整, 缺少: {', '.join(missing)}")
    extra = [k for k in body.scores if k not in names]
    if extra:
        raise BusinessException(f"存在评分表之外的评分项: {', '.join(extra)}")
    for k, v in body.scores.items():
        if not (0 <= float(v) <= 100):
            raise BusinessException(f"评分项「{k}」须在 0~100 之间")

    eff = get_effective_score(db, a.id, user.profile_id)
    verify_score(db, a, user.profile_id, eff, rubric, body.expected_draft)
    if eff is not None and eff.status == ScoreStatus.SUBMITTED.value:
        raise BusinessException("您已提交有效评分, 不能重复提交")
    if eff is not None and eff.status == ScoreStatus.REOPENED.value:
        sm.transition(db, sm.SCORE, eff, "supersede", user)
        new = ExaminerScore(assignment_id=a.id, examiner_id=user.profile_id, rubric_id=eff.rubric_id,
                            rubric_version=eff.rubric_version, version=eff.version + 1,
                            status=ScoreStatus.DRAFT.value)
        db.add(new)
        eff = new
    elif eff is None:
        eff = ExaminerScore(assignment_id=a.id, examiner_id=user.profile_id,
                            rubric_id=rubric.id, rubric_version=rubric.version,
                            version=1, status=ScoreStatus.DRAFT.value)
        db.add(eff)
    eff.rubric_id = rubric.id
    eff.rubric_version = rubric.version
    eff.scores_json = json.dumps(body.scores, ensure_ascii=False)
    eff.comment = body.comment
    db.flush()
    sm.transition(db, sm.SCORE, eff, "submit", user)
    notify_score_progress(db, a, s)
    db.add(OperationLog(user_id=user.id, module="DEFENSE", action="SUBMIT_SCORE",
                        detail=f"评委#{user.profile_id}提交席位#{a.id}评分 v{eff.version}"))
    db.commit()
    return ResponseUtil.success({"id": eff.id, "version": eff.version, "status": eff.status}, message="评分已提交并锁定")


# ---------- 成绩汇总与发布(管理员) ----------

@router.get("/defense-results/export-xlsx")
def export_results_xlsx(
    academic_year: str | None = None,
    session_id: int | None = None,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """导出正式答辩成绩总表 Excel(.xlsx), 并写入操作审计日志."""
    from app.shared.cycle import academic_year_for
    from app.shared.doc_export import build_defense_results_xlsx

    year = academic_year or academic_year_for(db)
    stmt = (
        select(DefenseAssignment, DefenseSession, DefenseResult)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .outerjoin(DefenseResult, DefenseResult.assignment_id == DefenseAssignment.id)
        .where(DefenseSession.academic_year == year)
    )
    if session_id is not None:
        stmt = stmt.where(DefenseAssignment.session_id == session_id)
    rows = db.execute(stmt.order_by(DefenseSession.id.asc(), DefenseAssignment.id.asc())).all()
    decision_map = {"PASS": "通过", "FAIL": "不通过", "POSTPONED": "延期/二辩"}
    export_rows = []
    for a, s, r in rows:
        item = assignment_item(db, a)
        score = r.score if r else None
        decision = r.decision if r else None
        if decision != "PASS" or score is None or score < 60:
            grade = "不及格" if r and r.status == ResultStatus.PUBLISHED.value else "—"
        elif score >= 90:
            grade = "优秀"
        elif score >= 80:
            grade = "良好"
        elif score >= 70:
            grade = "中等"
        else:
            grade = "及格"
        export_rows.append({
            "academic_year": s.academic_year,
            "stage": s.stage,
            "stage_cn": STAGE_CN.get(s.stage, s.stage),
            "session_title": s.title or f"场次#{s.id}",
            "student_no": item.get("student_no"),
            "student_name": item.get("student_name"),
            "topic_title": item.get("topic_title"),
            "teacher_name": item.get("teacher_name"),
            "status": r.status if r else "PENDING",
            "status_cn": RESULT_STATUS_CN.get(r.status, r.status) if r else "未汇总",
            "score": score,
            "grade_label": grade,
            "decision_cn": decision_map.get(decision or "", "待定"),
            "published_at": r.published_at if r else None,
        })
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="EXPORT_RESULTS_XLSX",
        detail=f"导出{year}学年正式答辩成绩总表({len(export_rows)}条, session_id={session_id})",
    ))
    db.commit()
    data = build_defense_results_xlsx(export_rows, year)
    fname = f"答辩成绩总表_{year}.xlsx"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@router.get("/defense-results/{result_id}/export-docx")
def export_result_docx(
    result_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """导出单名学生的《正式答辩评分记录与评审签字表》Word(.docx), 盲审评委视角自动脱敏."""
    from app.shared import sysconfig
    from app.shared.doc_export import build_defense_score_sheet_docx

    r = db.get(DefenseResult, result_id)
    if r is None:
        raise ResourceNotFoundException("正式答辩结论不存在")
    a = db.get(DefenseAssignment, r.assignment_id)
    s = db.get(DefenseSession, a.session_id)
    cycle = db.get(GraduationCycle, a.cycle_id)
    if user.role == "STUDENT":
        if cycle is None or cycle.student_id != user.profile_id:
            raise PermissionDeniedException("仅可导出本人的答辩评审表")
        if r.status != ResultStatus.PUBLISHED.value:
            raise BusinessException("答辩结论尚未正式发布，暂不可导出评审表")
        blind = False
    elif user.role == "TEACHER":
        ex = db.execute(
            select(DefenseExaminer).where(
                DefenseExaminer.session_id == s.id, DefenseExaminer.teacher_id == user.profile_id
            )
        ).scalar_one_or_none()
        is_supervisor = cycle is not None and cycle.teacher_id == user.profile_id
        if ex is None and not is_supervisor:
            raise PermissionDeniedException("仅该场次评委、指导教师或管理员可导出评审表")
        blind = is_blind_viewer(s, cycle, user)
    elif user.role == "ADMIN":
        blind = False
    else:
        raise PermissionDeniedException("无权导出答辩评审表")

    seat_info = assignment_item(db, a, blind=blind)
    sc_rows = db.execute(
        select(ExaminerScore, SysUser.real_name)
        .join(TeacherProfile, TeacherProfile.id == ExaminerScore.examiner_id)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(
            ExaminerScore.assignment_id == a.id,
            ExaminerScore.status == ScoreStatus.SUBMITTED.value,
        )
        .order_by(ExaminerScore.id.asc())
    ).all()
    scores = [
        {
            "examiner_name": f"评委#{idx}" if blind else name,
            "scores": _load_body_scores(sc.scores_json),
            "comment": sc.comment,
            "submitted_at": sc.submitted_at,
        }
        for idx, (sc, name) in enumerate(sc_rows, start=1)
    ]
    school_name = (sysconfig.get_all(db).get("school_name") or "").strip()
    data = build_defense_score_sheet_docx(
        {
            "school_name": school_name,
            "academic_year": s.academic_year,
            "stage": s.stage,
            "stage_cn": STAGE_CN.get(s.stage, s.stage),
            "title": s.title,
            "starts_at": s.starts_at,
            "location": s.location or ("线上" if s.online_link else "待定"),
        },
        seat_info,
        scores,
        {
            "score": r.score,
            "decision": r.decision,
            "status": r.status,
            "status_cn": RESULT_STATUS_CN.get(r.status, r.status),
            "published_at": r.published_at,
        },
        qa_minutes=getattr(a, "qa_minutes", None),
        blind=blind,
    )
    tag = seat_info.get("anonymous_code") if blind else (seat_info.get("student_no") or r.id)
    fname = f"答辩评审表_{s.academic_year}_{tag}.docx"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@router.get("/defense-results")
def list_results(session_id: int | None = None, user: CurrentUser = Depends(require_admin),
                 db: Session = Depends(get_db)):
    stmt = select(DefenseAssignment, DefenseResult).outerjoin(
        DefenseResult, DefenseResult.assignment_id == DefenseAssignment.id)
    if session_id is None:
        stmt = stmt.where(DefenseResult.id.is_not(None))
    else:
        stmt = stmt.where(DefenseAssignment.session_id == session_id)
    rows = db.execute(stmt.order_by(DefenseAssignment.id)).all()
    items = []
    for a, r in rows:
        item = assignment_item(db, a)
        item["result"] = {
            "id": r.id, "status": r.status, "status_cn": RESULT_STATUS_CN.get(r.status, r.status),
            "score": r.score, "decision": r.decision,
            "published_at": r.published_at.isoformat() if r.published_at else None,
            "withdraw_reason": r.withdraw_reason,
        } if r is not None else None
        items.append(item)
    return ResponseUtil.success(items)


class ResultGenerate(BaseModel):
    assignment_id: int


@router.post("/defense-results/generate")
def generate_result(body: ResultGenerate, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """为席位生成/取回汇总记录(PENDING), 供预览与发布."""
    a, s, r = load_seat(db, body.assignment_id, lock=True)
    if r is None:
        r = DefenseResult(assignment_id=a.id, cycle_id=a.cycle_id,
                          stage=s.stage, status=ResultStatus.PENDING.value)
        db.add(r)
        db.flush()  # 取到主键; 状态变更随后交给状态机
    if r.status == ResultStatus.PENDING.value:
        # PENDING -> READY(internal 系统动作); 未复算的结论不允许发布
        calculate_result_flow(db, r.id, user)
    db.commit()
    return ResponseUtil.success({"id": r.id, "status": r.status, "status_cn": RESULT_STATUS_CN.get(r.status, r.status),
                                 "score": r.score}, message="汇总记录已生成并完成复算")


@router.post("/defense-results/{result_id}/calculate")
def calculate_result(result_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """复算汇总: PENDING -> READY(重复复算由状态机抛 40003, 保证口径不可被随意改写)."""
    r, computed = calculate_result_flow(db, result_id, user)
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="CALCULATE_RESULT",
                        detail=f"复算结论#{r.id}: {computed['score']}({computed['decision']}) "
                               f"精确分 {computed['score_precise']} 样本 {computed['valid_count']}/{computed['min_required']}"))
    db.commit()
    return ResponseUtil.success({"id": r.id, "status": r.status, "score": r.score,
                                 "score_precise": computed["score_precise"], "decision": r.decision},
                                message="结论已复算")


@router.get("/defense-assignments/{assignment_id}/result-preview")
def preview_assignment(assignment_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """管理员可在正式结论生成之前核对样本和发布条件。读取不改变任何业务状态。"""
    seat, session, result = load_seat(db, assignment_id)
    preview, _ = build_preview(db, seat, session, result)
    # 与 list_sessions 相同排序，通知直达跨学年或后续分页时无需逐页扫描。
    preview["session_offset"] = db.scalar(select(func.count(DefenseSession.id)).where(
        DefenseSession.academic_year == session.academic_year,
        or_(DefenseSession.starts_at > session.starts_at,
            (DefenseSession.starts_at == session.starts_at) & (DefenseSession.id > session.id))))
    return ResponseUtil.success(preview)


@router.get("/defense-results/{result_id}/preview")
def preview_result(result_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    result = db.get(DefenseResult, result_id)
    if result is None:
        raise ResourceNotFoundException("结论不存在")
    return preview_assignment(result.assignment_id, user, db)


class PublishPreview(BaseModel):
    expected_context: str = Field(min_length=64, max_length=64)


def _finish_publication(db: Session, result_id: int, user: CurrentUser, reviewed: dict | None = None):
    r, computed = publish_result_flow(db, result_id, user, reviewed=reviewed)
    a = db.get(DefenseAssignment, r.assignment_id)
    s = db.get(DefenseSession, a.session_id)
    cycle = db.get(GraduationCycle, a.cycle_id)
    db.add(OperationLog(user_id=user.id, module="DEFENSE", action="PUBLISH_RESULT",
                        detail=f"发布席位#{a.id}正式结论: {computed['score']}分 {computed['decision']}"))
    label = STAGE_CN.get(s.stage, s.stage)
    notify_workflow(db, student_id=cycle.student_id, category="REVIEW_RESULT", title=f"{label}结论已发布",
                    content=f"您的{label}结论已发布，请在我的答辩查看正式结果和后续安排。",
                    business_type="DEFENSE_RESULT", business_id=r.id)
    db.commit()
    return ResponseUtil.success({"id": r.id, "score": r.score, "decision": r.decision, "status": r.status},
                                message="正式结论已发布")


@router.post("/defense-assignments/{assignment_id}/publish-result")
def publish_preview(assignment_id: int, body: PublishPreview, user: CurrentUser = Depends(require_admin),
                    db: Session = Depends(get_db)):
    """管理员确认后在同一事务内复核预览、按需生成汇总及发布。校验失败不留半成品。"""
    seat, session, result = load_seat(db, assignment_id, lock=True)
    preview, reviewed = check_preview(db, seat, session, result, body.expected_context)
    if not preview["publishable"]:
        raise BusinessException("当前结论不能发布，请核对到场记录、有效评分、复核进度和结论状态", 40003)
    if result is None:
        result = DefenseResult(assignment_id=seat.id, cycle_id=seat.cycle_id,
                               stage=session.stage, status=ResultStatus.PENDING.value)
        db.add(result)
        db.flush()
    if result.status in (ResultStatus.PENDING.value, ResultStatus.WITHDRAWN.value):
        # 正式分值在 _finish_publication 内重新计算并比较，再与结论快照一并写入。
        sm.transition(db, sm.RESULT, result, "compute", user)
    return _finish_publication(db, result.id, user, reviewed)


@router.post("/defense-results/{result_id}/publish")
def publish_result(result_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """保留已生成结论的显式发布入口，同样复核评委是否已重交。"""
    return _finish_publication(db, result_id, user)


class WithdrawRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=500)
    expected_context: str | None = Field(default=None, min_length=64, max_length=64)


def _notify_recheck(db: Session, seat: DefenseAssignment):
    cycle = db.get(GraduationCycle, seat.cycle_id)
    notify_workflow(db, student_id=cycle.student_id, category="REVIEW_RESULT", title="成绩复核通知",
                    content="您的答辩成绩正在复核中，复核完成后将重新发布。",
                    business_type="DEFENSE_ASSIGNMENT", business_id=seat.id)


@router.post("/defense-results/{result_id}/withdraw")
def withdraw_result(result_id: int, body: WithdrawRequest, user: CurrentUser = Depends(require_admin),
                    db: Session = Depends(get_db)):
    assignment_id = db.scalar(select(DefenseResult.assignment_id).where(DefenseResult.id == result_id))
    if assignment_id is None:
        raise ResourceNotFoundException("结论不存在")
    seat, session, result = load_seat(db, assignment_id, lock=True)
    if body.expected_context:
        check_preview(db, seat, session, result, body.expected_context)
    r = withdraw_result_flow(db, result_id, user, body.reason)
    db.add(OperationLog(user_id=user.id, module="DEFENSE", action="WITHDRAW_RESULT",
                        detail=f"撤回结论#{r.id}: {body.reason}"))
    _notify_recheck(db, seat)
    db.commit()
    return ResponseUtil.success({"id": r.id, "status": r.status}, message="结论已撤回, 学生端显示复核中")


class ReopenRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=500)
    expected_context: str | None = Field(default=None, min_length=64, max_length=64)


@router.post("/examiner-scores/{score_id}/reopen")
def reopen_score(score_id: int, body: ReopenRequest, user: CurrentUser = Depends(require_admin),
                 db: Session = Depends(get_db)):
    """只重开管理员选定的一位评委的评分，其余已提交记录保持锁定。"""
    assignment_id = db.scalar(select(ExaminerScore.assignment_id).where(ExaminerScore.id == score_id))
    if assignment_id is None:
        raise ResourceNotFoundException("评分记录不存在")
    seat, session, result = load_seat(db, assignment_id, lock=True)
    if body.expected_context:
        check_preview(db, seat, session, result, body.expected_context)
    eff = db.get(ExaminerScore, score_id, with_for_update=True, populate_existing=True)
    if eff is None or eff.status != ScoreStatus.SUBMITTED.value:
        raise BusinessException("仅已提交评分可重开")
    if session.status not in SCORING_SESSION_STATES or not db.scalar(select(DefenseExaminer.id).where(
            DefenseExaminer.session_id == session.id, DefenseExaminer.teacher_id == eff.examiner_id)):
        raise BusinessException("该评委已无法在本场次重交，请先核对答辩安排")
    reason = body.reason.strip()
    if len(reason) < 2:
        raise BusinessException("请填写具体复核原因")
    sm.transition(db, sm.SCORE, eff, "reopen", user, comment=reason)
    if result is not None:
        was_published = result.status == ResultStatus.PUBLISHED.value
        mark_result_under_review(db, result, reason, actor=user)
        if was_published:
            _notify_recheck(db, seat)
    notify_workflow(db, teacher_id=eff.examiner_id, title="评分复核重开通知",
                    content=f"管理员已重开您的一份评分，请核对并重新提交。原因为{reason}",
                    business_type="DEFENSE_ASSIGNMENT", business_id=seat.id)
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="REOPEN_SCORE",
                        detail=f"重开评分#{score_id}: {reason}"))
    db.commit()
    return ResponseUtil.success({"id": eff.id, "status": eff.status}, message="评分已重开, 等待评委修改")


# ---------- 学生: 我的答辩 ----------

class ScheduleAcknowledgment(BaseModel):
    revision: int = Field(ge=0)


@router.post("/defense-assignments/{assignment_id}/acknowledge")
def acknowledge(assignment_id: int, body: ScheduleAcknowledgment | None = None,
                user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    a = _get_assignment_or_404(db, assignment_id)
    _ensure_student_own_assignment(db, a, user)
    # 与改期、移出名单共用场次行锁；拿锁后重读席位，不能把旧安排的确认写到新安排上。
    session = load_session(db, a.session_id)
    a = db.get(DefenseAssignment, assignment_id, with_for_update=True, populate_existing=True)
    if a is None:
        raise ResourceNotFoundException("该答辩席位已移除")
    if session.status not in (SessionStatus.PUBLISHED.value, SessionStatus.IN_PROGRESS.value) or a.seat_status != SeatStatus.SCHEDULED.value:
        raise BusinessException("当前席位无需确认，请查看最新答辩安排")
    if body is not None and session.revision != body.revision:
        raise ConflictException("答辩安排已更新，请核对最新安排后再次确认")
    if a.acknowledged_at is None:
        a.acknowledged_at = datetime.now()
        db.flush()
        # 多人场次只在本轮最后一位学生确认时通知教务，改期清空确认时间后可再次通知。
        waiting = db.scalar(select(DefenseAssignment.id).where(
            DefenseAssignment.session_id == session.id, DefenseAssignment.seat_status == SeatStatus.SCHEDULED.value,
            DefenseAssignment.acknowledged_at.is_(None),
        ).limit(1))
        if waiting is None:
            notify_workflow(db, admins=True, title="答辩安排已全部确认",
                            content=f"{session.title or STAGE_CN.get(session.stage, session.stage)}的待到场学生已全部确认本次安排。",
                            business_type="DEFENSE_SESSION", business_id=session.id)
    db.commit()
    return ResponseUtil.success(message="已确认")


# ---------- 评分表配置 ----------

class RubricCreate(BaseModel):
    academic_year: str = Field(min_length=4, max_length=32)
    stage: str = Field(pattern="^(OPENING|MIDTERM|FINAL)$")
    college_id: int | None = None
    min_examiners: int = Field(default=3, ge=1, le=20)
    weights: list[dict] = Field(min_length=1, description='[{"name":"报告质量","weight":40}]')
    pass_line: int = Field(default=60, ge=0, le=100)


@rubric_router.get("")
def list_rubrics(academic_year: str | None = None, stage: str | None = None,
                 user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    conds = []
    if academic_year:
        conds.append(ReviewRubric.academic_year == academic_year)
    if stage:
        conds.append(ReviewRubric.stage == stage)
    rows = db.execute(select(ReviewRubric).where(*conds).order_by(ReviewRubric.id.desc())).scalars().all()
    return ResponseUtil.success([{
        "id": r.id, "academic_year": r.academic_year, "stage": r.stage, "stage_cn": STAGE_CN.get(r.stage, r.stage),
        "college_id": r.college_id, "version": r.version, "min_examiners": r.min_examiners,
        "weights": json.loads(r.weights_json), "pass_line": r.pass_line,
        "enabled": bool(r.enabled), "frozen_at": r.frozen_at.isoformat() if r.frozen_at else None,
    } for r in rows])


def _next_rubric_version(db: Session, body: RubricCreate) -> int:
    last = db.scalar(select(ReviewRubric.version).where(
        ReviewRubric.academic_year == body.academic_year, ReviewRubric.stage == body.stage,
        ReviewRubric.college_id == body.college_id,
    ).order_by(ReviewRubric.version.desc(), ReviewRubric.id.desc()).limit(1).with_for_update())
    return (last or 0) + 1


@rubric_router.post("")
def create_rubric(body: RubricCreate, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    _check_weights(body.weights)
    r = ReviewRubric(academic_year=body.academic_year, stage=body.stage, college_id=body.college_id,
                     min_examiners=body.min_examiners, pass_line=body.pass_line,
                     weights_json=json.dumps(body.weights, ensure_ascii=False), enabled=0, version=_next_rubric_version(db, body))
    db.add(r)
    db.flush()
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="CREATE_RUBRIC",
                        detail=f"创建评分表#{r.id}，版本{r.version}"))
    db.commit()
    return ResponseUtil.success({"id": r.id}, message="评分表已创建(未启用)")


@rubric_router.put("/{rubric_id}")
def update_rubric(rubric_id: int, body: RubricCreate, user: CurrentUser = Depends(require_admin),
                  db: Session = Depends(get_db)):
    """修改评分表产生新版本; 已启用版本冻结不可改(roadmap P2: 修改评分可追溯)."""
    old = db.get(ReviewRubric, rubric_id)
    if old is None:
        raise ResourceNotFoundException("评分表不存在")
    if old.enabled == 1:
        raise BusinessException("已启用的评分表版本已冻结, 请创建新版本")
    _check_weights(body.weights)
    old.enabled = 0
    new = ReviewRubric(academic_year=body.academic_year, stage=body.stage, college_id=body.college_id,
                       min_examiners=body.min_examiners, pass_line=body.pass_line,
                       weights_json=json.dumps(body.weights, ensure_ascii=False),
                       enabled=0, version=_next_rubric_version(db, body))
    db.add(new)
    db.flush()
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="UPDATE_RUBRIC",
                        detail=f"评分表#{rubric_id}生成新版本#{new.id}，版本{new.version}"))
    db.commit()
    return ResponseUtil.success({"id": new.id, "version": new.version}, message="已生成新版本评分表")


@rubric_router.post("/{rubric_id}/enable")
def enable_rubric(rubric_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    r = db.get(ReviewRubric, rubric_id)
    if r is None:
        raise ResourceNotFoundException("评分表不存在")
    others = db.execute(select(ReviewRubric).where(
        ReviewRubric.academic_year == r.academic_year, ReviewRubric.stage == r.stage,
        ReviewRubric.college_id == r.college_id if r.college_id is not None else ReviewRubric.college_id.is_(None),
        ReviewRubric.enabled == 1,
    )).scalars().all()
    for o in others:
        o.enabled = 0
    r.enabled = 1
    r.frozen_at = datetime.now()
    db.add(OperationLog(user_id=user.id, username=user.username, module="DEFENSE", action="ENABLE_RUBRIC",
                        detail=f"启用评分表#{r.id}，版本{r.version}"))
    db.commit()
    return ResponseUtil.success({"id": r.id, "version": r.version}, message="评分表已启用并冻结")


def _check_weights(weights: list[dict]) -> None:
    names = set()
    total = 0
    for it in weights:
        name = (it.get("name") or "").strip()
        w = it.get("weight")
        if not name:
            raise BusinessException("评分项名称不能为空")
        if name in names:
            raise BusinessException(f"评分项重复: {name}")
        if not isinstance(w, (int, float)) or w <= 0:
            raise BusinessException(f"评分项「{name}」权重必须大于 0")
        names.add(name)
        total += w
    if total != 100:
        raise BusinessException(f"评分项权重合计必须为 100%, 当前 {total}%")


# ---------- 三方加权评阅(导师评阅 + 交叉盲审评阅人) (G3) ----------

class PeerAssignRequest(BaseModel):
    cycle_ids: list[int] | None = Field(default=None, description="指定学生流程ID; 为空时为当前学年未分配评阅人的已选题学生自动交叉分配")
    teacher_id: int | None = Field(default=None, description="指定评阅教师 profile_id; 为空时自动轮询分配(强制回避直属导师)")
    is_blind: bool = Field(default=True, description="是否开启盲审脱敏")
    academic_year: str | None = None


class EvaluationSubmitRequest(BaseModel):
    score: float = Field(ge=0, le=100)
    comment: str | None = Field(default=None, max_length=2000)
    submit: bool = Field(default=True, description="True=正式提交, False=暂存草稿")


@router.get("/admin/evaluations")
def admin_list_evaluations(
    academic_year: str | None = None,
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """教务查看当前学年所有已选题学生的导师评阅分与交叉评阅人分配/打分情况."""
    from app.shared.cycle import academic_year_for

    year = academic_year or academic_year_for(db)
    cycles = db.execute(
        select(GraduationCycle).where(
            GraduationCycle.academic_year == year,
            GraduationCycle.status == "ACTIVE",
            GraduationCycle.topic_id.is_not(None),
        ).order_by(GraduationCycle.id.asc())
    ).scalars().all()
    cycle_ids = [c.id for c in cycles]
    evals = db.execute(
        select(ThesisEvaluation).where(ThesisEvaluation.cycle_id.in_(cycle_ids))
    ).scalars().all() if cycle_ids else []
    eval_by_key = {(e.cycle_id, e.evaluator_role): e for e in evals}

    stu_ids = {c.student_id for c in cycles}
    tea_ids = {c.teacher_id for c in cycles if c.teacher_id} | {e.evaluator_teacher_id for e in evals}
    topic_ids = {c.topic_id for c in cycles if c.topic_id}

    stu_map = {
        sp.id: (u.real_name, sp.student_no)
        for sp, u in (db.execute(
            select(StudentProfile, SysUser).join(SysUser, SysUser.id == StudentProfile.user_id)
            .where(StudentProfile.id.in_(stu_ids))
        ).all() if stu_ids else [])
    }
    tea_map = dict(db.execute(
        select(TeacherProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(TeacherProfile.id.in_(tea_ids))
    ).all()) if tea_ids else {}
    topic_map = dict(db.execute(
        select(GraduationTopic.id, GraduationTopic.title).where(GraduationTopic.id.in_(topic_ids))
    ).all()) if topic_ids else {}

    items = []
    for c in cycles:
        sname, sno = stu_map.get(c.student_id, ("—", "—"))
        sup = eval_by_key.get((c.id, "SUPERVISOR"))
        peer = eval_by_key.get((c.id, "PEER_REVIEWER"))
        items.append({
            "cycle_id": c.id,
            "student_id": c.student_id,
            "student_name": sname,
            "student_no": sno,
            "topic_title": topic_map.get(c.topic_id, "—"),
            "teacher_id": c.teacher_id,
            "teacher_name": tea_map.get(c.teacher_id, "—"),
            "supervisor_eval": {
                "id": sup.id, "score": float(sup.score) if sup.score is not None else None,
                "status": sup.status, "comment": sup.comment,
                "submitted_at": sup.submitted_at.isoformat() if sup.submitted_at else None,
            } if sup else None,
            "peer_eval": {
                "id": peer.id, "teacher_id": peer.evaluator_teacher_id,
                "teacher_name": tea_map.get(peer.evaluator_teacher_id, "—"),
                "score": float(peer.score) if peer.score is not None else None,
                "status": peer.status, "is_blind": bool(peer.is_blind), "comment": peer.comment,
                "submitted_at": peer.submitted_at.isoformat() if peer.submitted_at else None,
            } if peer else None,
        })
    return ResponseUtil.success({"academic_year": year, "items": items})


@router.post("/admin/evaluations/assign-peer")
def admin_assign_peer_reviewers(
    body: PeerAssignRequest,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """教务手动指定或一键交叉随机分配评阅教师(强制回避直属导师)."""
    from app.shared.cycle import academic_year_for

    year = body.academic_year or academic_year_for(db)
    if body.cycle_ids:
        cycles = db.execute(
            select(GraduationCycle).where(GraduationCycle.id.in_(body.cycle_ids), GraduationCycle.topic_id.is_not(None))
        ).scalars().all()
    else:
        existing_peer_cycles = select(ThesisEvaluation.cycle_id).where(ThesisEvaluation.evaluator_role == "PEER_REVIEWER")
        cycles = db.execute(
            select(GraduationCycle).where(
                GraduationCycle.academic_year == year,
                GraduationCycle.status == "ACTIVE",
                GraduationCycle.topic_id.is_not(None),
                ~GraduationCycle.id.in_(existing_peer_cycles),
            ).order_by(GraduationCycle.id.asc())
        ).scalars().all()

    if not cycles:
        return ResponseUtil.success({"assigned": 0, "skipped": 0}, message="当前没有待分配交叉评阅人的学生")

    active_teachers = list(db.execute(
        select(TeacherProfile.id)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(SysUser.role == "TEACHER", SysUser.status == 1, SysUser.deleted_at.is_(None))
        .order_by(TeacherProfile.id.asc())
    ).scalars().all())
    if body.teacher_id is not None and body.teacher_id not in active_teachers:
        raise ResourceNotFoundException("指定的评阅教师不存在或已停用")

    assigned = 0
    skipped = 0
    rr_idx = 0
    for c in cycles:
        if body.teacher_id is not None:
            if c.teacher_id == body.teacher_id:
                if len(cycles) == 1:
                    raise ConflictException("交叉评阅回避：不能将学生的直属指导教师指派为该生评阅人")
                skipped += 1
                continue
            chosen_tid = body.teacher_id
        else:
            pool = [tid for tid in active_teachers if tid != c.teacher_id]
            if not pool:
                skipped += 1
                continue
            chosen_tid = pool[rr_idx % len(pool)]
            rr_idx += 1

        existing = db.execute(
            select(ThesisEvaluation).where(
                ThesisEvaluation.cycle_id == c.id,
                ThesisEvaluation.evaluator_role == "PEER_REVIEWER",
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(ThesisEvaluation(
                cycle_id=c.id,
                student_id=c.student_id,
                evaluator_role="PEER_REVIEWER",
                evaluator_teacher_id=chosen_tid,
                status="ASSIGNED",
                is_blind=body.is_blind,
            ))
        else:
            existing.evaluator_teacher_id = chosen_tid
            existing.is_blind = body.is_blind
        assigned += 1

    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="ASSIGN_PEER_REVIEWER",
        detail=f"分配交叉评阅人 {assigned} 人(跳过 {skipped}, blind={body.is_blind})",
    ))
    db.commit()
    return ResponseUtil.success({"assigned": assigned, "skipped": skipped}, message=f"已成功分配 {assigned} 名学生的交叉评阅人")


@router.get("/teacher/evaluations")
def teacher_list_evaluations(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """教师查看待完成的「指导教师评阅」与「交叉评阅人评阅」任务(盲审自动脱敏)."""
    from app.shared.cycle import academic_year_for

    if user.role != "TEACHER":
        raise PermissionDeniedException("仅教师可查看评阅评分任务")
    year = academic_year_for(db)
    guided_cycles = db.execute(
        select(GraduationCycle).where(
            GraduationCycle.academic_year == year,
            GraduationCycle.status == "ACTIVE",
            GraduationCycle.teacher_id == user.profile_id,
            GraduationCycle.topic_id.is_not(None),
        )
    ).scalars().all()
    if guided_cycles:
        g_ids = [c.id for c in guided_cycles]
        has_sup = set(db.scalars(
            select(ThesisEvaluation.cycle_id).where(
                ThesisEvaluation.cycle_id.in_(g_ids),
                ThesisEvaluation.evaluator_role == "SUPERVISOR",
            )
        ).all())
        created_any = False
        for c in guided_cycles:
            if c.id not in has_sup:
                db.add(ThesisEvaluation(
                    cycle_id=c.id, student_id=c.student_id,
                    evaluator_role="SUPERVISOR", evaluator_teacher_id=user.profile_id,
                    status="ASSIGNED", is_blind=False,
                ))
                created_any = True
        if created_any:
            db.commit()

    rows = db.execute(
        select(ThesisEvaluation, GraduationCycle)
        .join(GraduationCycle, GraduationCycle.id == ThesisEvaluation.cycle_id)
        .where(
            ThesisEvaluation.evaluator_teacher_id == user.profile_id,
            GraduationCycle.academic_year == year,
        )
        .order_by(ThesisEvaluation.evaluator_role.asc(), ThesisEvaluation.id.desc())
    ).all()
    items = []
    for ev, c in rows:
        blind = bool(ev.is_blind and ev.evaluator_role == "PEER_REVIEWER")
        sp = db.get(StudentProfile, ev.student_id)
        stu_u = db.get(SysUser, sp.user_id) if (sp and not blind) else None
        topic = db.get(GraduationTopic, c.topic_id) if c.topic_id else None
        items.append({
            "id": ev.id,
            "cycle_id": ev.cycle_id,
            "evaluator_role": ev.evaluator_role,
            "role_cn": "指导教师评阅" if ev.evaluator_role == "SUPERVISOR" else "交叉评阅（盲审）" if blind else "交叉评阅",
            "is_blind": blind,
            "student_name": f"盲审论文 #{ev.cycle_id}" if blind else (stu_u.real_name if stu_u else "—"),
            "student_no": f"BLIND-{ev.cycle_id}" if blind else (sp.student_no if sp else "—"),
            "topic_title": topic.title if topic else "—",
            "score": float(ev.score) if ev.score is not None else None,
            "comment": ev.comment,
            "status": ev.status,
            "status_cn": "已提交" if ev.status == "SUBMITTED" else "待评分",
            "submitted_at": ev.submitted_at.isoformat() if ev.submitted_at else None,
        })
    return ResponseUtil.success(items)


@router.put("/teacher/evaluations/{eval_id}")
def teacher_submit_evaluation(
    eval_id: int,
    body: EvaluationSubmitRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """教师提交或暂存指导教师评阅分 / 交叉评阅人评分."""
    if user.role != "TEACHER":
        raise PermissionDeniedException("仅教师可提交评阅评分")
    ev = db.get(ThesisEvaluation, eval_id, with_for_update=True)
    if ev is None or ev.evaluator_teacher_id != user.profile_id:
        raise ResourceNotFoundException("评阅任务不存在或无权操作")
    ev.score = round(body.score, 1)
    ev.comment = (body.comment or "").strip() or None
    if body.submit:
        ev.status = "SUBMITTED"
        ev.submitted_at = datetime.now()
    else:
        ev.status = "ASSIGNED"
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="SUBMIT_EVALUATION",
        detail=f"{ev.evaluator_role} 评阅#{ev.id} cycle#{ev.cycle_id}: {ev.score}分 ({ev.status})",
    ))
    db.commit()
    return ResponseUtil.success({
        "id": ev.id, "score": float(ev.score), "status": ev.status,
        "submitted_at": ev.submitted_at.isoformat() if ev.submitted_at else None,
    }, message="评阅评分已提交" if body.submit else "评阅草稿已暂存")


# ---------- G4: 缓/延期答辩二级审批流 ----------

DEFERRAL_STATUS_CN = {
    "PENDING_TEACHER": "待导师初审",
    "PENDING_ADMIN": "待教务终审",
    "APPROVED": "已批准缓答辩",
    "REJECTED": "已驳回",
    "CANCELLED": "已撤回",
}


class DeferralCreateRequest(BaseModel):
    stage: str = Field(default="FINAL", pattern="^(OPENING|MIDTERM|FINAL)$")
    assignment_id: int | None = None
    reason: str = Field(min_length=5, max_length=2000)
    attachment_file_id: int | None = None


class DeferralReviewRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


def _deferral_dict(db: Session, req: DefenseDeferralRequest) -> dict:
    sp = db.get(StudentProfile, req.student_id)
    stu_u = db.get(SysUser, sp.user_id) if sp else None
    tp = db.get(TeacherProfile, req.teacher_id)
    tea_u = db.get(SysUser, tp.user_id) if tp else None
    cycle = db.get(GraduationCycle, req.cycle_id)
    topic = db.get(GraduationTopic, cycle.topic_id) if (cycle and cycle.topic_id) else None
    session_title = None
    if req.assignment_id:
        asgn = db.get(DefenseAssignment, req.assignment_id)
        if asgn:
            sess = db.get(DefenseSession, asgn.session_id)
            if sess:
                session_title = sess.title or f"场次#{sess.id}"
    return {
        "id": req.id,
        "cycle_id": req.cycle_id,
        "student_id": req.student_id,
        "student_name": stu_u.real_name if stu_u else "—",
        "student_no": sp.student_no if sp else "—",
        "teacher_id": req.teacher_id,
        "teacher_name": tea_u.real_name if tea_u else "—",
        "topic_title": topic.title if topic else "—",
        "stage": req.stage,
        "stage_cn": STAGE_CN.get(req.stage, req.stage),
        "assignment_id": req.assignment_id,
        "session_title": session_title,
        "reason": req.reason,
        "attachment_file_id": req.attachment_file_id,
        "status": req.status,
        "status_cn": DEFERRAL_STATUS_CN.get(req.status, req.status),
        "teacher_comment": req.teacher_comment,
        "teacher_reviewed_at": req.teacher_reviewed_at.isoformat() if req.teacher_reviewed_at else None,
        "admin_comment": req.admin_comment,
        "admin_reviewed_at": req.admin_reviewed_at.isoformat() if req.admin_reviewed_at else None,
        "created_at": req.created_at.isoformat() if req.created_at else None,
    }


@router.get("/student/defense-deferrals")
def student_list_deferrals(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "STUDENT":
        raise PermissionDeniedException("仅学生可查看本人的缓答辩申请")
    rows = db.scalars(
        select(DefenseDeferralRequest)
        .where(DefenseDeferralRequest.student_id == user.profile_id)
        .order_by(DefenseDeferralRequest.id.desc())
    ).all()
    return ResponseUtil.success([_deferral_dict(db, r) for r in rows])


@router.post("/student/defense-deferrals")
def student_create_deferral(
    body: DeferralCreateRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.shared.cycle import get_active_cycle

    if user.role != "STUDENT":
        raise PermissionDeniedException("仅学生可发起缓/延期答辩申请")
    cycle = get_active_cycle(db, user.profile_id)
    if cycle is None or cycle.teacher_id is None:
        raise BusinessException("当前学年尚未确定指导教师，无法发起缓答辩申请")

    dup = db.scalar(
        select(DefenseDeferralRequest.id).where(
            DefenseDeferralRequest.cycle_id == cycle.id,
            DefenseDeferralRequest.stage == body.stage,
            DefenseDeferralRequest.status.in_(["PENDING_TEACHER", "PENDING_ADMIN"]),
        )
    )
    if dup is not None:
        raise ConflictException("该阶段已有进行中的缓答辩申请，请勿重复提交")

    asgn_id = body.assignment_id
    if asgn_id is not None:
        asgn = db.get(DefenseAssignment, asgn_id)
        if asgn is None or asgn.cycle_id != cycle.id:
            raise ResourceNotFoundException("关联的答辩席位不存在或不属于本人")
    else:
        latest_asgn = db.scalar(
            select(DefenseAssignment.id)
            .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
            .where(
                DefenseAssignment.cycle_id == cycle.id,
                DefenseSession.stage == body.stage,
                DefenseSession.status != SessionStatus.CANCELLED.value,
                DefenseAssignment.seat_status.in_([SeatStatus.SCHEDULED.value, SeatStatus.ATTENDED.value]),
            )
            .order_by(DefenseAssignment.id.desc())
            .limit(1)
        )
        asgn_id = latest_asgn

    req = DefenseDeferralRequest(
        cycle_id=cycle.id,
        student_id=user.profile_id,
        teacher_id=cycle.teacher_id,
        stage=body.stage,
        assignment_id=asgn_id,
        reason=body.reason.strip(),
        attachment_file_id=body.attachment_file_id,
        status="PENDING_TEACHER",
    )
    db.add(req)
    db.flush()
    tp = db.get(TeacherProfile, cycle.teacher_id)
    if tp:
        push_notification(
            db, user_id=tp.user_id, type="SYSTEM",
            title="学生提交缓答辩申请",
            content=f"学生已提交{STAGE_CN.get(body.stage, body.stage)}缓/延期答辩申请，请尽快初审。",
            business_type="DEFENSE_DEFERRAL", business_id=req.id,
        )
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="CREATE_DEFERRAL",
        detail=f"发起{body.stage}缓答辩申请#{req.id}",
    ))
    db.commit()
    return ResponseUtil.success(_deferral_dict(db, req), message="缓答辩申请已提交，等待指导教师初审")


@router.post("/student/defense-deferrals/{req_id}/cancel")
def student_cancel_deferral(
    req_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "STUDENT":
        raise PermissionDeniedException("仅学生可撤回本人的缓答辩申请")
    req = db.get(DefenseDeferralRequest, req_id, with_for_update=True)
    if req is None or req.student_id != user.profile_id:
        raise ResourceNotFoundException("缓答辩申请不存在")
    sm.transition(db, sm.DEFENSE_DEFERRAL, req, "cancel", user)
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="CANCEL_DEFERRAL",
        detail=f"学生撤回缓答辩申请#{req.id}",
    ))
    db.commit()
    return ResponseUtil.success(_deferral_dict(db, req), message="已撤回缓答辩申请")


@router.get("/teacher/defense-deferrals")
def teacher_list_deferrals(
    status: str | None = None,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "TEACHER":
        raise PermissionDeniedException("仅教师可查看指导学生的缓答辩申请")
    stmt = select(DefenseDeferralRequest).where(DefenseDeferralRequest.teacher_id == user.profile_id)
    if status:
        stmt = stmt.where(DefenseDeferralRequest.status == status)
    rows = db.scalars(stmt.order_by(DefenseDeferralRequest.id.desc())).all()
    return ResponseUtil.success([_deferral_dict(db, r) for r in rows])


@router.post("/teacher/defense-deferrals/{req_id}/approve")
def teacher_approve_deferral(
    req_id: int,
    body: DeferralReviewRequest = DeferralReviewRequest(),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "TEACHER":
        raise PermissionDeniedException("仅指导教师可初审缓答辩申请")
    req = db.get(DefenseDeferralRequest, req_id, with_for_update=True)
    if req is None or req.teacher_id != user.profile_id:
        raise ResourceNotFoundException("缓答辩申请不存在或无权审批")
    comment = (body.comment or "").strip() or None
    sm.transition(db, sm.DEFENSE_DEFERRAL, req, "teacher_approve", user, comment=comment)
    req.teacher_comment = comment
    req.teacher_reviewed_at = datetime.now()
    for admin_uid in db.scalars(select(SysUser.id).where(SysUser.role == "ADMIN", SysUser.status == 1)).all():
        push_notification(
            db, user_id=admin_uid, type="SYSTEM",
            title="待终审：学生缓答辩申请",
            content=f"缓答辩申请#{req.id}（{STAGE_CN.get(req.stage, req.stage)}）已获指导教师同意，请教务终审。",
            business_type="DEFENSE_DEFERRAL", business_id=req.id,
        )
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="TEACHER_APPROVE_DEFERRAL",
        detail=f"导师初审通过缓答辩申请#{req.id}",
    ))
    db.commit()
    return ResponseUtil.success(_deferral_dict(db, req), message="已同意并流转至教务终审")


@router.post("/teacher/defense-deferrals/{req_id}/reject")
def teacher_reject_deferral(
    req_id: int,
    body: DeferralReviewRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "TEACHER":
        raise PermissionDeniedException("仅指导教师可初审缓答辩申请")
    req = db.get(DefenseDeferralRequest, req_id, with_for_update=True)
    if req is None or req.teacher_id != user.profile_id:
        raise ResourceNotFoundException("缓答辩申请不存在或无权审批")
    reason = (body.comment or "").strip()
    if not reason:
        raise BusinessException("驳回缓答辩申请必须填写原因")
    sm.transition(db, sm.DEFENSE_DEFERRAL, req, "teacher_reject", user, comment=reason)
    req.teacher_comment = reason
    req.teacher_reviewed_at = datetime.now()
    sp = db.get(StudentProfile, req.student_id)
    if sp:
        push_notification(
            db, user_id=sp.user_id, type="REVIEW_RESULT",
            title="缓答辩申请未通过导师初审",
            content=f"您的{STAGE_CN.get(req.stage, req.stage)}缓答辩申请被导师驳回：{reason}",
            business_type="DEFENSE_DEFERRAL", business_id=req.id,
        )
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="TEACHER_REJECT_DEFERRAL",
        detail=f"导师驳回缓答辩申请#{req.id}: {reason}",
    ))
    db.commit()
    return ResponseUtil.success(_deferral_dict(db, req), message="已驳回该缓答辩申请")


@router.get("/admin/defense-deferrals")
def admin_list_deferrals(
    status: str | None = None,
    academic_year: str | None = None,
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = (
        select(DefenseDeferralRequest)
        .join(GraduationCycle, GraduationCycle.id == DefenseDeferralRequest.cycle_id)
    )
    if status:
        stmt = stmt.where(DefenseDeferralRequest.status == status)
    if academic_year:
        stmt = stmt.where(GraduationCycle.academic_year == academic_year)
    rows = db.scalars(stmt.order_by(DefenseDeferralRequest.id.desc())).all()
    return ResponseUtil.success([_deferral_dict(db, r) for r in rows])


@router.post("/admin/defense-deferrals/{req_id}/approve")
def admin_approve_deferral(
    req_id: int,
    body: DeferralReviewRequest = DeferralReviewRequest(),
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """教务终审通过缓答辩申请: 自动将对应席位标记 POSTPONED, 学生自动进入二辩候选池."""
    req = db.get(DefenseDeferralRequest, req_id, with_for_update=True)
    if req is None:
        raise ResourceNotFoundException("缓答辩申请不存在")
    comment = (body.comment or "").strip() or None
    sm.transition(db, sm.DEFENSE_DEFERRAL, req, "admin_approve", user, comment=comment)
    req.admin_comment = comment
    req.admin_reviewed_by = user.id
    req.admin_reviewed_at = datetime.now()

    target_asgn = None
    if req.assignment_id:
        target_asgn = db.get(DefenseAssignment, req.assignment_id)
    if target_asgn is None:
        target_asgn = db.scalar(
            select(DefenseAssignment)
            .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
            .where(
                DefenseAssignment.cycle_id == req.cycle_id,
                DefenseSession.stage == req.stage,
                DefenseSession.status != SessionStatus.CANCELLED.value,
                DefenseAssignment.seat_status.in_([SeatStatus.SCHEDULED.value, SeatStatus.ATTENDED.value]),
            )
            .order_by(DefenseAssignment.id.desc())
            .limit(1)
        )
    seat_postponed = False
    if target_asgn is not None and target_asgn.seat_status in (SeatStatus.SCHEDULED.value, SeatStatus.ATTENDED.value):
        mark_seat(db, target_asgn, SeatStatus.POSTPONED.value, user, remark=f"缓答辩申请#{req.id}已批准: {req.reason[:120]}")
        req.assignment_id = target_asgn.id
        seat_postponed = True

    sp = db.get(StudentProfile, req.student_id)
    if sp:
        push_notification(
            db, user_id=sp.user_id, type="REVIEW_RESULT",
            title="缓答辩申请已获教务批准",
            content=f"您的{STAGE_CN.get(req.stage, req.stage)}缓答辩申请已批准，请等待教务安排补/二辩场次。",
            business_type="DEFENSE_DEFERRAL", business_id=req.id,
        )
    tp = db.get(TeacherProfile, req.teacher_id)
    if tp:
        push_notification(
            db, user_id=tp.user_id, type="SYSTEM",
            title="指导学生缓答辩已批准",
            content=f"缓答辩申请#{req.id}已获教务批准，该生已转入延期/二辩候选名单。",
            business_type="DEFENSE_DEFERRAL", business_id=req.id,
        )
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="ADMIN_APPROVE_DEFERRAL",
        detail=f"教务批准缓答辩申请#{req.id} (seat_postponed={seat_postponed})",
    ))
    db.commit()
    out = _deferral_dict(db, req)
    out["seat_postponed"] = seat_postponed
    return ResponseUtil.success(out, message="已批准缓答辩申请" + ("，原席位已自动标记延期并转入二辩池" if seat_postponed else ""))


@router.post("/admin/defense-deferrals/{req_id}/reject")
def admin_reject_deferral(
    req_id: int,
    body: DeferralReviewRequest,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = db.get(DefenseDeferralRequest, req_id, with_for_update=True)
    if req is None:
        raise ResourceNotFoundException("缓答辩申请不存在")
    reason = (body.comment or "").strip()
    if not reason:
        raise BusinessException("驳回缓答辩申请必须填写原因")
    sm.transition(db, sm.DEFENSE_DEFERRAL, req, "admin_reject", user, comment=reason)
    req.admin_comment = reason
    req.admin_reviewed_by = user.id
    req.admin_reviewed_at = datetime.now()
    sp = db.get(StudentProfile, req.student_id)
    if sp:
        push_notification(
            db, user_id=sp.user_id, type="REVIEW_RESULT",
            title="缓答辩申请未通过教务终审",
            content=f"您的{STAGE_CN.get(req.stage, req.stage)}缓答辩申请被教务驳回：{reason}",
            business_type="DEFENSE_DEFERRAL", business_id=req.id,
        )
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="DEFENSE", action="ADMIN_REJECT_DEFERRAL",
        detail=f"教务驳回缓答辩申请#{req.id}: {reason}",
    ))
    db.commit()
    return ResponseUtil.success(_deferral_dict(db, req), message="已驳回该缓答辩申请")
