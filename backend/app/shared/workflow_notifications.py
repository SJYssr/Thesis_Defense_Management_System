"""按当前流程的处理人发送站内通知，不让辅助通知中断业务提交。"""
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.shared.events import push_notification

logger = logging.getLogger(__name__)


def notify_workflow(db: Session, *, business_type: str, business_id: int, title: str, content: str,
                    student_id: int | None = None, teacher_id: int | None = None,
                    admins: bool = False, category: str = "SYSTEM") -> None:
    """调用方只传一种收件人。先刷入主业务，再将通知查询和写入限制在保存点内。"""
    db.flush()
    try:
        with db.begin_nested():
            recipients = select(SysUser.id).where(SysUser.deleted_at.is_(None), SysUser.status == 1)
            if admins:
                recipients = recipients.where(SysUser.role == "ADMIN")
            elif teacher_id:
                recipients = recipients.join(TeacherProfile, TeacherProfile.user_id == SysUser.id).where(
                    SysUser.role == "TEACHER", TeacherProfile.id == teacher_id)
            elif student_id:
                recipients = recipients.join(StudentProfile, StudentProfile.user_id == SysUser.id).where(
                    SysUser.role == "STUDENT", StudentProfile.id == student_id)
            else:
                return
            for uid in db.scalars(recipients):
                push_notification(db, user_id=uid, type=category, title=title[:255], content=content,
                                  business_type=business_type, business_id=business_id)
    except Exception as exc:
        logger.warning("站内通知未送达 business=%s record=%s error=%s", business_type, business_id, type(exc).__name__)
