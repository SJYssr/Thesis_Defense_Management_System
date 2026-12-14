"""R1.1 测试: 三端首页工作台同步自拟题目、任务书、过程指导周报、查重与待审归档待办."""
import json
import unittest
from datetime import date, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationSchedule,
    GraduationTopic,
    GuidanceRecord,
    TaskBook,
    TopicSelection,
)
from app.models.defense import ArchivePackage
from app.models.system import ReviewRecord, SystemConfig
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.dashboard.router import admin_activity, admin_analytics, home, teacher_activity


def _body(resp) -> dict:
    return json.loads(resp.body)


class DashboardSyncTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.db.add(GraduationSchedule(id=1, academic_year="2026", is_active=1))
        self.db.add_all([
            SystemConfig(key="min_guidance_records", value="2"),
            SystemConfig(key="max_plagiarism_rate", value="25"),
        ])
        self.db.add_all([
            SysUser(id=1, username="admin", real_name="管理员", password_hash="x", role="ADMIN", status=1),
            SysUser(id=2, username="tea1", real_name="李导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="stu1", real_name="王同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add(TeacherProfile(id=10, user_id=2, teacher_no="T10"))
        self.db.add(StudentProfile(id=20, user_id=3, student_no="2026001"))
        self.db.add_all([
            GraduationTopic(id=29, teacher_id=10, title="待发布草稿", max_students=1, status="DRAFT", origin="TEACHER"),
            GraduationTopic(id=30, teacher_id=10, title="已定课题A", max_students=1, status="CLOSED", origin="TEACHER"),
            GraduationTopic(
                id=31, teacher_id=10, title="学生自拟课题B", max_students=1,
                status="PROPOSED", origin="STUDENT", proposer_student_id=20,
                created_at=datetime.now(),
            ),
        ])
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1))
        self.db.add(GraduationProcess(id=60, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, current_stage="MATERIAL", progress_percent=70, risk_level="NORMAL"))
        self.db.add(TaskBook(id=70, cycle_id=40, student_id=20, teacher_id=10, topic_id=30, status="ISSUED"))
        self.db.add(GuidanceRecord(
            id=80, cycle_id=40, student_id=20, teacher_id=10,
            week_no=1, guidance_date=date.today(), mode="WRITTEN",
            student_summary="完成系统架构搭建", status="PENDING_FEEDBACK", created_at=datetime.now(),
        ))
        self.db.add(GraduationMaterial(
            id=90, cycle_id=40, student_id=20, topic_id=30, teacher_id=10,
            status="DRAFT", plagiarism_rate=32.5, plagiarism_source="知网",
        ))
        self.db.add(ArchivePackage(
            id=100, cycle_id=40, student_id=20, teacher_id=10, title="成果包",
            status="PENDING", created_at=datetime.now(),
        ))
        self.db.commit()

        self.admin = CurrentUser(id=1, username="admin", real_name="管理员", role="ADMIN", profile_id=None)
        self.teacher = CurrentUser(id=2, username="tea1", real_name="李导师", role="TEACHER", profile_id=10)
        self.student = CurrentUser(id=3, username="stu1", real_name="王同学", role="STUDENT", profile_id=20)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_admin_counts_follow_database_filter_before_paging_and_recent_decision(self):
        self.db.add_all(GraduationTopic(id=200 + n, teacher_id=10, title=f"待发布 {n}", status="DRAFT")
                        for n in range(16))
        self.db.add_all([
            ReviewRecord(id=1, business_type="TOPIC_SELECTION", business_id=50, student_id=20,
                         action="SUBMIT", after_status="PENDING"),
            ReviewRecord(id=2, business_type="TOPIC_SELECTION", business_id=50, student_id=20,
                         action="APPROVE", after_status="APPROVED"),
        ])
        self.db.commit()
        first = _body(admin_activity(self.admin, self.db))["data"]
        self.assertEqual(first["total"], 18)
        self.assertEqual(len(first["todos"]), 10)
        self.assertEqual(first["submissions"][0]["status"], "已通过")
        stats = _body(admin_analytics(self.admin, self.db))["data"]
        self.assertEqual(stats["cards"]["pending_count"], sum(c["count"] for c in first["counts"]))
        page = _body(admin_activity(self.admin, self.db, kind="topic", page=2, page_size=10))["data"]
        self.assertEqual((page["total"], len(page["todos"])), (17, 7))
        archives = _body(admin_activity(self.admin, self.db, kind="archive", page_size=1))["data"]
        self.assertEqual(archives["total"], 1)
        self.assertEqual(archives["todos"][0]["path"], "/admin/archive?review=100")

    def test_teacher_student_admin_dashboards_include_new_workflow_items(self):
        # 1. 教师工作台含自拟题目、指导周报、待签收任务书
        t_act = _body(teacher_activity(user=self.teacher, db=self.db))["data"]
        self.assertEqual(t_act["pending_breakdown"]["proposals"], 1)
        self.assertEqual(t_act["pending_breakdown"]["guidance"], 1)
        self.assertEqual(t_act["pending_breakdown"]["task_books"], 1)
        self.assertGreaterEqual(t_act["task_counts"]["pending"], 2)
        pending_types = {row["type"] for row in t_act["tasks"]["pending"]}
        self.assertIn("自拟题目审批", pending_types)
        self.assertIn("/teacher/topics?review=31", [item["path"] for item in t_act["tasks"]["pending"]])
        self.assertIn("第1周指导周报", pending_types)

        t_home = _body(home(user=self.teacher, db=self.db))["data"]
        self.assertEqual(t_home["cards"]["pending_proposals"], 1)
        self.assertEqual(t_home["cards"]["pending_guidance"], 1)
        self.assertEqual(t_home["cards"]["pending_task_books"], 1)

        # 2. 学生工作台含任务书待签收、周报提醒、查重超标提示
        s_home = _body(home(user=self.student, db=self.db))["data"]
        self.assertEqual(s_home["cards"]["task_book_status"], "ISSUED")
        self.assertEqual(s_home["cards"]["guidance_confirmed"], 0)
        self.assertEqual(s_home["cards"]["plagiarism_rate"], 32.5)
        self.assertFalse(s_home["cards"]["plagiarism_passed"])
        todo_paths = {item["path"] for item in s_home["todo_items"]}
        self.assertIn("/student/task-book", todo_paths)
        self.assertIn("/student/guidance", todo_paths)
        self.assertIn("/student/material", todo_paths)

        # 3. 管理员工作台含题目审核与归档审核待办及跳转路径
        a_act = _body(admin_activity(user=self.admin, db=self.db))["data"]
        count_map = {c["label"]: c["count"] for c in a_act["counts"]}
        self.assertEqual(count_map["题目审核"], 1)
        self.assertEqual(count_map["归档审核"], 1)
        a_paths = {t["path"] for t in a_act["todos"]}
        self.assertIn("/admin/topics?review=29", a_paths)
        self.assertNotIn("/admin/topics?review=31", a_paths)
        self.assertIn("/admin/archive?review=100", a_paths)

        a_home = _body(home(user=self.admin, db=self.db))["data"]
        self.assertEqual(a_home["cards"]["pending_topics"], 1)
        self.assertEqual(a_home["cards"]["pending_archives"], 1)


if __name__ == "__main__":
    unittest.main()
