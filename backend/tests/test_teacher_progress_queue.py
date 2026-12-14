"""教师进度的待批阅范围、跨页计数和轻量名单。"""
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy.orm import Session

from app.models.business import (
    GraduationCycle,
    GraduationProcess,
    GraduationSchedule,
    GuidanceRecord,
    OpeningReport,
    TopicSelection,
)
from app.models.user import StudentProfile, SysUser
from app.modules.progress.router import teacher_students_progress
from tests.test_dashboard_consistency import TEACHER, _engine


class TeacherProgressQueueTest(unittest.TestCase):
    def setUp(self):
        self.engine = _engine()
        self.db = Session(self.engine)
        self.db.add(GraduationSchedule(id=1, academic_year="2025-2026", is_active=1))
        for i in range(1, 104):
            teacher_id = 8 if i == 102 else TEACHER.profile_id
            year = "2024-2025" if i == 103 else "2025-2026"
            self.db.add_all([
                SysUser(id=200 + i, username=f"stu{i}", password_hash="x", real_name=f"学生{i}", role="STUDENT"),
                StudentProfile(id=i, user_id=200 + i, student_no=f"S{i:03d}"),
                GraduationCycle(id=i, student_id=i, academic_year=year, teacher_id=teacher_id, status="ACTIVE"),
                TopicSelection(id=i, cycle_id=i, student_id=i, topic_id=1, teacher_id=teacher_id,
                               status="APPROVED", active_flag=1),
                GraduationProcess(id=i, student_id=i, teacher_id=teacher_id, cycle_id=i, current_stage="OPENING",
                                  progress_percent=10, risk_level="HIGH" if i == 1 else "NORMAL"),
            ])
        base = datetime(2025, 10, 20)
        for i in (50, 101, 102, 103):
            self.db.add(OpeningReport(id=1000 + i, student_id=i, cycle_id=i, topic_id=1,
                                      teacher_id=8 if i == 102 else TEACHER.profile_id,
                                      title="开题报告", status="SUBMITTED", submitted_at=base + timedelta(days=i)))
        for i, student_id, teacher_id in ((21, 101, 9), (22, 101, 9), (23, 1, 8)):
            self.db.add(GuidanceRecord(id=i, student_id=student_id, cycle_id=student_id, teacher_id=teacher_id,
                                       guidance_date=base.date(), week_no=i, status="PENDING_FEEDBACK",
                                       created_at=base + timedelta(days=i)))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def page(self, page=1, size=1, **kwargs):
        return json.loads(teacher_students_progress(user=TEACHER, db=self.db, page=page, page_size=size,
                                                    include_summary=True, **kwargs).body)["data"]

    def test_one_row_per_student_and_oldest_task_first(self):
        first = self.page(awaiting_feedback=True)
        self.assertEqual(first["summary"], {"all": 101, "normal": 100, "warning": 0, "high": 1, "awaiting": 2})
        self.assertEqual(first["total"], 2)
        row = first["items"][0]
        self.assertEqual(row["student_no"], "S101")
        self.assertEqual(row["review_target"]["count"], 3)
        self.assertEqual(row["review_target"]["route"], "/teacher/guidance?review=21")
        second = self.page(page=2, awaiting_feedback=True)["items"][0]
        self.assertEqual(second["student_no"], "S050")
        self.assertEqual(second["review_target"]["route"], "/teacher/opening?review=1050")

    def test_filters_apply_before_pagination_and_do_not_change_summary(self):
        only = self.page(keyword="S050", awaiting_feedback=True)
        self.assertEqual(only["total"], 1)
        self.assertEqual(only["items"][0]["student_no"], "S050")
        self.assertEqual(only["summary"]["awaiting"], 2)
        self.assertEqual(self.page(risk_level="HIGH", awaiting_feedback=True)["total"], 0)
        self.assertIsNone(self.page(risk_level="HIGH")["items"][0]["review_target"])

    def test_roster_skips_per_student_detail_including_beyond_first_hundred(self):
        with patch("app.modules.progress.router.compact_lifecycle_steps", side_effect=AssertionError()), \
                patch("app.modules.progress.router._progress_item", side_effect=AssertionError()):
            first = self.page(size=100, compact=True)
            last = self.page(page=2, size=100, compact=True)
        self.assertEqual(len(first["items"]), 100)
        self.assertEqual(len(last["items"]), 1)
        self.assertEqual(last["items"][0]["student_no"], "S101")
        self.assertNotIn("lifecycle_steps", last["items"][0])
