"""G4 单元测试: 答辩资格审查红绿灯 + 缓/延期答辩二级审批自动联动二辩候选池."""
from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.exceptions import register_exception_handlers
from app.core.permissions import CurrentUser, get_current_user
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _models  # noqa: F401
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationSchedule,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TaskBook,
)
from app.models.defense import DefenseAssignment, DefenseSession
from app.models.system import SystemConfig
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.defense.router import router as defense_router


class EligibilityAndDeferralTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        seq = [100]

        @event.listens_for(Session, "before_flush")
        def _assign_ids(session, *_):
            if session.get_bind() is not self.engine:
                return
            for obj in session.new:
                if hasattr(obj, "id") and getattr(obj, "id", None) is None:
                    obj.id = seq[0]
                    seq[0] += 1

        self.current_user: CurrentUser | None = None

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(defense_router, prefix="/api/v1")

        def override_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = lambda: self.current_user
        self.client = TestClient(app)

        db = self.SessionLocal()
        try:
            db.add(GraduationSchedule(id=1, academic_year="2025-2026", is_active=1))
            db.add_all([
                SystemConfig(key="require_task_book_ack", value="true"),
                SystemConfig(key="min_guidance_records", value="2"),
                SystemConfig(key="max_plagiarism_rate", value="30"),
                SystemConfig(key="enforce_plagiarism_gate", value="true"),
            ])
            u_admin = SysUser(username="admin", password_hash="x", real_name="教务", role="ADMIN", status=1)
            u_t1 = SysUser(username="t1", password_hash="x", real_name="王导师", role="TEACHER", status=1)
            u_t2 = SysUser(username="t2", password_hash="x", real_name="李导师", role="TEACHER", status=1)
            u_s1 = SysUser(username="s1", password_hash="x", real_name="达标生", role="STUDENT", status=1)
            u_s2 = SysUser(username="s2", password_hash="x", real_name="未达标生", role="STUDENT", status=1)
            db.add_all([u_admin, u_t1, u_t2, u_s1, u_s2])
            db.flush()

            tp1 = TeacherProfile(user_id=u_t1.id, teacher_no="T001")
            tp2 = TeacherProfile(user_id=u_t2.id, teacher_no="T002")
            sp1 = StudentProfile(user_id=u_s1.id, student_no="S001")
            sp2 = StudentProfile(user_id=u_s2.id, student_no="S002")
            db.add_all([tp1, tp2, sp1, sp2])
            db.flush()

            t1 = GraduationTopic(title="课题一", teacher_id=tp1.id, status="PUBLISHED")
            t2 = GraduationTopic(title="课题二", teacher_id=tp1.id, status="PUBLISHED")
            db.add_all([t1, t2])
            db.flush()

            c1 = GraduationCycle(student_id=sp1.id, academic_year="2025-2026", teacher_id=tp1.id, topic_id=t1.id, status="ACTIVE")
            c2 = GraduationCycle(student_id=sp2.id, academic_year="2025-2026", teacher_id=tp1.id, topic_id=t2.id, status="ACTIVE")
            db.add_all([c1, c2])
            db.flush()

            # s1: 全绿达标
            db.add(TaskBook(cycle_id=c1.id, student_id=sp1.id, teacher_id=tp1.id, topic_id=t1.id, status="ACKNOWLEDGED"))
            db.add_all([
                GuidanceRecord(cycle_id=c1.id, student_id=sp1.id, teacher_id=tp1.id, week_no=1, guidance_date=date.today(), student_summary="第1次", status="CONFIRMED"),
                GuidanceRecord(cycle_id=c1.id, student_id=sp1.id, teacher_id=tp1.id, week_no=2, guidance_date=date.today(), student_summary="第2次", status="CONFIRMED"),
            ])
            db.add(OpeningReport(cycle_id=c1.id, student_id=sp1.id, topic_id=t1.id, teacher_id=tp1.id, title="开题1", status="APPROVED"))
            db.add(MidtermReport(cycle_id=c1.id, student_id=sp1.id, topic_id=t1.id, teacher_id=tp1.id, status="APPROVED"))
            db.add(FinalDefense(cycle_id=c1.id, student_id=sp1.id, topic_id=t1.id, teacher_id=tp1.id, status="SUBMITTED"))
            db.add(GraduationMaterial(cycle_id=c1.id, student_id=sp1.id, topic_id=t1.id, teacher_id=tp1.id, status="SUBMITTED", plagiarism_rate=12.5))

            # s2: 多项红灯
            db.add(TaskBook(cycle_id=c2.id, student_id=sp2.id, teacher_id=tp1.id, topic_id=t2.id, status="ISSUED"))
            db.add(OpeningReport(cycle_id=c2.id, student_id=sp2.id, topic_id=t2.id, teacher_id=tp1.id, title="开题2", status="DRAFT"))
            db.add(GraduationMaterial(cycle_id=c2.id, student_id=sp2.id, topic_id=t2.id, teacher_id=tp1.id, status="DRAFT", plagiarism_rate=38.0))

            # 为 s1 创建终期答辩场次和席位
            now = datetime.now()
            sess = DefenseSession(
                academic_year="2025-2026", stage="FINAL", title="终期答辩第1组",
                starts_at=now + timedelta(days=2), ends_at=now + timedelta(days=2, hours=2),
                status="PUBLISHED", capacity=10,
            )
            db.add(sess)
            db.flush()
            asgn1 = DefenseAssignment(session_id=sess.id, cycle_id=c1.id, seat_status="SCHEDULED")
            db.add(asgn1)
            db.commit()

            self.admin = CurrentUser(id=u_admin.id, username="admin", real_name="教务", role="ADMIN", profile_id=None)
            self.t1 = CurrentUser(id=u_t1.id, username="t1", real_name="王导师", role="TEACHER", profile_id=tp1.id)
            self.t2 = CurrentUser(id=u_t2.id, username="t2", real_name="李导师", role="TEACHER", profile_id=tp2.id)
            self.s1 = CurrentUser(id=u_s1.id, username="s1", real_name="达标生", role="STUDENT", profile_id=sp1.id)
            self.s2 = CurrentUser(id=u_s2.id, username="s2", real_name="未达标生", role="STUDENT", profile_id=sp2.id)
            self.asgn1_id = asgn1.id
            self.c1_id = c1.id
        finally:
            db.close()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_eligibility_and_deferral_workflow(self) -> None:
        # 1. 红绿灯资格审查
        self.current_user = self.admin
        r = self.client.get("/api/v1/defense-sessions/eligibility-check", params={"stage": "FINAL"})
        self.assertEqual(r.status_code, 200)
        data = r.json()["data"]
        self.assertEqual(data["summary"]["total"], 2)
        self.assertEqual(data["summary"]["passed"], 1)
        by_no = {it["student_no"]: it for it in data["items"]}
        self.assertTrue(by_no["S001"]["all_passed"])
        self.assertTrue(by_no["S001"]["already_scheduled"])
        self.assertFalse(by_no["S002"]["all_passed"])
        self.assertFalse(by_no["S002"]["checks"]["task_book_ok"])
        self.assertFalse(by_no["S002"]["checks"]["guidance_ok"])
        self.assertFalse(by_no["S002"]["checks"]["stage_reports_ok"])
        self.assertFalse(by_no["S002"]["checks"]["plagiarism_ok"])

        # 2. 学生 s1 提交缓答辩申请，校验重复拦截
        self.current_user = self.s1
        r = self.client.post("/api/v1/student/defense-deferrals", json={
            "stage": "FINAL",
            "reason": "因急性肠胃炎住院治疗，附三甲医院证明，申请延期参加二辩",
        })
        self.assertEqual(r.status_code, 200)
        req1 = r.json()["data"]
        self.assertEqual(req1["status"], "PENDING_TEACHER")
        self.assertEqual(req1["assignment_id"], self.asgn1_id)

        r_dup = self.client.post("/api/v1/student/defense-deferrals", json={
            "stage": "FINAL", "reason": "重复提交测试原因超过五个字",
        })
        self.assertEqual(r_dup.status_code, 409)

        # 3. 非直属导师 t2 无权审批
        self.current_user = self.t2
        r_forbid = self.client.post(f"/api/v1/teacher/defense-deferrals/{req1['id']}/approve", json={"comment": "同意"})
        self.assertEqual(r_forbid.status_code, 404)

        # 4. 直属导师 t1 初审通过 -> PENDING_ADMIN
        self.current_user = self.t1
        r_t_ok = self.client.post(f"/api/v1/teacher/defense-deferrals/{req1['id']}/approve", json={"comment": "情况属实，同意延期"})
        self.assertEqual(r_t_ok.status_code, 200)
        self.assertEqual(r_t_ok.json()["data"]["status"], "PENDING_ADMIN")

        # 5. 教务终审通过 -> APPROVED + 自动延期原席位 + 进入二辩候选池
        self.current_user = self.admin
        r_a_ok = self.client.post(f"/api/v1/admin/defense-deferrals/{req1['id']}/approve", json={"comment": "教务核准，安排二辩"})
        self.assertEqual(r_a_ok.status_code, 200)
        self.assertEqual(r_a_ok.json()["data"]["status"], "APPROVED")
        self.assertTrue(r_a_ok.json()["data"]["seat_postponed"])

        r_retake = self.client.get("/api/v1/defense-sessions/retake-candidates", params={"stage": "FINAL"})
        self.assertEqual(r_retake.status_code, 200)
        retake_cycles = [x["cycle_id"] for x in r_retake.json()["data"]["items"]]
        self.assertIn(self.c1_id, retake_cycles)

        # 6. 学生 s2 申请 -> 撤回 -> 重新申请 -> 导师驳回(无原因拒/有原因过)
        self.current_user = self.s2
        r2 = self.client.post("/api/v1/student/defense-deferrals", json={
            "stage": "FINAL", "reason": "代码尚未调试完成希望延期一周答辩",
        })
        self.assertEqual(r2.status_code, 200)
        req2_id = r2.json()["data"]["id"]
        r2_cancel = self.client.post(f"/api/v1/student/defense-deferrals/{req2_id}/cancel")
        self.assertEqual(r2_cancel.status_code, 200)
        self.assertEqual(r2_cancel.json()["data"]["status"], "CANCELLED")

        r3 = self.client.post("/api/v1/student/defense-deferrals", json={
            "stage": "FINAL", "reason": "重新提交延期理由实验数据需要补充",
        })
        self.assertEqual(r3.status_code, 200)
        req3_id = r3.json()["data"]["id"]

        self.current_user = self.t1
        r_rej_empty = self.client.post(f"/api/v1/teacher/defense-deferrals/{req3_id}/reject", json={"comment": ""})
        self.assertEqual(r_rej_empty.status_code, 400)
        r_rej_ok = self.client.post(f"/api/v1/teacher/defense-deferrals/{req3_id}/reject", json={"comment": "请抓紧完善后按时参加一辩"})
        self.assertEqual(r_rej_ok.status_code, 200)
        self.assertEqual(r_rej_ok.json()["data"]["status"], "REJECTED")


if __name__ == "__main__":
    unittest.main()
