"""R1.2 测试: Super-Agent 新增任务书、查重率、自拟题目与盲审只读工具及三角色隔离."""
import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai.agent.localization import sanitize_answer_text, tool_label_cn
from app.ai.agent.super_agent import route_query
from app.ai.agent.tools import AgentContext, toolbox_for_role
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationSchedule,
    GraduationTopic,
    TaskBook,
    TopicChangeRequest,
    TopicSelection,
)
from app.models.defense import (
    DefenseAssignment,
    DefenseDeferralRequest,
    DefenseExaminer,
    DefenseResult,
    DefenseSession,
    ExcellenceNomination,
)
from app.models.system import SystemConfig
from app.models.user import StudentProfile, SysUser, TeacherProfile


class SuperAgentNewToolsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.db.add(GraduationSchedule(id=1, academic_year="2026", is_active=1))
        self.db.add_all([
            SystemConfig(key="require_task_book_ack", value="true"),
            SystemConfig(key="max_plagiarism_rate", value="20"),
            SystemConfig(key="enforce_plagiarism_gate", value="false"),
        ])
        self.db.add_all([
            SysUser(id=1, username="admin", real_name="教务员", password_hash="x", role="ADMIN", status=1),
            SysUser(id=2, username="t1", real_name="张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="t2", real_name="刘导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=4, username="s1", real_name="甲同学", password_hash="x", role="STUDENT", status=1),
            SysUser(id=5, username="s2", real_name="乙同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=2, teacher_no="T01"),
            TeacherProfile(id=11, user_id=3, teacher_no="T02"),
        ])
        self.db.add_all([
            StudentProfile(id=20, user_id=4, student_no="2026001"),
            StudentProfile(id=21, user_id=5, student_no="2026002"),
        ])
        self.db.add_all([
            GraduationTopic(id=30, teacher_id=10, title="张导师题目", max_students=1, status="CLOSED", origin="TEACHER"),
            GraduationTopic(
                id=31, teacher_id=10, title="甲自拟题目", max_students=1,
                status="PROPOSED", origin="STUDENT", proposer_student_id=20,
                created_at=datetime.now(),
            ),
            GraduationTopic(
                id=32, teacher_id=11, title="乙自拟题目", max_students=1,
                status="PROPOSED", origin="STUDENT", proposer_student_id=21,
                created_at=datetime.now(),
            ),
        ])
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1))
        self.db.add(TaskBook(id=60, cycle_id=40, student_id=20, teacher_id=10, topic_id=30, status="ISSUED", issued_at=datetime.now()))
        self.db.add(GraduationMaterial(
            id=70, cycle_id=40, student_id=20, topic_id=30, teacher_id=10,
            status="DRAFT", plagiarism_rate=28.5, plagiarism_source="维普",
        ))
        now = datetime.now()
        self.db.add(DefenseSession(
            id=80, academic_year="2026", stage="FINAL", title="终期盲审一组",
            starts_at=now + timedelta(days=1), ends_at=now + timedelta(days=1, hours=2),
            status="PUBLISHED", is_blind=True,
        ))
        self.db.add(DefenseExaminer(id=81, session_id=80, teacher_id=11, examiner_role="EXAMINER"))
        self.db.add(DefenseAssignment(id=82, session_id=80, cycle_id=40, seat_status="SCHEDULED", anonymous_code="B2026-S80-001"))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_changes_overview_uses_current_year_owner_and_published_result(self):
        self.db.add_all([
            GraduationCycle(id=41, student_id=21, academic_year="2026", teacher_id=11, status="ACTIVE"),
            GraduationCycle(id=42, student_id=20, academic_year="2025", teacher_id=10, status="COMPLETED"),
            DefenseResult(id=90, cycle_id=40, assignment_id=82, stage="FINAL", score=93, status="PUBLISHED", decision="PASS"),
            ExcellenceNomination(
                id=91, cycle_id=40, student_id=20, teacher_id=10, academic_year="2026",
                final_score=98, nomination_reason="申请详情", nominated_by=2, award_level="COLLEGE", status="APPROVED",
            ),
            TopicChangeRequest(
                id=92, cycle_id=41, student_id=21, teacher_id=11, change_type="TITLE_ADJUST",
                old_topic_id=32, reason="保密申请", status="PENDING_ADMIN",
            ),
            DefenseDeferralRequest(
                id=93, cycle_id=40, student_id=20, teacher_id=10, stage="FINAL", reason="保密申请", status="PENDING_TEACHER",
            ),
            DefenseDeferralRequest(
                id=94, cycle_id=42, student_id=20, teacher_id=10, stage="FINAL", reason="历史申请", status="APPROVED",
            ),
        ])
        self.db.commit()
        name = "get_excellence_and_changes_overview"
        teacher = AgentContext(role="TEACHER", teacher_id=10, user_id=2)
        admin = AgentContext(role="ADMIN", user_id=1)
        for ctx in (teacher, admin):
            decision = route_query("优秀论文评选和缓答辩申请进展", ctx.role)
            self.assertEqual(decision.recommended_tools[0], name)
            toolbox = toolbox_for_role(ctx.role)
            data = toolbox.execute(name, self.db, ctx, {"limit": 1})
            self.assertEqual(data["topic_changes"]["pending_admin"], int(ctx.role == "ADMIN"))
            self.assertEqual(data["defense_deferrals"]["total"], 1)
            self.assertEqual(data["defense_deferrals"]["pending_teacher"], 1)
            self.assertEqual(data["excellence_nominations"]["approved_college"], 1)
            self.assertEqual(data["excellence_nominations"]["top_items"][0]["final_score"], 93)
            self.assertNotIn("申请", str(data))
            self.assertIn("error", toolbox.execute(name, self.db, ctx, {"limit": 99}))
        student = AgentContext(role="STUDENT", user_id=4, student_id=20)
        self.assertIn("error", toolbox_for_role("STUDENT").execute(name, self.db, student, {}))

    def test_role_isolation_and_outputs(self):
        # 1. 学生视角: 只能查自己任务书与查重, 无权调用 proposal/blind 工具
        s_box = toolbox_for_role("STUDENT")
        s_ctx = AgentContext(student_id=20, user_id=4, role="STUDENT")
        tb = s_box.execute("get_task_book_status", self.db, s_ctx, {})
        self.assertEqual(tb["status"], "ISSUED")
        self.assertTrue(tb["require_task_book_ack"])
        plag = s_box.execute("get_plagiarism_overview", self.db, s_ctx, {})
        self.assertEqual(plag["plagiarism_rate"], 28.5)
        self.assertFalse(plag["passed"])
        forbidden = s_box.execute("get_proposal_and_blind_overview", self.db, s_ctx, {})
        self.assertIn("error", forbidden)

        # 2. 教师视角隔离: 刘导师(id=11)看不到张导师(id=10)名下学生查重与自拟题目
        t2_box = toolbox_for_role("TEACHER")
        t2_ctx = AgentContext(teacher_id=11, user_id=3, role="TEACHER")
        self.assertEqual(t2_box.execute("get_plagiarism_overview", self.db, t2_ctx, {})["registered_count"], 0)
        t2_pb = t2_box.execute("get_proposal_and_blind_overview", self.db, t2_ctx, {})
        self.assertEqual(t2_pb["pending_student_proposals"], 1)
        self.assertEqual(t2_pb["proposal_items"][0]["title"], "乙自拟题目")
        # 盲审场次只返统计不泄露学生身份
        self.assertEqual(t2_pb["blind_sessions_count"], 1)
        self.assertNotIn("甲同学", str(t2_pb["blind_sessions"]))

        # 3. 管理员视角: 全校汇总 + 未选题人数(乙同学未选题=1)
        a_box = toolbox_for_role("ADMIN")
        a_ctx = AgentContext(user_id=1, role="ADMIN")
        a_tb = a_box.execute("get_task_book_status", self.db, a_ctx, {})
        self.assertEqual(a_tb["total_selected"], 1)
        self.assertEqual(a_tb["acknowledged_count"], 0)
        a_plag = a_box.execute("get_plagiarism_overview", self.db, a_ctx, {})
        self.assertEqual(a_plag["exceeded_count"], 1)
        a_pb = a_box.execute("get_proposal_and_blind_overview", self.db, a_ctx, {})
        self.assertEqual(a_pb["pending_student_proposals"], 2)
        self.assertEqual(a_pb["unassigned_students_count"], 1)
        self.assertEqual(a_pb["blind_sessions_count"], 1)

        # 4. 路由与中文化映射
        decision = route_query("查询全校任务书签收率和查重超标名单", role="ADMIN")
        self.assertIn("get_task_book_status", decision.recommended_tools)
        self.assertIn("get_plagiarism_overview", decision.recommended_tools)
        self.assertEqual(tool_label_cn("get_task_book_status"), "任务书下发与签收状态查询")
        self.assertNotIn("get_plagiarism_overview", sanitize_answer_text("调用 get_plagiarism_overview 结果如下"))


if __name__ == "__main__":
    unittest.main()
