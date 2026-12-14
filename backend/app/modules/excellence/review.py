"""推优入口、审核、自动提醒和 AI 辅写读取相同的候选状态。"""
import hashlib
import json
import logging

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Bundle, Session, aliased

from app.core.exceptions import ConflictException
from app.models.business import GraduationCycle, GraduationMaterial, GraduationTopic
from app.models.defense import DefenseResult, ExcellenceNomination
from app.models.enums import ResultStatus
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.excellence.showcase import AWARD_LEVEL_CN, verified_awards
from app.shared import sysconfig
from app.shared.cycle import latest_final_result, latest_final_result_ids
from app.shared.workflow_notifications import notify_workflow

logger = logging.getLogger(__name__)
NOM_STATUS_CN = {"NOMINATED": "待教务终审", "APPROVED": "已评为优秀", "REJECTED": "已退回"}


def thresholds(db: Session) -> dict:
    cfg = sysconfig.get_all(db, use_cache=False)
    return {"min_score": int(cfg.get("excellence_min_score") or 90),
            "max_plagiarism": float(cfg.get("excellence_max_plagiarism") or 15),
            "require_plagiarism": cfg.get("enforce_plagiarism_gate") == "true"}


def pending_review():
    """待终审，或已获奖但最新正式结果不再匹配，需要教务核对。"""
    award = ExcellenceNomination
    verified = verified_awards().with_only_columns(award.id).correlate(None)
    return or_(award.status == "NOMINATED", and_(award.status == "APPROVED", ~award.id.in_(verified)))


def review_rows():
    c, m, n, result = GraduationCycle, GraduationMaterial, ExcellenceNomination, DefenseResult
    student, teacher = aliased(SysUser), aliased(SysUser)
    row = Bundle("record", c.id.label("cycle_id"), c.student_id, c.teacher_id, c.academic_year, c.topic_id,
                 student.real_name.label("student_name"), StudentProfile.student_no,
                 teacher.real_name.label("teacher_name"), College.name.label("college_name"),
                 Major.name.label("major_name"), GraduationTopic.title.label("topic_title"),
                 result.id.label("result_id"), result.status.label("result_status"), result.decision,
                 result.published_at, result.score, m.plagiarism_rate, n.id.label("id"), n.status, n.award_level,
                 n.final_score.label("nominated_score"), n.plagiarism_rate.label("nominated_rate"),
                 n.student_id.label("nominated_student"), n.teacher_id.label("nominated_teacher"),
                 n.nomination_reason, n.review_comment, n.reviewed_at, n.created_at, n.updated_at)
    return (select(row).select_from(c)
            .join(StudentProfile, StudentProfile.id == c.student_id)
            .join(student, student.id == StudentProfile.user_id)
            .outerjoin(TeacherProfile, TeacherProfile.id == c.teacher_id)
            .outerjoin(teacher, teacher.id == TeacherProfile.user_id)
            .outerjoin(College, College.id == StudentProfile.college_id)
            .outerjoin(Major, Major.id == StudentProfile.major_id)
            .outerjoin(GraduationTopic, GraduationTopic.id == c.topic_id)
            .outerjoin(n, n.cycle_id == c.id)
            .outerjoin(result, and_(result.cycle_id == c.id, result.id.in_(latest_final_result_ids())))
            .outerjoin(m, and_(m.cycle_id == c.id, m.student_id == c.student_id, m.topic_id == c.topic_id)))


def record_for(db: Session, cycle_id: int, *, lock: bool = False):
    if lock:
        # 申请、退回、重报和终审采用相同顺序，首次提名时也锁住流程实例。
        if not db.get(GraduationCycle, cycle_id, with_for_update=True, populate_existing=True):
            return None
        latest_final_result(db, cycle_id, lock=True)
        for model in (GraduationMaterial, ExcellenceNomination):
            db.scalar(select(model.id).where(model.cycle_id == cycle_id).with_for_update())
    return db.scalar(review_rows().where(GraduationCycle.id == cycle_id))


