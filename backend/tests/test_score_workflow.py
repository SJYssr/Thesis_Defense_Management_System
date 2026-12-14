"""从评分到发布的交接，包括未生成结论时的并发首发。"""
import itertools
import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException
from app.models.business import GraduationProcess
from app.models.defense import DefenseResult, ExaminerScore
from app.models.system import Notification, OperationLog
from app.models.user import SysUser
from app.modules.dashboard.router import admin_activity, teacher_activity
from app.modules.defense import router as api
from app.shared import state_machine as sm
from app.shared.review_queue import review_queue
from tests.postgres_support import postgres_schema
from tests.test_defense_chain import ADMIN, _assignment, _examiners, _session, _setup, _sqlite_session, _submit

TEACHER_A = SimpleNamespace(id=11, role="TEACHER", profile_id=1, username="t1")
TEACHER_B = SimpleNamespace(id=12, role="TEACHER", profile_id=2, username="t2")


def data(response):
    return json.loads(response.body)["data"]


def scores(n):
    return {"报告质量": n, "答辩表现": n}


def prepare(db, min_examiners=2):
    _setup(db, min_examiners=min_examiners)
    db.add(SysUser(id=1, username="admin", password_hash="x", real_name="管理员", role="ADMIN"))
    session = _session(db, status="IN_PROGRESS")
    _examiners(db)
    _assignment(db, seat_status="ATTENDED")
    db.add(GraduationProcess(id=1, student_id=1, cycle_id=1))
    db.commit()
    return session


class ScoreWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.db = _sqlite_session()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        # 系统日志使用 BIGINT 主键，SQLite 单测给定独立编号，不修改整个套件的 ORM 元数据。
        ids = itertools.count(1)

        @event.listens_for(self.db, "before_flush")
        def ids_for_sqlite(db, *_):
            for item in db.new:
                if isinstance(item, (OperationLog, Notification)) and item.id is None:
                    item.id = next(ids)

        self.session = prepare(self.db, min_examiners=1)

    def preview(self):
        return data(api.preview_assignment(1, ADMIN, self.db))

    def publish(self, preview):
        return data(api.publish_preview(1, api.PublishPreview(expected_context=preview["context_key"]), ADMIN, self.db))

    def submit(self, who, points, key=None):
        return data(api.submit_score(1, api.ReviewSave(scores=scores(points), expected_draft=key), who, self.db))

    def test_home_and_brief_follow_each_examiner_without_disclosing_blind_identity(self):
        self.session.is_blind = True
        self.db.commit()
        advisor = SimpleNamespace(id=13, profile_id=3, role="TEACHER")
        teacher_link = "/teacher/review-workbench?review=1"
        admin_link = "/admin/score-review?review=1"

        def assigned(user):
            panel = data(teacher_activity(user, self.db))
            counts, actions, _ = review_queue(self.db, user)
            self.assertEqual(counts["待办"].get("答辩评分", 0), panel["pending_breakdown"]["scores"])
            self.assertNotIn("学生A", json.dumps([panel["tasks"]["pending"], counts, actions], ensure_ascii=False))
            found = teacher_link in [item["path"] for item in panel["tasks"]["pending"]]
            self.assertEqual(found, teacher_link in [item["route"] for item in actions])
            return found

        def collected():
            page = data(admin_activity(ADMIN, self.db, kind="score"))
            counts, actions, _ = review_queue(self.db, ADMIN)
            self.assertEqual(counts["待办"].get("成绩核对", 0), page["total"])
            self.assertNotIn("学生A", json.dumps([counts, actions], ensure_ascii=False))
            self.assertEqual(bool(page["total"]), admin_link in [item["route"] for item in actions])
            return admin_link in [item["path"] for item in page["todos"]]

        self.assertFalse(assigned(advisor))
        self.assertTrue(assigned(TEACHER_A))
        self.assertTrue(assigned(TEACHER_B))
        self.assertFalse(collected())
        a = self.submit(TEACHER_A, 84)
        self.assertFalse(assigned(TEACHER_A))
        self.assertTrue(assigned(TEACHER_B))
        self.assertFalse(collected())  # 仅达到最低人数，尚未交齐
        self.submit(TEACHER_B, 92)
        self.assertTrue(collected())
        self.assertFalse(assigned(TEACHER_B))
        self.publish(self.preview())
        self.assertFalse(collected())
        request = api.ReopenRequest(reason="复核指定评委", expected_context=self.preview()["context_key"])
        api.reopen_score(a["id"], request, ADMIN, self.db)
        self.assertTrue(assigned(TEACHER_A))
        self.assertFalse(assigned(TEACHER_B))
        self.assertFalse(collected())
        self.submit(TEACHER_A, 86)
        self.assertTrue(collected())

    def test_read_only_preview_then_atomic_publish_and_stale_guard(self):
        for sid in range(2, 25):
            _session(self.db, sid=sid, start=self.session.starts_at + timedelta(days=sid))
        self.submit(TEACHER_A, 84)
        old = self.preview()
        self.assertEqual(old["session_offset"], 23)
        self.assertEqual(old["waiting"], ["评委乙"])
        self.assertTrue(old["publishable"])
        self.assertIsNone(self.db.scalar(select(DefenseResult)))
        self.assertIsNone(self.db.scalar(select(Notification)))
        self.submit(TEACHER_B, 92)
        current = self.preview()
        self.assertEqual(current["score"], 88)
        self.assertEqual(current["context_key"], self.preview()["context_key"])
        self.assertEqual(self.db.scalar(select(func.count(Notification.id)).where(Notification.user_id == 1)), 1)
        with self.assertRaises(ConflictException):
            self.publish(old)
        self.assertIsNone(self.db.scalar(select(DefenseResult)))
        self.assertEqual(self.publish(current)["score"], 88)
        with self.assertRaises(ConflictException):
            self.publish(current)
        self.assertEqual(self.db.scalar(select(func.count(DefenseResult.id))), 1)
        self.assertNotIn("88", self.db.scalars(select(Notification).order_by(Notification.id.desc())).first().content)

    def test_reopen_one_locks_even_quorum_until_that_examiner_resubmits(self):
        a = self.submit(TEACHER_A, 84)
        b = self.submit(TEACHER_B, 92)
        self.publish(self.preview())
        before = self.preview()
        request = api.ReopenRequest(reason="请核对答辩表现", expected_context=before["context_key"])
        api.reopen_score(a["id"], request, ADMIN, self.db)
        with self.assertRaises(ConflictException):
            api.reopen_score(b["id"], request, ADMIN, self.db)
        p = self.preview()
        self.assertEqual(p["rechecking"], ["评委甲"])
        self.assertEqual(p["valid_count"], p["min_required"])
        self.assertFalse(p["publishable"])
        self.assertIn("RECHECK_PENDING", p["blockers"])
        self.assertIsNone(p["published_score"])
        with self.assertRaises(BusinessException):
            api.publish_result(p["result_id"], ADMIN, self.db)
        saved = data(api.save_review(1, api.ReviewSave(scores=scores(86)), TEACHER_A, self.db))
        self.assertEqual(saved["version"], 2)
        self.assertFalse(self.preview()["publishable"])
        self.submit(TEACHER_A, 86, saved["draft_key"])
        self.assertEqual(self.publish(self.preview())["score"], 89)
        self.db.expire_all()
        self.assertEqual(self.db.get(ExaminerScore, b["id"]).status, "SUBMITTED")
        self.assertEqual(self.db.get(ExaminerScore, a["id"]).status, "SUPERSEDED")
        recipients = self.db.scalars(select(Notification.user_id).where(Notification.title == "评分复核重开通知"))
        self.assertEqual(list(recipients), [TEACHER_A.id])

    def test_stale_draft_and_score_ownership(self):
        first = data(api.get_review(1, TEACHER_A, self.db))["draft_key"]
        saved = data(api.save_review(1, api.ReviewSave(scores=scores(82), expected_draft=first), TEACHER_A, self.db))
        with self.assertRaises(ConflictException):
            self.submit(TEACHER_A, 61, first)
        row = self.db.get(ExaminerScore, saved["id"])
        with self.assertRaises(PermissionDeniedException):
            sm.transition(self.db, sm.SCORE, row, "submit", TEACHER_B)
        self.assertEqual(row.status, "DRAFT")
        self.submit(TEACHER_A, 82, saved["draft_key"])
        self.publish(self.preview())
        with self.assertRaises(BusinessException):
            self.submit(TEACHER_B, 75)

    def test_blocked_preview_does_not_create_result(self):
        p = self.preview()
        self.assertFalse(p["publishable"])
        with self.assertRaises(BusinessException):
            self.publish(p)
        self.assertIsNone(self.db.scalar(select(DefenseResult)))


@unittest.skipUnless(os.getenv("TEST_POSTGRES_URL"), "需要隔离的 PostgreSQL 测试库")
class AtomicScorePublishTest(unittest.TestCase):
    def test_concurrent_first_publish_creates_one_result_and_notification(self):
        engine = self.enterContext(postgres_schema())
        with Session(engine) as db:
            prepare(db)
            _submit(db, 1, 1, scores(84))
            _submit(db, 1, 2, scores(92))
            db.commit()
            key = data(api.preview_assignment(1, ADMIN, db))["context_key"]
        wait_for_both = threading.Barrier(2)

        def publish():
            with Session(engine) as db:
                wait_for_both.wait(timeout=15)
                try:
                    return data(api.publish_preview(1, api.PublishPreview(expected_context=key), ADMIN, db))["status"]
                except ConflictException:
                    return "STALE"

        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(publish) for _ in range(2)]
            self.assertCountEqual([f.result(timeout=30) for f in tasks], ["PUBLISHED", "STALE"])
        with Session(engine) as db:
            self.assertEqual(list(db.scalars(select(DefenseResult.score))), [88])
            self.assertEqual(list(db.scalars(select(Notification.user_id))), [21])
