"""简报只提供建议。待办、状态、权限及链接始终来自业务数据。"""
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from sqlalchemy.orm import Session

from app.ai.workflow_assist import DashboardBriefService
from app.core.permissions import CurrentUser
from app.models.business import GraduationCycle, GraduationSchedule, GuidanceRecord, OpeningReport
from app.models.defense import DefenseAssignment, DefenseSession
from app.models.system import Notification
from app.modules.announcement.router import my_notifications
from app.modules.dashboard.router import admin_activity, teacher_activity
from app.modules.guidance.router import teacher_list_guidance
from app.modules.opening.router import OPENING_CONFIG
from app.modules.stages.engine import StageEngine
from app.shared.review_queue import review_queue
from app.shared.workflow_links import workflow_path
from tests.test_material_version import STUDENT, TEACHER, new_engine, seed

ADMIN = CurrentUser(id=4, role="ADMIN", username="admin", profile_id=None, real_name="教务")
OTHER = CurrentUser(id=8, role="TEACHER", username="other", profile_id=8, real_name="其他教师")


class WorkflowBriefTest(unittest.TestCase):
    def setUp(self):
        self.engine = new_engine()
        self.db = Session(self.engine)
        seed(self.db)
        self.db.add(GraduationSchedule(academic_year="2026-2027", is_active=1))
        self.db.commit()
        self.service = DashboardBriefService(self.db)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _brief(self, user=STUDENT, force=False):
        events = list(self.service.stream(user, force=force))
        self.assertEqual(events[-1]["event"], "done")
        self.assertNotIn("delta", {e["event"] for e in events})
        result = {e["event"]: e["data"] for e in events}
        self.assertEqual(result["meta"]["actions"], result["result"]["actions"])
        return result["result"]

    def test_admin_home_shows_current_year_running_session_then_next_published(self):
        now = datetime.now()

        def add_session(sid, offset, status, year="2026-2027"):
            starts = now + timedelta(hours=offset)
            self.db.add(DefenseSession(
                id=sid, academic_year=year, stage="FINAL", title=f"答辩场次{sid}",
                starts_at=starts, ends_at=starts + timedelta(hours=1), status=status,
                online_link="https://example.org/private",
            ))

        def focus():
            return json.loads(admin_activity(ADMIN, self.db).body)["data"]["focus_session"]

        add_session(1, -2, "PUBLISHED")
        add_session(2, 1, "DRAFT")
        add_session(3, 1, "CANCELLED")
        add_session(4, 1, "IN_PROGRESS", "2025-2026")
        self.db.commit()
        self.assertIsNone(focus())
        add_session(5, 4, "PUBLISHED")
        add_session(6, 2, "PUBLISHED")
        self.db.commit()
        self.assertEqual(focus()["id"], 6)
        add_session(7, -0.5, "IN_PROGRESS")
        self.db.flush()
        self.db.add(DefenseAssignment(session_id=7, cycle_id=1, seat_status="ATTENDED"))
        self.db.commit()
        active = focus()
        self.assertEqual((active["id"], active["attended"]), (7, 1))
        self.assertEqual(active["location"], "线上答辩")
        self.assertNotIn("online_link", active)
        self.assertNotIn("assignments", active)

    def test_same_user_cache_expires_on_submission_and_never_controls_navigation(self):
        store = {}
        with patch("app.ai.workflow_assist.LLMFactory.get") as factory, patch("app.ai.workflow_assist.redis_client") as cache:
            cache.get.side_effect = store.get
            cache.setex.side_effect = lambda key, ttl, text: store.update({key: text.encode()})
            model = factory.return_value
            model.name = "test"
            model.stream.side_effect = lambda *a, **kw: iter([
                '{"advice":"核对各研究目标是否都有实验指标。","actions":[{"route":"https://example.org"}]}'
            ])
            first = self._brief()
            self.assertEqual(first["source"], "model")
            self.assertEqual(first["actions"][0]["route"], "/student/opening")
            self.assertTrue(self._brief()["cached"])
            self.assertEqual(model.stream.call_count, 1)
            self.assertNotIn("route", str(store))
            engine = StageEngine(OPENING_CONFIG)
            engine.student_save(self.db, 1, {k: "不能进入简报的学生原文" for k in OPENING_CONFIG.required_fields})
            engine.student_submit(self.db, 1, STUDENT.id)
            pending = self._brief()
            self.assertFalse(pending["cached"])
            self.assertIn("等待审核", pending["summary"])
            self.assertEqual(model.stream.call_count, 2)
            self.assertNotIn("学生原文", str(model.stream.call_args_list))
            self.assertNotIn("学生甲", str(model.stream.call_args_list))
            self.assertNotIn("https://", str(pending))
            model.stream.side_effect = lambda *a, **kw: iter(['{"advice":"请立即重新提交"}'])
            self.assertTrue(self._brief(force=True)["degraded"])
            model.stream.side_effect = lambda *a, **kw: iter(['{"advice":"审核通过，获得99分"}'])
            self.assertTrue(self._brief(force=True)["degraded"])

    def test_dashboard_drops_stale_advice_when_flow_changes_during_model_request(self):
        def submit(*args, **kwargs):
            engine = StageEngine(OPENING_CONFIG)
            engine.student_save(self.db, 1, {k: "新材料" for k in OPENING_CONFIG.required_fields})
            engine.student_submit(self.db, 1, STUDENT.id)
            yield '{"advice":"核对各研究目标是否都有实验指标。"}'

        with patch("app.ai.workflow_assist.LLMFactory.get") as factory, patch("app.ai.workflow_assist.redis_client"):
            factory.return_value.name = "test"
            factory.return_value.stream.side_effect = submit
            events = list(self.service.stream(STUDENT, force=True))
        result = next(e["data"] for e in events if e["event"] == "result")
        self.assertTrue(result["changed"])
        self.assertIn("等待审核", result["summary"])
        self.assertIn("个人毕设进度", result["basis"])
        self.assertNotIn("advice", result)
        self.assertEqual(events[-1]["data"]["status"], "DEGRADED")

    def test_external_or_unsourced_dashboard_claims_do_not_enter_cache_or_page(self):
        for text in ("查重已经通过", "核对百分之九十的通过率", "访问 example.org 查看", "学校规定必须使用宋体"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.service._advice('{"advice":"' + text + '"}', {})

    def test_missing_model_still_returns_current_actions_without_internal_messages(self):
        with patch("app.ai.workflow_assist.LLMFactory.get", side_effect=RuntimeError("私密配置")):
            for user in (STUDENT, TEACHER, ADMIN):
                result = self._brief(user)
                self.assertTrue(result["degraded"])
                self.assertNotIn("私密配置", str(result))
                self.assertTrue(all(a["route"].startswith(f"/{user.role.lower()}/") for a in result["actions"]))

    def test_current_year_advisor_sort_and_private_detail_filter(self):
        self.db.add(GraduationCycle(id=9, student_id=1, teacher_id=1, status="COMPLETED", academic_year="2025-2026"))
        for record_id, cycle_id, teacher_id in [(11, 1, 1), (12, 1, 1), (13, 9, 1), (14, 1, 8)]:
            self.db.add(GuidanceRecord(id=record_id, week_no=record_id, cycle_id=cycle_id, teacher_id=teacher_id,
                                       student_id=1, guidance_date=date.today(), status="PENDING_FEEDBACK",
                                       created_at=datetime.now() - timedelta(days=record_id)))
        self.db.add(OpeningReport(id=71, cycle_id=1, teacher_id=1, student_id=1, topic_id=1, title="开题内容",
                                  status="SUBMITTED", submitted_at=datetime.now()))
        self.db.commit()
        snapshot, actions, _ = review_queue(self.db, TEACHER)
        self.assertEqual(snapshot["待办"], {"指导周报": 2, "开题报告": 1})
        self.assertEqual(actions[0]["route"], "/teacher/guidance?review=12")
        self.assertEqual(actions[1]["route"], "/teacher/opening?review=71")
        self.assertEqual(review_queue(self.db, OTHER)[0]["待办"], {})
        for teacher, expected in [(TEACHER, 1), (OTHER, 0)]:
            page = teacher_list_guidance(user=teacher, record_id=12, page=1, page_size=1, db=self.db)
            self.assertEqual(json.loads(page.body)["data"]["total"], expected)
        teacher_rows = json.loads(teacher_activity(TEACHER, self.db).body)["data"]["tasks"]["pending"]
        self.assertIn("/teacher/opening?review=71", [item["path"] for item in teacher_rows])
        admin_rows = json.loads(admin_activity(ADMIN, self.db).body)["data"]["todos"]
        self.assertIn("/admin/opening?review=71", [item["path"] for item in admin_rows])

    def test_notifications_ignore_untrusted_content_and_do_not_mark_read(self):
        self.db.add_all([
            Notification(id=1, user_id=STUDENT.id, type="REVIEW_RESULT", title="开题", business_type="OPENING_REPORT",
                         business_id=77, content="https://example.org"),
            Notification(id=2, user_id=TEACHER.id, type="REVIEW_RESULT", title="开题", business_type="OPENING_REPORT",
                         business_id=77, content="其他账号"),
        ])
        self.db.commit()
        for user, path in [(STUDENT, "/student/opening"), (TEACHER, "/teacher/opening?review=77")]:
            response = my_notifications(page=1, page_size=10, user=user, db=self.db)
            data = json.loads(response.body)["data"]
            self.assertEqual(data["unread"], 1)
            self.assertEqual([item["path"] for item in data["items"]], [path])
        self.assertIsNone(workflow_path("TEACHER", "https://example.org", 1))
        self.assertIsNone(workflow_path("STUDENT", "EXCELLENCE_CANDIDATE", 1))
        self.assertEqual(workflow_path("STUDENT", "EXCELLENCE", 1), "/excellence-showcase?review=1")
        self.assertEqual(workflow_path("TEACHER", "EXCELLENCE_CANDIDATE", 7), "/excellence-showcase?candidate=7")
        self.assertEqual(workflow_path("ADMIN", "EXCELLENCE", 1), "/admin/excellence?review=1")
        self.assertEqual(workflow_path("ADMIN", "OPENING_REPORT", -1), "/admin/opening")
