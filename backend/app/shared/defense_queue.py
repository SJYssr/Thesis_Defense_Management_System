"""正式答辩待办。只投影席位和交接时间，不读取分数、评语或论文内容。"""
from sqlalchemy import and_, case, func, select

from app.models.business import GraduationCycle, GraduationMaterial
from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseResult, DefenseSession, ExaminerScore
from app.models.enums import ResultStatus, ScoreStatus, SeatStatus, SessionStatus
from app.shared.cycle import active_cycle_ids

SCORING_SESSION_STATES = (SessionStatus.IN_PROGRESS.value, SessionStatus.FINISHED.value)


def pending_recheck():
    return ((ExaminerScore.status == ScoreStatus.REOPENED.value) |
            ((ExaminerScore.version > 1) & (ExaminerScore.status == ScoreStatus.DRAFT.value)))


def score_queue(*, examiner_id: int | None = None):
    """仅处理已到场且未发布的席位。评委看本人待交，教务看全员交齐，发布条件仍由服务端计分判断。"""
    seat, session, examiner, score = DefenseAssignment, DefenseSession, DefenseExaminer, ExaminerScore
    submitted = score.status == ScoreStatus.SUBMITTED.value
    stmt = (select(seat.id.label("record_id"), seat.cycle_id, session.stage,
                   func.coalesce(func.max(score.updated_at), seat.updated_at, session.starts_at).label("since"))
            .select_from(seat)
            .join(session, session.id == seat.session_id)
            .join(examiner, examiner.session_id == session.id)
            .outerjoin(score, and_(score.assignment_id == seat.id, score.examiner_id == examiner.teacher_id,
                                   score.status != ScoreStatus.SUPERSEDED.value))
            .where(seat.seat_status == SeatStatus.ATTENDED.value, session.status.in_(SCORING_SESSION_STATES),
                   seat.cycle_id.in_(active_cycle_ids()),
                   ~select(DefenseResult.id).where(DefenseResult.assignment_id == seat.id,
                                                   DefenseResult.status == ResultStatus.PUBLISHED.value).exists())
            .group_by(seat.id, seat.cycle_id, seat.updated_at, session.stage, session.starts_at))
    if examiner_id is not None:
        return (stmt.where(examiner.teacher_id == examiner_id)
                .having(func.sum(case((submitted, 1), else_=0)) == 0))
    # 外连接也保留未交卷评委，历史版本及场次外人员不计入有效份数。
    return (stmt.having(func.sum(case((submitted, 0), else_=1)) == 0)
            .where(~select(score.id).where(score.assignment_id == seat.id, pending_recheck())
                   .correlate(seat).exists()))


def scheduling_queue():
    """材料已审核且尚无终期席位时移交教务核验。已有场次的缺席、延期和重答辩走二辩名单。"""
    material, cycle = GraduationMaterial, GraduationCycle
    scheduled = (select(DefenseAssignment.id)
                 .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
                 .where(DefenseAssignment.cycle_id == cycle.id, DefenseSession.stage == "FINAL",
                        DefenseSession.status != SessionStatus.CANCELLED.value).exists())
    return (select(cycle.id.label("record_id"), cycle.student_id, cycle.academic_year,
                   func.coalesce(material.reviewed_at, material.updated_at, material.created_at).label("since"))
            .join(material, material.cycle_id == cycle.id)
            .where(cycle.id.in_(active_cycle_ids()), cycle.topic_id.is_not(None), ~scheduled,
                   material.student_id == cycle.student_id, material.topic_id == cycle.topic_id,
                   material.status == "APPROVED"))
