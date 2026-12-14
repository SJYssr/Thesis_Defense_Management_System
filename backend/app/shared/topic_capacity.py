"""题目满额后统一释放其余待审申请。调用方在同一事务内先锁题目并核实已占名额。"""
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.permissions import CurrentUser
from app.models.business import GraduationTopic, TopicSelection
from app.shared import state_machine as sm
from app.shared.cycle import active_cycle_ids
from app.shared.workflow_notifications import notify_workflow

FULL_NOTE = "题目名额已满，系统已结束本次申请。请前往题目中心改选其他题目。"


def pending_for_topic():
    return (TopicSelection.status == "PENDING", TopicSelection.active_flag == 1,
            or_(TopicSelection.cycle_id.is_(None), TopicSelection.cycle_id.in_(active_cycle_ids())))


def released_by_capacity(row: TopicSelection) -> bool:
    return row.status == "CANCELLED" and row.review_comment == FULL_NOTE


def close_if_full(db: Session, topic: GraduationTopic, approved: int, actor: CurrentUser) -> int:
    """最后一个名额被占用才结束待审申请。普通下架不改变已收到的申请。"""
    if approved < topic.max_students or topic.status not in ("PUBLISHED", "CLOSED"):
        return 0
    if topic.status == "PUBLISHED":
        sm.transition(db, sm.TOPIC, topic, "close", actor)
    pending = db.scalars(select(TopicSelection).where(
        TopicSelection.topic_id == topic.id, TopicSelection.teacher_id == topic.teacher_id, *pending_for_topic(),
    ).order_by(TopicSelection.id).with_for_update().execution_options(populate_existing=True)).all()
    for row in pending:
        sm.transition(db, sm.SELECTION, row, "release_full", actor, comment=FULL_NOTE)
        notify_workflow(db, student_id=row.student_id, category="REVIEW_RESULT",
                        title="选题名额已满，请重新选择", content=f"《{topic.title}》{FULL_NOTE}",
                        business_type="TOPIC_FULL", business_id=row.id)
    return len(pending)