def candidate_rows(year: str, limits: dict):
    return review_rows().where(
        GraduationCycle.academic_year == year, GraduationCycle.topic_id.is_not(None), GraduationCycle.teacher_id.is_not(None),
        DefenseResult.status == ResultStatus.PUBLISHED.value, DefenseResult.decision == "PASS",
        DefenseResult.score >= limits["min_score"],
    ).order_by(DefenseResult.score.desc(), GraduationCycle.id)


def version(row, limits):
    # 旧页面不能直接评定重报的推荐理由，也不能在新一次评分、改阈值后沿用上次确认。
    fields = [row.cycle_id, row.topic_id, row.teacher_id, row.student_id, row.topic_title, row.result_id, row.published_at,
              row.result_status, row.decision, row.score, row.plagiarism_rate, row.id, row.updated_at, row.reviewed_at,
              row.status, row.award_level, row.nomination_reason, row.review_comment, limits]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()


def verify_version(row, limits, expected: str | None):
    if expected is not None and expected != version(row, limits):
        raise ConflictException("推优资格或提名版本已变化，请重新核对后操作")


def blocker(row, limits: dict, *, review: bool = False) -> str:
    if not row.topic_id or not row.teacher_id:
        return "课题或导师信息不完整"
    if row.result_status != ResultStatus.PUBLISHED.value or row.decision != "PASS" or row.score is None:
        return "该生终期答辩正式成绩尚未发布通过"
    if row.score < limits["min_score"]:
        return f"成绩低于推优门槛（{limits['min_score']} 分）"
    rate = row.plagiarism_rate
    if rate is None and limits["require_plagiarism"]:
        return "需先登记查重率"
    if rate is not None and rate > limits["max_plagiarism"]:
        return f"查重率超过推优上限（{limits['max_plagiarism']:g}%）"
    if review and (row.score != row.nominated_score or rate != row.nominated_rate
                   or row.nominated_student != row.student_id or row.nominated_teacher != row.teacher_id):
        return "成绩、查重率或指导关系已变化，请退回后重新提名"
    return ""


def describe(row, limits: dict, *, candidate: bool = False) -> dict:
    visible_score = row.score if row.result_status == ResultStatus.PUBLISHED.value else None
    item = {
        "cycle_id": row.cycle_id, "academic_year": row.academic_year, "student_id": row.student_id,
        "student_name": row.student_name, "student_no": row.student_no, "teacher_name": row.teacher_name,
        "topic_title": row.topic_title or "—", "final_score": visible_score, "plagiarism_rate": row.plagiarism_rate,
        "award_level": row.award_level, "award_level_cn": AWARD_LEVEL_CN.get(row.award_level),
        "version_key": version(row, limits),
    }
    if candidate:
        why = blocker(row, limits)
        can_reuse = row.status == "REJECTED" and row.nominated_teacher == row.teacher_id and row.nominated_student == row.student_id
        return {**item, "plagiarism_ok": not why, "blocker": why,
                "nomination_id": row.id, "nomination_status": row.status,
                "nomination_status_cn": NOM_STATUS_CN.get(row.status, "未提名"),
                "previous_reason": row.nomination_reason if can_reuse else None,
                "review_comment": row.review_comment if can_reuse else None}
    return {**item, "id": row.id, "teacher_id": row.teacher_id, "college_name": row.college_name,
            "major_name": row.major_name, "status": row.status, "status_cn": NOM_STATUS_CN.get(row.status, row.status),
            "nomination_reason": row.nomination_reason, "review_comment": row.review_comment,
            "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "blocker": blocker(row, limits, review=True)}


def notify_candidate(db: Session, result: DefenseResult):
    if result.stage != "FINAL" or result.decision != "PASS":
        return
    db.flush()
    try:
        with db.begin_nested():
            row = record_for(db, result.cycle_id)
            if not row or row.result_id != result.id or row.status in ("NOMINATED", "APPROVED") or blocker(row, thresholds(db)):
                return
            notify_workflow(db, teacher_id=row.teacher_id, title="有学生符合优秀论文推优条件",
                            content="终期成绩已发布，可核对推荐依据并填写提名。", business_type="EXCELLENCE_CANDIDATE",
                            business_id=row.cycle_id)
    except Exception as exc:
        logger.warning("推优提示未发送 result=%s error=%s", result.id, type(exc).__name__)
