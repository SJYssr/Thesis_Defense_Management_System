"""任务必须能在选题前看到，时间与适用范围必须在提交端强制生效。"""
import json
import unittest
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException
from app.models.business import GraduationSchedule, OpeningReport
from app.models.defense import StageTask, StageTaskVersion
from app.models.system import ReviewRecord
from app.modules.opening.router import OPENING_CONFIG
from app.modules.stages.engine import StageEngine
from app.modules.task.router import TaskCreate, TaskPatch, close_task, create_task, my_tasks, update_task
from app.shared.lifecycle import student_workbench
from app.shared.task_policy import ensure_task_submission_open, submission_block
from tests.test_material_version import STUDENT, TEACHER, new_engine, seed


class TaskSubmissionPolicyTest(unittest.TestCase):
    def setUp(self):
        self.engine = new_engine()
        self.db = Session(self.engine)
        seed(self.db)
        self.db.add(GraduationSchedule(academic_year="2026-2027", is_active=1))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def task(self, **overrides):
        data = dict(academic_year="2026-2027", stage="OPENING", title="开题任务", status="PUBLISHED",
                    opens_at=datetime.now() - timedelta(days=2), due_at=datetime.now() + timedelta(days=2),
                    late_policy="DENY")
        data.update(overrides)
        task = StageTask(**data)
        self.db.add(task)
        self.db.commit()
        return task

    def test_student_without_cycle_sees_published_selection_task(self):
        from app.core.permissions import CurrentUser
        from app.models.user import StudentProfile, SysUser

        self.db.add(SysUser(id=3, username="new", real_name="新学生", role="STUDENT", password_hash="x"))
        self.db.add(StudentProfile(id=2, user_id=3, student_no="new", college_id=1))
        self.db.commit()
        task = self.task(stage="SELECTION", college_id=1)
        self.task(stage="SELECTION", college_id=99)
        user = CurrentUser(id=3, username="new", real_name="新学生", role="STUDENT", profile_id=2)
        data = json.loads(my_tasks(user, self.db).body)["data"]
        self.assertEqual(data["academic_year"], "2026-2027")
        self.assertEqual([t["id"] for t in data["tasks"]], [task.id])
        self.assertEqual(data["tasks"][0]["material_status"], "NOT_SELECTED")

    def test_future_task_blocks_submit_but_preserves_draft(self):
        self.task(opens_at=datetime.now() + timedelta(days=1))
        engine = StageEngine(OPENING_CONFIG)
        content = {name: "完整开题报告内容" for name in OPENING_CONFIG.required_fields}
        engine.student_save(self.db, 1, content)
        with self.assertRaises(BusinessException) as ctx:
            engine.student_submit(self.db, 1, STUDENT.id)
        self.assertEqual(ctx.exception.code, 40003)
        self.assertIn("尚未开始", ctx.exception.message)
        self.assertEqual(engine.get_report(self.db, 1).status, "DRAFT")
        self.assertEqual(self.db.query(ReviewRecord).count(), 0)

    def test_preview_uses_last_opening_time_and_still_permits_drafts(self):
        self.task(title="教师任务", opens_at=datetime.now() + timedelta(hours=2))
        self.task(title="学院任务", opens_at=datetime.now() + timedelta(hours=8))
        engine = StageEngine(OPENING_CONFIG)
        view = engine.student_save(self.db, 1, {"title": "先准备，不提交"})
        self.assertTrue(view["can_edit"])
        self.assertFalse(view["can_submit"])
        self.assertNotIn("submit", view["allowed_actions"])
        block = view["submission_block"]
        self.assertEqual(block["kind"], "NOT_OPEN")
        self.assertGreater(block["retry_after_seconds"], 7 * 3600)
        self.assertIn("学院任务", block["message"])
        with self.assertRaises(BusinessException) as err:
            engine.student_submit(self.db, 1, STUDENT.id)
        self.assertEqual(block["message"], err.exception.message)
        tasks = json.loads(my_tasks(STUDENT, self.db).body)["data"]["tasks"]
        action = student_workbench(self.db, 1)["next_action"]
        self.assertEqual(action["cta_label"], "继续准备材料")
        self.assertTrue(all(row["action"] == action for row in tasks))
        self.task(title="不允许补交", due_at=datetime.now() - timedelta(hours=1))
        self.assertEqual(submission_block(self.db, 1, "OPENING")["kind"], "LATE_DENIED")

    def test_expired_deny_blocks_and_allow_passes(self):
        task = self.task(due_at=datetime.now() - timedelta(days=1))
        with self.assertRaises(BusinessException):
            ensure_task_submission_open(self.db, 1, "OPENING")
        task.late_policy = "ALLOW"
        self.db.commit()
        ensure_task_submission_open(self.db, 1, "OPENING")

    def test_other_scope_year_stage_and_draft_do_not_block(self):
        for extra in ({"college_id": 99}, {"academic_year": "2025-2026"},
                      {"stage": "MIDTERM"}, {"status": "DRAFT"}):
            self.task(due_at=datetime.now() - timedelta(days=1), **extra)
        ensure_task_submission_open(self.db, 1, "OPENING")

    def test_other_advisor_tasks_do_not_affect_my_deadline(self):
        from app.models.user import SysUser, TeacherProfile
        self.db.add(SysUser(id=9, username="other", real_name="其他教师", role="TEACHER", password_hash="x"))
        self.db.add(TeacherProfile(id=9, user_id=9, teacher_no="T009"))
        self.db.commit()
        mine = self.task(created_by=TEACHER.id)
        self.task(created_by=9, opens_at=datetime.now() + timedelta(days=1))
        self.assertEqual([t["id"] for t in json.loads(my_tasks(STUDENT, self.db).body)["data"]["tasks"]],
                         [mine.id])
        ensure_task_submission_open(self.db, 1, "OPENING")

    def test_closed_stage_stays_closed_until_replacement_is_published(self):
        old = self.task(created_by=TEACHER.id)
        close_task(old.id, TEACHER, self.db)
        self.assertEqual(json.loads(my_tasks(STUDENT, self.db).body)["data"]["tasks"], [])
        with self.assertRaisesRegex(BusinessException, "已关闭"):
            ensure_task_submission_open(self.db, 1, "OPENING")
        self.task(created_by=TEACHER.id)
        ensure_task_submission_open(self.db, 1, "OPENING")

    def test_on_time_pending_review_is_not_overdue(self):
        deadline = datetime.now() - timedelta(days=1)
        self.task(created_by=TEACHER.id, due_at=deadline)
        self.db.add(OpeningReport(student_id=1, teacher_id=1, topic_id=1, cycle_id=1,
                                  title="开题报告", status="SUBMITTED", submitted_at=deadline - timedelta(minutes=5)))
        self.db.commit()
        row = json.loads(my_tasks(STUDENT, self.db).body)["data"]["tasks"][0]
        self.assertFalse(row["overdue"])
        self.assertFalse(row["done"])
        self.assertEqual(row["action"]["cta_label"], "查看进度")
        self.assertNotIn("/student/opening", [t["path"] for t in student_workbench(self.db, 1)["todo_items"]])

    def test_late_submission_is_waiting_for_review_not_a_student_todo(self):
        self.task(due_at=datetime.now() - timedelta(hours=1), late_policy="ALLOW")
        self.db.add(OpeningReport(student_id=1, teacher_id=1, topic_id=1, cycle_id=1, title="开题报告",
                                  status="SUBMITTED", submitted_at=datetime.now()))
        self.db.commit()
        data = json.loads(my_tasks(STUDENT, self.db).body)["data"]
        row = data["tasks"][0]
        self.assertEqual(row["work_state"], "IN_REVIEW")
        self.assertTrue(row["submitted_late"])
        self.assertFalse(row["overdue"])
        self.assertIsNone(data["refresh_after_seconds"])

    def test_task_groups_change_automatically_at_the_nearest_boundary(self):
        from unittest.mock import patch

        now = datetime.now()
        opens = now + timedelta(minutes=3)
        due = now + timedelta(minutes=5)
        self.task(opens_at=opens, due_at=due)
        self.task(stage="MIDTERM", opens_at=now - timedelta(hours=1), due_at=now + timedelta(days=1))
        for moment, expected, remaining in (
            (now, "WAITING", 181), (opens + timedelta(seconds=1), "TODO", 120),
            (due + timedelta(seconds=1), "OVERDUE", 86100),
        ):
            with patch("app.modules.task.router.now", return_value=moment):
                data = json.loads(my_tasks(STUDENT, self.db).body)["data"]
            by_stage = {t["stage"]: t for t in data["tasks"]}
            self.assertEqual(by_stage["OPENING"]["work_state"], expected)
            self.assertEqual(data["refresh_after_seconds"], remaining)
            self.assertEqual(by_stage["MIDTERM"]["work_state"], "WAITING")
            self.assertIn("开题", by_stage["MIDTERM"]["waiting_reason"])

    def test_invalid_window_rejected_without_creating_task(self):
        with self.assertRaises(BusinessException):
            create_task(TaskCreate(academic_year="2026-2027", stage="OPENING", title="错误时间",
                                  opens_at="2026-11-02T12:00:00+08:00", due_at="2026-11-01T12:00:00"),
                        TEACHER, self.db)
        self.assertEqual(self.db.query(StageTask).count(), 0)

    def test_update_persists_year_stage_and_normalizes_time(self):
        task = self.task(created_by=TEACHER.id)
        update_task(task.id, TaskPatch(academic_year="2027-2028", stage="MIDTERM", title="中期任务",
                                      opens_at="2027-01-01T12:00:00+08:00",
                                      due_at="2027-02-01T12:00:00+08:00"), TEACHER, self.db)
        self.db.expire_all()
        self.assertEqual((task.academic_year, task.stage), ("2027-2028", "MIDTERM"))
        self.assertIsNone(task.opens_at.tzinfo)
        snapshot = json.loads(self.db.query(StageTaskVersion).one().snapshot_json)
        self.assertEqual(snapshot["stage"], "OPENING")
        self.assertEqual(snapshot["academic_year"], "2026-2027")
