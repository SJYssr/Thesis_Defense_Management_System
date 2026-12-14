"""P0.2 测试: 任务书起草/下发/撤回/学生签收、Word 导出及柔性开题门槛."""
import io
import json
import unittest

from docx import Document
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException, StageValidationException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import GraduationCycle, GraduationTopic, TaskBook, TopicSelection
from app.models.system import Notification, OperationLog, ReviewRecord, SystemConfig
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.taskbook.router import (
    TaskBookAckRequest,
    TaskBookSaveRequest,
    build_task_book_docx,
    get_teacher_task_book,
    issue_task_book,
    list_teacher_task_books,
    revise_task_book,
    save_task_book,
    student_acknowledge_task_book,
    student_get_task_book,
)
from app.shared import sysconfig
from app.shared.workflow import GraduationWorkflowService


def _body(resp) -> dict:
    return json.loads(resp.body)


class TaskBookTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [2000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (TaskBook, Notification, OperationLog, ReviewRecord)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add(College(id=1, name="信息学院", code="INF"))
        self.db.add(Major(id=1, name="计算机科学", code="CS", college_id=1))
        self.db.add_all([
            SysUser(id=1, username="t1", real_name="陈教授", password_hash="x", role="TEACHER", status=1),
            SysUser(id=2, username="t2", real_name="刘老师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="s1", real_name="周同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=1, teacher_no="T01", title="教授"),
            TeacherProfile(id=11, user_id=2, teacher_no="T02", title="讲师"),
            StudentProfile(id=20, user_id=3, student_no="2026101", college_id=1, major_id=1),
        ])
        self.db.add(GraduationTopic(
            id=30, teacher_id=10, title="智能检索毕业设计系统", description="设计并实现检索系统",
            requirements="支持混合检索与权限隔离", max_students=1, status="CLOSED",
        ))
        self.db.add(GraduationCycle(
            id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE",
        ))
        self.db.add(TopicSelection(
            id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1,
        ))
        self.db.commit()

        self.teacher = CurrentUser(id=1, username="t1", real_name="陈教授", role="TEACHER", profile_id=10)
        self.other_teacher = CurrentUser(id=2, username="t2", real_name="刘老师", role="TEACHER", profile_id=11)
        self.student = CurrentUser(id=3, username="s1", real_name="周同学", role="STUDENT", profile_id=20)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_atomic_issue_and_stale_reissue_do_not_sign_a_newer_book(self):
        from app.modules.announcement.router import my_notifications

        first = _body(get_teacher_task_book(40, self.teacher, self.db))["data"]
        body = TaskBookSaveRequest(main_tasks="按计划完成设计", basic_requirements="核对两个方向",
                                   expected_version=first["version_key"], issue_now=True)
        original = _body(save_task_book(40, body, self.teacher, self.db))["data"]
        self.assertEqual(original["status"], "ISSUED")
        with self.assertRaises(ConflictException):
            save_task_book(40, body, self.teacher, self.db)
        seen = _body(student_get_task_book(self.student, self.db))["data"]["version_key"]
        self.assertEqual(seen, original["version_key"])
        draft = _body(revise_task_book(40, self.teacher, self.db, expected_version=seen))["data"]
        waiting = _body(student_get_task_book(self.student, self.db))["data"]
        self.assertEqual(waiting["status"], "WAITING_ISSUE")
        self.assertNotIn("version_key", waiting)
        self.assertNotIn("main_tasks", waiting)
        reissued = _body(issue_task_book(40, self.teacher, self.db, expected_version=draft["version_key"]))["data"]
        self.assertNotEqual(reissued["version_key"], seen)
        with self.assertRaises(ConflictException):
            student_acknowledge_task_book(TaskBookAckRequest(expected_version=seen), self.student, self.db)
        self.assertEqual(_body(student_get_task_book(self.student, self.db))["data"]["status"], "ISSUED")
        student_acknowledge_task_book(TaskBookAckRequest(expected_version=reissued["version_key"]),
                                      self.student, self.db)
        alerts = _body(my_notifications(page=1, page_size=10, user=self.teacher, db=self.db))["data"]["items"]
        self.assertNotEqual(reissued["id"], 40)
        self.assertEqual(alerts[0]["business_id"], reissued["id"])
        self.assertEqual(alerts[0]["path"], "/teacher/task-books?review=40")

    def test_old_editor_cannot_overwrite_draft_or_changed_topic(self):
        first = _body(get_teacher_task_book(40, self.teacher, self.db))["data"]
        body = TaskBookSaveRequest(expected_version=first["version_key"], main_tasks="已校对的内容")
        changed = _body(save_task_book(40, body, self.teacher, self.db))["data"]
        with self.assertRaises(ConflictException):
            save_task_book(40, TaskBookSaveRequest(expected_version=first["version_key"], main_tasks="过期"),
                           self.teacher, self.db)
        self.db.get(GraduationTopic, 30).title = "导师修改了题目"
        self.db.commit()
        with self.assertRaises(ConflictException):
            save_task_book(40, TaskBookSaveRequest(expected_version=changed["version_key"], main_tasks="另一份"),
                           self.teacher, self.db)
        self.assertEqual(self.db.get(TaskBook, changed["id"]).main_tasks, "已校对的内容")

    def test_full_task_book_lifecycle_soft_gate_and_docx(self):
        # 1. 默认软门槛关闭：无任务书也可进入开题
        GraduationWorkflowService.require_can_submit_opening(self.db, 20)

        # 2. 开启强制签收门槛后，未签收前拦截开题
        self.db.add(SystemConfig(key="require_task_book_ack", value="true"))
        self.db.commit()
        try:
            from app.db.redis import redis_client
            redis_client.delete(sysconfig.CACHE_KEY)
        except Exception:
            pass
        with self.assertRaisesRegex(StageValidationException, "任务书签收门槛"):
            GraduationWorkflowService.require_can_submit_opening(self.db, 20)

        # 3. 导师列表可见待起草学生
        listed = _body(list_teacher_task_books(page=1, page_size=20, status="NOT_CREATED",
                                               user=self.teacher, db=self.db))
        self.assertEqual(listed["data"]["total"], 1)
        self.assertEqual(listed["data"]["items"][0]["status"], "NOT_CREATED")

        # 他人教师无权操作
        with self.assertRaises(PermissionDeniedException):
            save_task_book(40, TaskBookSaveRequest(main_tasks="x"), user=self.other_teacher, db=self.db)

        # 4. 导师起草并保存
        saved = _body(save_task_book(
            40,
            TaskBookSaveRequest(
                main_tasks="1. 完成混合检索内核；2. 完成前端工作台。",
                basic_requirements="检索延迟小于 200ms，测试覆盖率达标。",
                schedule_arrangement="第1-4周开题，第5-12周开发与评测。",
                reference_materials="《信息检索导论》",
            ),
            user=self.teacher, db=self.db,
        ))
        self.assertEqual(saved["data"]["status"], "DRAFT")

        # 草稿状态学生看不到内容
        stu_wait = _body(student_get_task_book(user=self.student, db=self.db))
        self.assertEqual(stu_wait["data"]["status"], "WAITING_ISSUE")

        # 5. 导师下发 -> 撤回修改 -> 再次下发
        issued = _body(issue_task_book(40, user=self.teacher, db=self.db))
        self.assertEqual(issued["data"]["status"], "ISSUED")
        self.assertIsNotNone(issued["data"]["issued_at"])

        revised = _body(revise_task_book(40, user=self.teacher, db=self.db))
        self.assertEqual(revised["data"]["status"], "DRAFT")
        self.assertIsNone(revised["data"]["issued_at"])

        issue_task_book(40, user=self.teacher, db=self.db)

        # 6. 学生查看并签收
        stu_view = _body(student_get_task_book(user=self.student, db=self.db))
        self.assertEqual(stu_view["data"]["status"], "ISSUED")
        acked = _body(student_acknowledge_task_book(
            TaskBookAckRequest(note="已详细阅读任务要求，按计划执行"),
            user=self.student, db=self.db,
        ))
        self.assertEqual(acked["data"]["status"], "ACKNOWLEDGED")
        self.assertIsNotNone(acked["data"]["acknowledged_at"])

        # 签收后无法再被导师撤回
        with self.assertRaises(BusinessException):
            revise_task_book(40, user=self.teacher, db=self.db)

        # 签收后开题硬门槛放行
        GraduationWorkflowService.require_can_submit_opening(self.db, 20)

        # 7. Word 导出可读性验证
        cycle = self.db.get(GraduationCycle, 40)
        tb = self.db.query(TaskBook).filter_by(cycle_id=40).one()
        raw = build_task_book_docx(self.db, cycle, tb)
        doc = Document(io.BytesIO(raw))
        full_text = "\n".join(p.text for p in doc.paragraphs)
        table_text = "\n".join(c.text for tbl in doc.tables for row in tbl.rows for c in row.cells)
        self.assertIn("毕业论文（设计）任务书", full_text)
        self.assertIn("完成混合检索内核", table_text)
        self.assertIn("周同学", table_text)
        self.assertIn("智能检索毕业设计系统", table_text)


if __name__ == "__main__":
    unittest.main()
