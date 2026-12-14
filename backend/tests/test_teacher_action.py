"""导师的审核入口与待发消息使用同一份最新进度。"""
import json
import unittest

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException
from app.models.business import TaskBook
from app.models.system import Notification, Reminder, SystemConfig
from app.modules.opening.router import OPENING_CONFIG
from app.modules.progress.router import ReminderRequest, send_reminder, student_progress_detail
from app.modules.stages.engine import StageEngine
from tests.test_material_version import STUDENT, TEACHER, new_engine, seed
from tests.test_stage_revision import INITIAL


class TeacherActionTest(unittest.TestCase):
    def setUp(self):
        self.engine = new_engine()
        self.db = Session(self.engine)
        seed(self.db)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def action(self):
        data = json.loads(student_progress_detail(1, TEACHER, self.db).body)["data"]
        return data["teacher_action"]

    def send(self, draft):
        return send_reminder(1, ReminderRequest(title="进度提醒", content=draft["reminder"],
                                                expected_context=draft["context"]), TEACHER, self.db)

    def test_task_book_recipient_changes_from_teacher_to_student(self):
        self.db.add(SystemConfig(key="require_task_book_ack", value="true"))
        self.db.commit()
        pending = self.action()
        self.assertFalse(pending["can_remind"])
        self.assertEqual(pending["route"], "/teacher/task-books?review=1")
        self.db.add(TaskBook(id=21, cycle_id=1, teacher_id=1, student_id=1, topic_id=1, status="ISSUED"))
        self.db.commit()
        issued = self.action()
        self.assertIn("签收", issued["reminder"])
        self.assertNotEqual(pending["context"], issued["context"])
        self.send(issued)
        note = self.db.scalar(select(Notification).where(Notification.type == "REMINDER"))
        self.assertEqual((note.business_type, note.business_id, note.user_id), ("TASK_BOOK", 21, STUDENT.id))

    def test_submission_invalidates_reminder_and_targets_review(self):
        draft = self.action()
        self.assertTrue(draft["can_remind"])
        stage = StageEngine(OPENING_CONFIG)
        report_id = stage.student_save(self.db, 1, INITIAL)["id"]
        stage.student_submit(self.db, 1, STUDENT.id)
        with self.assertRaises(ConflictException):
            self.send(draft)
        self.assertIsNone(self.db.scalar(select(Reminder)))
        waiting = self.action()
        self.assertEqual(waiting["reminder"], "")
        self.assertEqual(waiting["route"], f"/teacher/opening?review={report_id}")
        stage.review(self.db, report_id, TEACHER.id, TEACHER.role, teacher_profile_id=1,
                     decision="request_revision", comment="请增加对照组", expected_version=1)
        revise = self.action()
        self.assertIsNone(revise["route"])
        self.assertIn("重新提交", revise["reminder"])
        self.assertNotEqual(revise["context"], draft["context"])

    def test_second_window_must_recheck_after_send(self):
        self.db.add(Reminder(sender_id=88, receiver_id=STUDENT.id, student_id=1, title="私有提醒", content="不显示"))
        self.db.commit()
        draft = self.action()
        self.assertIsNone(draft["last_reminder"])
        self.send(draft)
        with self.assertRaises(ConflictException):
            self.send(draft)
        self.assertEqual(self.action()["last_reminder"]["content"], draft["reminder"])
        self.assertEqual(len(self.db.scalars(select(Notification)).all()), 1)
