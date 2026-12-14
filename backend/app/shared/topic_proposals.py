"""自拟课题待办由意向导师审批，和普通选题申请互斥。"""
from sqlalchemy import select

from app.models.business import GraduationTopic


def pending_proposals():
    return select(GraduationTopic).where(
        GraduationTopic.origin == "STUDENT", GraduationTopic.status == "PROPOSED",
        GraduationTopic.deleted_at.is_(None), GraduationTopic.proposer_student_id.is_not(None),
    )
