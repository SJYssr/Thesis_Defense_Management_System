"""场次提醒只跟随实际席位状态，复核不能反向显示以前的成绩。"""
import unittest
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import func, select

from app.models.business import GraduationMaterial
from app.models.defense import ArchivePackage, DefenseAssignment, DefenseResult
from app.models.system import Notification
from app.models.user import SysUser
from app.modules.defense import router as api
from app.modules.defense.service import session_item, start_session
from app.shared.cycle import formal_defense_snapshot
from app.shared.lifecycle import _defense_step
from app.shared.progress import ProgressService
from tests.test_cycle import new_session
from tests.test_defense_chain import ADMIN, _assignment, _examiners, _session, _setup, _submit


class DefenseHandoffTest(unittest.TestCase):
    def setUp(self):
        self.db = new_session()
        self.addCleanup(self.db.close)
        _setup(self.db)
        self.db.add(SysUser(id=1, username="admin", role="ADMIN", password_hash="x", real_name="教务"))
        self.session = _session(self.db, status="PUBLISHED")
        _examiners(self.db)
        self.seat = _assignment(self.db)
        self.db.commit()

    def ack(self, seat_id):
        student = SimpleNamespace(id=20 + seat_id, role="STUDENT", profile_id=seat_id)
        api.acknowledge(seat_id, api.ScheduleAcknowledgment(revision=self.session.revision), student, self.db)

    def test_last_ack_notifies_once_and_removes_student_prompt(self):
        self.db.add(DefenseAssignment(id=2, session_id=1, cycle_id=2))
        self.db.commit()
        notes = select(func.count(Notification.id)).where(Notification.user_id == 1)
        self.ack(1)
        self.assertEqual(self.db.scalar(notes), 0)
        view = session_item(self.db, self.session)
        self.assertEqual((view["acknowledged_count"], view["pending_ack_count"]), (1, 1))
        self.assertEqual(_defense_step(formal_defense_snapshot(self.db, 1), True)["status_cn"], "已确认安排")
        self.assertEqual(_defense_step(formal_defense_snapshot(self.db, 2), True)["status_cn"], "已排期")
        self.ack(2)
        self.ack(2)
        self.assertEqual(self.db.scalar(notes), 1)
        api.patch_session(1, api.SessionPatch(revision=self.session.revision, location="B201", change_reason="教室调整"),
                          ADMIN, self.db)
        self.assertEqual(session_item(self.db, self.session)["pending_ack_count"], 2)
        self.assertIsNone(formal_defense_snapshot(self.db, 1)["acknowledged_at"])
        self.ack(2)
        self.ack(1)
        self.assertEqual(self.db.scalar(notes), 2)

    def test_normal_scoring_is_not_a_recheck(self):
        start_session(self.db, self.session.id, ADMIN)
        self.assertEqual(formal_defense_snapshot(self.db, 1)["status"], "CHECK_IN")
        api.patch_seat(1, api.SeatPatch(seat_status="ATTENDED"), ADMIN, self.db)
        _submit(self.db, 1, 1, {"报告质量": 80, "答辩表现": 80})
        self.assertEqual(formal_defense_snapshot(self.db, 1)["status"], "SCORING")
        _submit(self.db, 1, 2, {"报告质量": 90, "答辩表现": 90})
        current = formal_defense_snapshot(self.db, 1)
        self.assertEqual(current["status"], "SCORES_SUBMITTED")
        self.assertIsNone(current["score"])
        self.assertIsNone(current["decision"])
        self.assertNotIn("复核", _defense_step(current, True)["status_cn"])

    def test_retake_uses_published_schedule_then_latest_result(self):
        self.db.add(DefenseResult(id=1, assignment_id=1, cycle_id=1, stage="FINAL",
                                  status="PUBLISHED", decision="FAIL", score=55))
        _session(self.db, sid=2, start=self.session.starts_at + timedelta(days=10), status="PUBLISHED")
        self.db.add(DefenseAssignment(id=2, session_id=2, cycle_id=1, is_retake=True))
        self.db.flush()
        self.assertEqual(formal_defense_snapshot(self.db, 1)["status"], "SCHEDULED")
        self.db.add(DefenseResult(id=2, assignment_id=2, cycle_id=1, stage="FINAL",
                                  status="UNDER_REVIEW", decision="PASS", score=80))
        self.db.flush()
        latest = formal_defense_snapshot(self.db, 1)
        self.assertEqual(latest["status"], "UNDER_REVIEW")
        self.assertIsNone(latest["score"])

    def test_previous_pass_does_not_restore_graduation_while_latest_is_withdrawn(self):
        self.db.add(GraduationMaterial(id=1, student_id=1, teacher_id=3, cycle_id=1, topic_id=1, status="APPROVED"))
        self.db.add(ArchivePackage(id=1, student_id=1, teacher_id=3, cycle_id=1, status="ARCHIVED"))
        self.db.add(DefenseResult(id=1, assignment_id=1, cycle_id=1, stage="FINAL",
                                  status="PUBLISHED", decision="PASS", score=88))
        self.db.flush()
        self.assertTrue(ProgressService.compute(self.db, 1).completed)
        self.db.add(DefenseResult(id=2, assignment_id=2, cycle_id=1, stage="FINAL",
                                  status="WITHDRAWN", decision="PASS", score=88))
        self.db.flush()
        self.assertFalse(ProgressService.compute(self.db, 1).completed)
        self.assertIsNone(formal_defense_snapshot(self.db, 1)["score"])
