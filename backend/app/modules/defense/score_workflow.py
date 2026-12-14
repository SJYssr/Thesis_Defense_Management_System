"""答辩评分交接。只读预览与写入前复查使用同一次服务端计分口径。"""
import hashlib
import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, ResourceNotFoundException
from app.models.business import GraduationCycle
from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseResult, DefenseSession, ExaminerScore
from app.models.enums import ResultStatus, ScoreStatus, SeatStatus
from app.models.user import SysUser, TeacherProfile
from app.modules.defense.service import (
    SCORING_SESSION_STATES,
    STAGE_CN,
    assignment_rubric,
    compute_result,
    load_session,
    pending_rechecks,
)
from app.shared.workflow_notifications import notify_workflow

logger = logging.getLogger(__name__)


def _digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def draft_key(assignment_id: int, examiner_id: int | None, score: ExaminerScore | None, rubric) -> str:
    """评委打开表单时看到的内容。状态切换、暂存覆盖和复核换版都会使旧表单过期。"""
    return _digest([assignment_id, examiner_id,
                    [score.id, score.status, score.version, score.scores_json, score.comment] if score else None,
                    [rubric.id, rubric.version, rubric.weights_json] if rubric else None])


def verify_score(db: Session, assignment: DefenseAssignment, examiner_id: int, score, rubric,
                 expected_draft: str | None) -> None:
    if expected_draft is not None and expected_draft != draft_key(assignment.id, examiner_id, score, rubric):
        raise ConflictException("评分记录或评分表已更新，请保留填写内容，重新打开后核对")
    if db.scalar(select(DefenseResult.id).where(DefenseResult.assignment_id == assignment.id,
                                               DefenseResult.status == ResultStatus.PUBLISHED.value)):
        raise BusinessException("结论已正式发布，如需修改请联系管理员复核")


def load_seat(db: Session, assignment_id: int, *, lock: bool = False):
    """场次 → 席位 → 结论的顺序与发布一致。即使尚无结论行，也串行化生成、评分和重开。"""
    session_id = db.scalar(select(DefenseAssignment.session_id).where(DefenseAssignment.id == assignment_id))
    if session_id is None:
        raise ResourceNotFoundException("答辩席位不存在")
    session = load_session(db, session_id, for_update=lock)
    seat = db.get(DefenseAssignment, assignment_id, with_for_update=lock, populate_existing=lock)
    if seat is None or seat.session_id != session.id:
        raise ConflictException("席位安排已更新，请重新打开")
    query = select(DefenseResult).where(DefenseResult.assignment_id == seat.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return seat, session, db.scalar(query)


def build_preview(db: Session, seat: DefenseAssignment, session: DefenseSession, result: DefenseResult | None):
    rubric = assignment_rubric(db, seat, session, result)
    if rubric is None:
        raise BusinessException("未配置启用的评分表，请先配置该学年和阶段的评分表")
    computed = compute_result(db, seat, rubric)
    pending = pending_rechecks(db, seat.id)
    examiners = dict(db.execute(
        select(TeacherProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .join(DefenseExaminer, DefenseExaminer.teacher_id == TeacherProfile.id)
        .where(DefenseExaminer.session_id == session.id).order_by(TeacherProfile.id)
    ).all())
    key = _digest([
        seat.id, seat.cycle_id, seat.seat_status, session.id, session.status, session.stage, list(examiners),
        [result.id, result.status, result.published_at, result.withdraw_reason] if result else None,
        computed, pending,
    ])
    submitted = {item["examiner_id"] for item in computed["detail"] + computed["excluded"]}
    blockers = list(computed["blockers"])
    if pending:
        blockers.append("RECHECK_PENDING")
    if session.status not in SCORING_SESSION_STATES:
        blockers.append("SESSION_NOT_READY")
    status = result.status if result else None
    can_publish = (
        not pending and session.status in SCORING_SESSION_STATES and computed["seat_attended"]
        and computed["valid_count"] >= rubric.min_examiners and computed["score"] is not None
        and status in (None, ResultStatus.PENDING.value, ResultStatus.READY.value, ResultStatus.UNDER_REVIEW.value,
                       ResultStatus.WITHDRAWN.value)
    )
    snapshot = {
        **computed, "blockers": blockers, "context_key": key, "assignment_id": seat.id,
        "academic_year": session.academic_year, "session_id": session.id, "session_title": session.title,
        "exists": result is not None, "result_id": result.id if result else None, "status": status,
        "published_score": result.score if result and status == ResultStatus.PUBLISHED.value else None,
        "publishable": can_publish, "examiner_count": len(examiners),
        "waiting": [name for tid, name in examiners.items() if tid not in submitted and tid not in pending],
        "rechecking": [examiners.get(tid, f"评委#{tid}") for tid in pending],
    }
    for group in ("detail", "excluded"):
        snapshot[group] = [{**item, "examiner_name": examiners.get(item["examiner_id"]),
                            "can_reopen": item["examiner_id"] in examiners and session.status in SCORING_SESSION_STATES}
                           for item in computed[group]]
    if result and result.score is not None:
        snapshot["recompute_match"] = result.score == computed["score"]
    return snapshot, computed


def check_preview(db: Session, seat, session, result, expected_context: str):
    preview, computed = build_preview(db, seat, session, result)
    if preview["context_key"] != expected_context:
        raise ConflictException("评分或结论已更新，请复查最新预览后再操作")
    return preview, computed


def notify_score_progress(db: Session, seat: DefenseAssignment, session: DefenseSession, *, attendance=False) -> None:
    """只在评委全部提交或到场信息后补时交接，不在预览和刷新时发送。"""
    db.flush()
    try:
        with db.begin_nested():
            assigned = set(db.scalars(select(DefenseExaminer.teacher_id).where(
                DefenseExaminer.session_id == session.id)))
            submitted = set(db.scalars(select(ExaminerScore.examiner_id).where(
                ExaminerScore.assignment_id == seat.id, ExaminerScore.status == ScoreStatus.SUBMITTED.value)))
            if not assigned or not assigned.issubset(submitted):
                return
            which = STAGE_CN.get(session.stage, session.stage)
            if not attendance:
                student = db.scalar(select(GraduationCycle.student_id).where(GraduationCycle.id == seat.cycle_id))
                notify_workflow(db, student_id=student, category="REVIEW_RESULT", title="评委评分已齐备",
                                content=f"您的{which}评分已全部提交，请等待学院核对和发布。",
                                business_type="DEFENSE_ASSIGNMENT", business_id=seat.id)
            attended = seat.seat_status == SeatStatus.ATTENDED.value
            if attendance and not attended:
                return
            notify_workflow(db, admins=True, title="答辩评分待核对" if attended else "答辩评分已齐，请核对到场记录",
                            content=f"{session.academic_year} 学年{which}已有 {len(assigned)} 位评委提交，请核对发布条件。",
                            business_type="DEFENSE_ASSIGNMENT", business_id=seat.id)
    except Exception as exc:
        logger.warning("评分交接通知失败 seat=%s error=%s", seat.id, type(exc).__name__)
