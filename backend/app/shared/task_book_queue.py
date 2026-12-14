"""必签任务书的交接范围。等待学生签收、开题已提交或已通过的记录不再催导师起草。"""
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.business import GraduationCycle, OpeningReport, TaskBook, TopicSelection
from app.shared import sysconfig
from app.shared.cycle import active_cycle_ids


def task_book_queue(teacher_id: int):
    state = or_(TaskBook.id.is_(None), TaskBook.status == "DRAFT")
    return (select(GraduationCycle.id.label("cycle_id"), GraduationCycle.student_id, GraduationCycle.topic_id,
                   TopicSelection.review_time.label("since"))
            .join(TopicSelection, TopicSelection.cycle_id == GraduationCycle.id)
            .outerjoin(TaskBook, TaskBook.cycle_id == GraduationCycle.id)
            .where(GraduationCycle.id.in_(active_cycle_ids()), GraduationCycle.teacher_id == teacher_id,
                   TopicSelection.teacher_id == teacher_id, GraduationCycle.topic_id == TopicSelection.topic_id,
                   TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1, state,
                   ~select(OpeningReport.id).where(OpeningReport.cycle_id == GraduationCycle.id,
                                                   OpeningReport.status.in_(["SUBMITTED", "APPROVED"])).exists()))


def needs_task_book(db: Session, selection: TopicSelection) -> bool:
    if not sysconfig.get_bool(db, "require_task_book_ack", False):
        return False
    return db.execute(task_book_queue(selection.teacher_id).where(
        GraduationCycle.id == selection.cycle_id)).first() is not None
