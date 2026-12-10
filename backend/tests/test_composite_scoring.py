"""G3 测试: 三方加权总评成绩(导师+评阅人+答辩组)、去极值开关、盲审回避与配置校验."""
import json
import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import GraduationCycle, GraduationSchedule, GraduationTopic
from app.models.defense import (
    DefenseAssignment,
    DefenseExaminer,
    DefenseSession,
    ExaminerScore,
    ReviewRubric,
    ThesisEvaluation,
)
from app.models.system import OperationLog
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.defense.router import (
    EvaluationSubmitRequest,
    PeerAssignRequest,
    admin_assign_peer_reviewers,
    teacher_list_evaluations,
    teacher_submit_evaluation,
)
from app.modules.defense.service import compute_result
from app.shared import sysconfig


def _body(resp) -> dict:
    return json.loads(resp.body)


class CompositeScoringTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [400]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(obj, (ThesisEvaluation, OperationLog)):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add(GraduationSchedule(id=1, academic_year="2026", is_active=1))
        self.db.add_all([
            SysUser(id=1, username="admin", real_name="教务员", password_hash="x", role="ADMIN", status=1),
            SysUser(id=2, username="t1", real_name="张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="t2", real_name="王评阅", password_hash="x", role="TEACHER", status=1),
            SysUser(id=4, username="t3", real_name="刘评委", password_hash="x", role="TEACHER", status=1),
            SysUser(id=5, username="s1", real_name="周同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=2, teacher_no="T01"),
            TeacherProfile(id=11, user_id=3, teacher_no="T02"),
            TeacherProfile(id=12, user_id=4, teacher_no="T03"),
        ])
        self.db.add(StudentProfile(id=20, user_id=5, student_no="2026501"))
        self.db.add(GraduationTopic(id=30, teacher_id=10, title="智能评阅与三方加权系统", max_students=1, status="CLOSED"))
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        now = datetime.now()
        self.db.add(DefenseSession(
            id=50, academic_year="2026", stage="FINAL", title="终期一组",
            starts_at=now, ends_at=now + timedelta(hours=2), status="FINISHED",
        ))
        self.db.add_all([
            DefenseExaminer(id=51, session_id=50, teacher_id=10, examiner_role="EXAMINER"),
            DefenseExaminer(id=52, session_id=50, teacher_id=11, examiner_role="CHAIR"),
            DefenseExaminer(id=53, session_id=50, teacher_id=12, examiner_role="EXAMINER"),
        ])
        self.db.add(DefenseAssignment(id=60, session_id=50, cycle_id=40, seat_status="ATTENDED"))
        self.rubric = ReviewRubric(
            id=70, academic_year="2026", stage="FINAL", version=1, min_examiners=3, pass_line=60, enabled=1,
            weights_json='[{"name":"综合表现","weight":100}]',
        )
        self.db.add(self.rubric)
        # 3 位答辩评委分别打 60 / 80 / 100 -> 算术均值 80; 去最高最低后仍 80; 若打 60/84/99 -> 算术81, 去极值84
        self.db.add_all([
            ExaminerScore(id=80, assignment_id=60, examiner_id=10, rubric_id=70, status="SUBMITTED", version=1, scores_json='{"综合表现": 60}'),
            ExaminerScore(id=81, assignment_id=60, examiner_id=11, rubric_id=70, status="SUBMITTED", version=1, scores_json='{"综合表现": 84}'),
            ExaminerScore(id=82, assignment_id=60, examiner_id=12, rubric_id=70, status="SUBMITTED", version=1, scores_json='{"综合表现": 99}'),
        ])
        self.db.commit()

        self.admin = CurrentUser(id=1, username="admin", real_name="教务员", role="ADMIN", profile_id=None)
        self.sup = CurrentUser(id=2, username="t1", real_name="张导师", role="TEACHER", profile_id=10)
        self.peer = CurrentUser(id=3, username="t2", real_name="王评阅", role="TEACHER", profile_id=11)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_composite_scoring_trimmed_mean_and_blind_peer_avoidance(self):
        assignment = self.db.get(DefenseAssignment, 60)

        # 1. 默认关闭三方加权与去极值 -> (60+84+99)/3 = 81
        base = compute_result(self.db, assignment, self.rubric)
        self.assertEqual(base["score"], 81)
        self.assertFalse(base["composite"]["enabled"])

        # 2. 权重和不为 100 时配置校验拒绝
        with self.assertRaises(sysconfig.SystemConfigError):
            sysconfig.update_configs(self.db, {
                "score_composite_enabled": "true",
                "score_weight_supervisor": "40",
                "score_weight_peer": "30",
                "score_weight_defense": "40",
            }, updater_id=1)

        # 3. 开启三方加权(30/20/50) + 去最高最低分 -> 答辩分变为 84, 缺导师分与评阅分时进入 blockers
        sysconfig.update_configs(self.db, {
            "score_composite_enabled": "true",
            "score_weight_supervisor": "30",
            "score_weight_peer": "20",
            "score_weight_defense": "50",
            "score_drop_extremes": "true",
        }, updater_id=1)
        incomplete = compute_result(self.db, assignment, self.rubric)
        self.assertIsNone(incomplete["score"])
        self.assertIn("MISSING_SUPERVISOR_SCORE", incomplete["blockers"])
        self.assertIn("MISSING_PEER_SCORE", incomplete["blockers"])
        self.assertTrue(incomplete["composite"]["trimmed"])
        self.assertEqual(incomplete["composite"]["defense_score"], 84.0)

        # 4. 交叉评阅回避: 禁止指派直属导师(#10)作为评阅人; 指派王评阅(#11)盲审成功
        with self.assertRaises(ConflictException):
            admin_assign_peer_reviewers(PeerAssignRequest(cycle_ids=[40], teacher_id=10, is_blind=True), user=self.admin, db=self.db)
        _body(admin_assign_peer_reviewers(PeerAssignRequest(cycle_ids=[40], teacher_id=11, is_blind=True), user=self.admin, db=self.db))

        # 5. 王评阅看到盲审脱敏信息; 导师与评阅人分别提交 90 分与 80 分 -> 90*0.3 + 80*0.2 + 84*0.5 = 27 + 16 + 42 = 85
        peer_tasks = _body(teacher_list_evaluations(user=self.peer, db=self.db))["data"]
        self.assertEqual(len(peer_tasks), 1)
        self.assertTrue(peer_tasks[0]["is_blind"])
        self.assertNotIn("周同学", peer_tasks[0]["student_name"])
        _body(teacher_submit_evaluation(peer_tasks[0]["id"], EvaluationSubmitRequest(score=80, comment="论文结构规范"), user=self.peer, db=self.db))

        sup_tasks = _body(teacher_list_evaluations(user=self.sup, db=self.db))["data"]
        self.assertEqual(len(sup_tasks), 1)
        _body(teacher_submit_evaluation(sup_tasks[0]["id"], EvaluationSubmitRequest(score=90, comment="过程认真负责"), user=self.sup, db=self.db))

        final_comp = compute_result(self.db, assignment, self.rubric)
        self.assertEqual(final_comp["score"], 85)
        self.assertEqual(final_comp["decision"], "PASS")
        self.assertEqual(final_comp["composite"]["supervisor_score"], 90.0)
        self.assertEqual(final_comp["composite"]["peer_score"], 80.0)
        self.assertEqual(final_comp["composite"]["defense_score"], 84.0)


if __name__ == "__main__":
    unittest.main()
