"""全生命周期 7 阶段引导视图与学生阶段撤回接口单测."""
import unittest
from datetime import datetime

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.exceptions import BusinessException
from app.core.permissions import CurrentUser, require_student
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationTopic,
    MidtermReport,
    OpeningReport,
    TopicSelection,
)
from app.models.defense import ArchivePackage, DefenseAssignment, DefenseResult, DefenseSession
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.material import router as material_router_module
from app.modules.opening import router as opening_router_module
from app.shared.lifecycle import build_full_lifecycle


class WorkflowLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self.db: Session = self.Session()

        self.db.add_all([
            SysUser(id=1, username="t1", password_hash="x", real_name="张老师", role="TEACHER"),
            SysUser(id=2, username="s1", password_hash="x", real_name="王小明", role="STUDENT"),
            TeacherProfile(id=101, user_id=1, teacher_no="T001"),
            StudentProfile(id=201, user_id=2, student_no="S2026001"),
            GraduationTopic(id=301, title="基于RAG的毕业设计管理系统", teacher_id=101, status="PUBLISHED"),
            GraduationCycle(id=401, academic_year="2025-2026", student_id=201, topic_id=301, teacher_id=101, status="ACTIVE"),
            TopicSelection(id=501, student_id=201, topic_id=301, teacher_id=101, cycle_id=401,
                           status="APPROVED", active_flag=1),
            GraduationProcess(id=601, student_id=201, cycle_id=401, topic_id=301, teacher_id=101,
                              current_stage="OPENING", progress_percent=15),
        ])
        self.db.commit()

        self.app = FastAPI()

        @self.app.exception_handler(BusinessException)
        async def _biz_handler(_, exc: BusinessException):
            return JSONResponse(status_code=400, content={"code": exc.code, "message": exc.message, "data": None})

        self.app.include_router(opening_router_module.student_router, prefix="/api/v1")
        self.app.include_router(material_router_module.router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.app.dependency_overrides[require_student] = lambda: CurrentUser(
            id=2, username="s1", real_name="王小明", role="STUDENT", profile_id=201)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_stage_withdraw_transitions_submitted_to_draft_and_rejects_approved(self):
        opening = OpeningReport(
            id=701, student_id=201, cycle_id=401, topic_id=301, teacher_id=101,
            title="开题报告", research_background="背景", research_content="内容",
            research_method="方法", schedule_plan="计划", status="SUBMITTED", current_version=1,
        )
        self.db.add(opening)
        self.db.commit()

        # GET 返回 can_withdraw=True
        view_resp = self.client.get("/api/v1/student/opening-report")
        self.assertEqual(view_resp.status_code, 200)
        self.assertTrue(view_resp.json()["data"]["can_withdraw"])

        # 撤回成功 -> DRAFT
        w_resp = self.client.post("/api/v1/student/opening-report/withdraw")
        self.assertEqual(w_resp.status_code, 200)
        self.assertEqual(w_resp.json()["data"]["status"], "DRAFT")
        self.assertFalse(w_resp.json()["data"]["can_withdraw"])
        self.assertTrue(w_resp.json()["data"]["can_edit"])

        # DRAFT 态再次撤回 -> 40003 非法转移
        w_again = self.client.post("/api/v1/student/opening-report/withdraw")
        self.assertEqual(w_again.status_code, 400)
        self.assertEqual(w_again.json()["code"], 40003)

    def test_material_withdraw_transitions_submitted_to_draft(self):
        mat = GraduationMaterial(
            id=801, student_id=201, cycle_id=401, topic_id=301, teacher_id=101,
            status="SUBMITTED",
        )
        self.db.add(mat)
        self.db.commit()

        resp = self.client.post("/api/v1/student/material/withdraw")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["status"], "DRAFT")
        self.assertFalse(resp.json()["data"]["can_withdraw"])

    def test_full_lifecycle_7_steps_and_90_percent_blockers_then_complete(self):
        # 5 个材料阶段全部 APPROVED，但答辩和归档尚未完成 -> 进度 90%，明确暴露两个 blocker
        self.db.add_all([
            OpeningReport(id=711, student_id=201, cycle_id=401, topic_id=301, teacher_id=101, title="开题报告", status="APPROVED"),
            MidtermReport(id=712, student_id=201, cycle_id=401, topic_id=301, teacher_id=101, status="APPROVED"),
            FinalDefense(id=713, student_id=201, cycle_id=401, topic_id=301, teacher_id=101, status="APPROVED"),
            GraduationMaterial(id=714, student_id=201, cycle_id=401, topic_id=301, teacher_id=101, status="APPROVED"),
        ])
        self.db.commit()

        lc = build_full_lifecycle(self.db, 201)
        self.assertEqual(len(lc["steps"]), 7)
        self.assertEqual([s["key"] for s in lc["steps"]],
                         ["SELECTION", "OPENING", "MIDTERM", "FINAL", "MATERIAL", "DEFENSE", "ARCHIVE"])
        self.assertFalse(lc["completed"])
        self.assertEqual(lc["percent"], 90)
        self.assertIn("答辩结论未发布", lc["blockers"])
        self.assertIn("归档材料未批准", lc["blockers"])
        self.assertEqual(lc["next_action"]["step_key"], "DEFENSE")
        self.assertTrue(lc["steps"][5]["current"])

        # 发布正式答辩 PASS + 归档 ARCHIVED -> 100% 完成
        sess = DefenseSession(id=900, academic_year="2025-2026", stage="FINAL", title="终期答辩",
                              starts_at=datetime.now(), ends_at=datetime.now(), status="FINISHED")
        asn = DefenseAssignment(id=901, session_id=900, cycle_id=401, seat_status="ATTENDED")
        self.db.add_all([
            sess,
            asn,
            DefenseResult(id=902, assignment_id=901, cycle_id=401, stage="FINAL", score=88, decision="PASS",
                          status="PUBLISHED", published_at=datetime.now()),
            ArchivePackage(id=903, cycle_id=401, student_id=201, teacher_id=101,
                           status="ARCHIVED", archived_at=datetime.now()),
        ])
        self.db.commit()

        lc_done = build_full_lifecycle(self.db, 201)
        self.assertTrue(lc_done["completed"])
        self.assertEqual(lc_done["percent"], 100)
        self.assertEqual(lc_done["blockers"], [])
        self.assertEqual(lc_done["next_action"]["urgency"], "done")
        self.assertTrue(all(s["done"] for s in lc_done["steps"]))


if __name__ == "__main__":
    unittest.main()
