"""Admin topic writes use real records and preserve active selections."""
import json
import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import GraduationTopic, TopicSelection
from app.models.system import OperationLog
from app.models.user import SysUser, TeacherProfile
from app.modules.topic.router import (
    AdminTopicRequest,
    admin_create_topic,
    admin_delete_topic,
    admin_list_topics,
    admin_publish_topic,
    admin_update_topic,
)

ADMIN = CurrentUser(id=99, username="admin", real_name="管理员", role="ADMIN", profile_id=None)


class AdminTopicsTest(unittest.TestCase):
    def test_create_publish_filter_and_protect_selected_topic(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            next_log_id = [100]
            @event.listens_for(db, "before_flush")
            def assign_sqlite_topic_id(session, *_):
                for item in session.new:
                    if isinstance(item, GraduationTopic) and item.id is None:
                        item.id = 1
                    if isinstance(item, OperationLog) and item.id is None:
                        item.id = next_log_id[0]
                        next_log_id[0] += 1
            db.add(SysUser(id=1, username="teacher", real_name="教师甲", password_hash="x", role="TEACHER"))
            db.add(TeacherProfile(id=1, user_id=1, teacher_no="T001"))
            db.flush()
            body = AdminTopicRequest(title="真实课题", teacher_id=1, topic_type="软件开发", max_students=2)
            admin_create_topic(body, db=db, user=ADMIN)
            topic = db.query(GraduationTopic).one()
            self.assertEqual(topic.status, "DRAFT")
            admin_publish_topic(topic.id, db=db, user=ADMIN)
            self.assertEqual(topic.status, "PUBLISHED")
            listed = admin_list_topics(page=1, page_size=10, keyword="真实", status="PUBLISHED",
                teacher_id=None, major_id=None, college_id=None, teacher_name="教师甲",
                topic_type="软件开发", published_from=None, published_to=None, db=db, _=None)
            self.assertEqual(json.loads(listed.body)["data"]["total"], 1)
            db.add(TopicSelection(id=1, student_id=1, topic_id=topic.id, teacher_id=1,
                                  status="PENDING", active_flag=1))
            db.commit()
            with self.assertRaises(BusinessException):
                admin_delete_topic(topic.id, db=db, user=ADMIN)
            self.assertIsNone(topic.deleted_at)
        engine.dispose()

    def test_pending_application_keeps_its_supervisor_until_withdrawn(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add_all([
                SysUser(id=i, username=f"teacher{i}", real_name=f"教师{i}", role="TEACHER", password_hash="x")
                for i in (1, 2)
            ])
            db.add_all([TeacherProfile(id=i, user_id=i, teacher_no=f"T{i}") for i in (1, 2)])
            db.add(GraduationTopic(id=1, title="测试题目", teacher_id=1, max_students=4, status="PUBLISHED"))
            application = TopicSelection(id=1, student_id=1, teacher_id=1, topic_id=1, status="PENDING", active_flag=1)
            db.add(application)
            db.commit()
            change = AdminTopicRequest(title="测试题目", teacher_id=2, topic_type="软件开发", max_students=4)
            with self.assertRaisesRegex(BusinessException, "待审核"):
                admin_update_topic(1, change, user=ADMIN, db=db)
            db.expire_all()
            self.assertEqual(db.get(GraduationTopic, 1).teacher_id, application.teacher_id)
            db.add(GraduationTopic(id=2, title="另一题目", teacher_id=1, max_students=4, status="PUBLISHED"))
            db.add(TopicSelection(id=2, student_id=1, teacher_id=1, topic_id=2, status="CANCELLED", active_flag=None))
            db.commit()
            admin_update_topic(2, change, user=ADMIN, db=db)
            self.assertEqual(db.get(GraduationTopic, 2).teacher_id, 2)
        engine.dispose()

    def test_invalid_teacher_rejected(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            with self.assertRaises(BusinessException):
                admin_create_topic(AdminTopicRequest(title="不存在教师", teacher_id=99), db=db, user=ADMIN)
        engine.dispose()
