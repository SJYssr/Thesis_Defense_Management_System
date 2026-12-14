"""G5 单元测试: 优秀毕业论文推优门槛、教务终审、Excel 导出、全校展馆与 ArchiveConsent 隐私控制."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.exceptions import register_exception_handlers
from app.core.permissions import CurrentUser, get_current_user
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationSchedule,
    GraduationTopic,
)
from app.models.defense import (
    ArchiveConsent,
    ArchiveDownloadLog,
    ArchiveFile,
    ArchivePackage,
    DefenseAssignment,
    DefenseResult,
    DefenseSession,
)
from app.models.system import SysFile
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.excellence.router import router as excellence_router
from app.shared.storage import storage


class ExcellenceShowcaseTests(unittest.TestCase):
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
        app.include_router(excellence_router, prefix="/api/v1")

        def override_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = lambda: self.current_user
        self.client = TestClient(app)

        self._orig_base_dir = storage.base_dir
        self._tmpdir = tempfile.TemporaryDirectory()
        storage.base_dir = Path(self._tmpdir.name).resolve()

        db = self.SessionLocal()
        try:
            db.add(GraduationSchedule(id=1, academic_year="2025-2026", is_active=1))
            u_admin = SysUser(username="admin", password_hash="x", real_name="教务", role="ADMIN", status=1)
            u_t1 = SysUser(username="t1", password_hash="x", real_name="张导师", role="TEACHER", status=1)
            u_s1 = SysUser(username="s1", password_hash="x", real_name="优秀生甲", role="STUDENT", status=1)
            u_s2 = SysUser(username="s2", password_hash="x", real_name="查重超标生", role="STUDENT", status=1)
            u_s3 = SysUser(username="s3", password_hash="x", real_name="访客学生", role="STUDENT", status=1)
            db.add_all([u_admin, u_t1, u_s1, u_s2, u_s3])
            db.flush()

            tp1 = TeacherProfile(user_id=u_t1.id, teacher_no="T001")
            sp1 = StudentProfile(user_id=u_s1.id, student_no="S001")
            sp2 = StudentProfile(user_id=u_s2.id, student_no="S002")
            sp3 = StudentProfile(user_id=u_s3.id, student_no="S003")
            db.add_all([tp1, sp1, sp2, sp3])
            db.flush()

            t1 = GraduationTopic(title="基于多智能体的智能答辩系统", teacher_id=tp1.id, status="PUBLISHED")
            t2 = GraduationTopic(title="查重偏高论文题目", teacher_id=tp1.id, status="PUBLISHED")
            db.add_all([t1, t2])
            db.flush()

            c1 = GraduationCycle(student_id=sp1.id, academic_year="2025-2026", teacher_id=tp1.id, topic_id=t1.id, status="ACTIVE")
            c2 = GraduationCycle(student_id=sp2.id, academic_year="2025-2026", teacher_id=tp1.id, topic_id=t2.id, status="ACTIVE")
            db.add_all([c1, c2])
            db.flush()

            db.add(GraduationMaterial(cycle_id=c1.id, student_id=sp1.id, topic_id=t1.id, teacher_id=tp1.id, status="APPROVED", plagiarism_rate=8.2))
            db.add(GraduationMaterial(cycle_id=c2.id, student_id=sp2.id, topic_id=t2.id, teacher_id=tp1.id, status="APPROVED", plagiarism_rate=22.0))

            now = datetime.now()
            sess = DefenseSession(
                academic_year="2025-2026", stage="FINAL", title="终期答辩",
                starts_at=now - timedelta(days=1), ends_at=now, status="FINISHED", capacity=10,
            )
            db.add(sess)
            db.flush()
            a1 = DefenseAssignment(session_id=sess.id, cycle_id=c1.id, seat_status="ATTENDED")
            a2 = DefenseAssignment(session_id=sess.id, cycle_id=c2.id, seat_status="ATTENDED")
            db.add_all([a1, a2])
            db.flush()

            res1 = DefenseResult(assignment_id=a1.id, cycle_id=c1.id, stage="FINAL", score=94, decision="PASS", status="PUBLISHED")
            res2 = DefenseResult(assignment_id=a2.id, cycle_id=c2.id, stage="FINAL", score=92, decision="PASS", status="PUBLISHED")
            db.add_all([res1, res2])
            db.flush()

            # 为 s1 创建已归档包与物理文件，但初始不给 FULL_TEXT 授权
            stored_name, rel_path = storage.save(b"PDF-THESIS-CONTENT", "优秀论文终稿.pdf")
            sf = SysFile(
                original_name="优秀论文终稿.pdf", stored_name=stored_name, storage_path=rel_path,
                size=18, mime_type="application/pdf", uploader_id=u_s1.id,
            )
            db.add(sf)
            db.flush()
            pkg = ArchivePackage(
                cycle_id=c1.id, student_id=sp1.id, teacher_id=tp1.id, result_id=res1.id,
                title="基于多智能体的智能答辩系统", abstract="本文设计了完整闭环系统", keywords="RAG,Agent",
                status="ARCHIVED",
            )
            db.add(pkg)
            db.flush()
            db.add(ArchiveFile(package_id=pkg.id, file_id=sf.id, file_role="THESIS", version=1))
            db.commit()

            self.admin = CurrentUser(id=u_admin.id, username="admin", real_name="教务", role="ADMIN", profile_id=None)
            self.t1 = CurrentUser(id=u_t1.id, username="t1", real_name="张导师", role="TEACHER", profile_id=tp1.id)
            self.s1 = CurrentUser(id=u_s1.id, username="s1", real_name="优秀生甲", role="STUDENT", profile_id=sp1.id)
            self.s3 = CurrentUser(id=u_s3.id, username="s3", real_name="访客学生", role="STUDENT", profile_id=sp3.id)
            self.c1_id = c1.id
            self.c2_id = c2.id
            self.pkg_id = pkg.id
            self.u_s1_id = u_s1.id
        finally:
            db.close()

    def tearDown(self) -> None:
        storage.base_dir = self._orig_base_dir
        self._tmpdir.cleanup()
        self.engine.dispose()

    def test_excellence_nomination_showcase_and_consent(self) -> None:
        # 1. 教师查看候选名单
        self.current_user = self.t1
        r = self.client.get("/api/v1/excellence/eligible")
        self.assertEqual(r.status_code, 200)
        items = r.json()["data"]["items"]
        self.assertEqual(len(items), 2)

        # 2. 查重超标(22% > 15%)不可提名
        r_bad = self.client.post("/api/v1/excellence/nominate", json={
            "cycle_id": self.c2_id, "award_level": "COLLEGE", "nomination_reason": "尝试提名查重率偏高的论文",
        })
        self.assertEqual(r_bad.status_code, 400)

        # 3. 正常提名 s1 为院级优秀
        r_ok = self.client.post("/api/v1/excellence/nominate", json={
            "cycle_id": self.c1_id, "award_level": "COLLEGE", "nomination_reason": "系统工程实现完整，创新突出，强烈推荐推优",
        })
        self.assertEqual(r_ok.status_code, 200)
        nom_id = r_ok.json()["data"]["id"]
        self.assertEqual(r_ok.json()["data"]["status"], "NOMINATED")

        # 4. 教务终审批准并升级为校级优秀
        self.current_user = self.admin
        r_app = self.client.post(f"/api/v1/admin/excellence/{nom_id}/approve", json={
            "award_level": "UNIVERSITY", "comment": "评审组一致同意评为校级优秀",
        })
        self.assertEqual(r_app.status_code, 200)
        self.assertEqual(r_app.json()["data"]["status"], "APPROVED")
        self.assertEqual(r_app.json()["data"]["award_level"], "UNIVERSITY")

        # 5. 导出 Excel 汇总表
        r_xlsx = self.client.get("/api/v1/admin/excellence/export-xlsx")
        self.assertEqual(r_xlsx.status_code, 200)
        self.assertIn("spreadsheetml", r_xlsx.headers["content-type"])
        self.assertTrue(len(r_xlsx.content) > 1000)

        # 6. 其他学生访问全校展馆: 无 FULL_TEXT 授权时不可下载全文
        self.current_user = self.s3
        r_sc = self.client.get("/api/v1/excellence/showcase")
        self.assertEqual(r_sc.status_code, 200)
        sc_items = r_sc.json()["data"]
        self.assertEqual(len(sc_items), 1)
        self.assertFalse(sc_items[0]["full_text_allowed"])
        self.assertIsNone(sc_items[0]["student_name"])
        self.assertIsNone(sc_items[0]["teacher_name"])
        self.assertIsNone(sc_items[0]["abstract"])
        for private in ("review_comment", "student_no", "student_id", "teacher_id", "file_id",
                        "plagiarism_rate", "final_score", "nomination_reason"):
            self.assertNotIn(private, sc_items[0])
        self.assertEqual(self._page("优秀生甲")["total"], 0)
        self.assertEqual(self._page("RAG")["total"], 0)

        r_dl_deny = self.client.get(f"/api/v1/excellence/showcase/{nom_id}/file")
        self.assertEqual(r_dl_deny.status_code, 403)

        # 7. 学生授权 FULL_TEXT 后, 展馆开放全文下载
        db = self.SessionLocal()
        try:
            db.add(ArchiveConsent(
                package_id=self.pkg_id, student_user_id=self.u_s1_id,
                visibility="FULL_TEXT", consented_at=datetime.now(),
            ))
            db.commit()
        finally:
            db.close()

        r_sc2 = self.client.get("/api/v1/excellence/showcase")
        self.assertTrue(r_sc2.json()["data"][0]["full_text_allowed"])
        r_dl_ok = self.client.get(f"/api/v1/excellence/showcase/{nom_id}/file")
        self.assertEqual(r_dl_ok.status_code, 200)
        self.assertEqual(r_dl_ok.content, b"PDF-THESIS-CONTENT")
        self.assertEqual(self._page("优秀生甲")["total"], 1)
        self.assertNotIn("student_no", self._page("优秀生甲")["items"][0])

        with self.SessionLocal() as db:
            grant = db.scalar(select(ArchiveConsent))
            grant.revoked_at = datetime.now()
            db.add(ArchiveConsent(package_id=self.pkg_id, student_user_id=self.u_s1_id, visibility="METADATA",
                                  consented_at=datetime.now()))
            db.commit()
        self.assertEqual(self._page("优秀生甲")["total"], 0)
        row = self._page("RAG")["items"][0]
        self.assertIsNone(row["student_name"])
        self.assertIsNone(row["public_file_name"])
        self.assertTrue(row["abstract"])
        self.assertEqual(self.client.get(f"/api/v1/excellence/showcase/{nom_id}/file").status_code, 403)
        with self.SessionLocal() as db:
            grant = db.scalar(select(ArchiveConsent).where(ArchiveConsent.revoked_at.is_(None)))
            grant.revoked_at = datetime.now()
            db.commit()
        self.assertEqual(self._page("RAG")["total"], 0)
        self.assertFalse(self._page("多智能体")["items"][0]["full_text_allowed"])

    def test_targeted_candidate_and_review_survive_rejection_resubmission_and_stale_tabs(self):
        self.current_user = self.t1
        choices = "/api/v1/excellence/eligible"
        target = {"cycle_id": self.c1_id, "page": 1, "page_size": 1}
        limited = self.client.get(choices, params={**target, "cycle_id": self.c2_id}).json()["data"]
        self.assertEqual(limited["total"], 1)
        self.assertIn("超过", limited["items"][0]["blocker"])
        first = self.client.get(choices, params=target).json()["data"]["items"][0]
        req = {"cycle_id": self.c1_id, "expected_version": first["version_key"], "nomination_reason": "量化验证学生申请流程"}
        create = "/api/v1/excellence/nominate"
        submitted = self.client.post(create, json=req).json()["data"]
        self.assertEqual(self.client.post(create, json=req).status_code, 409)
        self.current_user = self.admin
        root = "/api/v1/admin/excellence"
        review = f"{root}/{submitted['id']}"
        filtered = self.client.get(root, params={"page": 1, "record_id": submitted["id"]}).json()["data"]
        self.assertEqual(filtered["total"], 1)
        previous = {"expected_version": filtered["items"][0]["version_key"]}
        feedback = {"comment": "需补充实测结果"}
        self.assertEqual(self.client.post(review + "/reject", json={**previous, **feedback}).status_code, 200)
        self.assertEqual(self.client.post(review + "/approve", json={}).status_code, 409)
        self.current_user = self.t1
        now = self.client.get(choices, params=target).json()["data"]["items"][0]
        self.assertEqual(now["previous_reason"], req["nomination_reason"])
        self.assertEqual(now["review_comment"], feedback["comment"])
        revised = {**req, "nomination_reason": "补充实测前后用时变化", "expected_version": now["version_key"]}
        second = self.client.post(create, json=revised).json()["data"]
        self.assertEqual(second["id"], submitted["id"])
        self.assertIsNone(second["reviewed_at"])
        self.assertIsNone(second["review_comment"])
        self.current_user = self.admin
        self.assertEqual(self.client.post(review + "/approve", json=previous).status_code, 409)
        publish = {"expected_version": second["version_key"]}
        approved = self.client.post(review + "/approve", json=publish).json()["data"]
        self.assertEqual(approved["status"], "APPROVED")
        # 旧客户端未带版本的驳回也不能误撤销奖项。
        self.assertEqual(self.client.post(review + "/reject", json=feedback).status_code, 409)
        self.assertEqual(self._page("多智能体")["total"], 1)
        revoke = {**feedback, "action": "revoke", "expected_version": approved["version_key"]}
        self.assertEqual(self.client.post(review + "/reject", json=revoke).status_code, 200)
        self.assertEqual(self._page("多智能体")["total"], 0)

    def test_review_rechecks_rules_and_original_score_even_without_version(self):
        from app.models.system import SystemConfig

        self.current_user = self.t1
        req = {"cycle_id": self.c1_id, "nomination_reason": "以测试记录作为依据"}
        nom = self.client.post("/api/v1/excellence/nominate", json=req).json()["data"]
        self.current_user = self.admin
        approve = f"/api/v1/admin/excellence/{nom['id']}/approve"
        with self.SessionLocal() as db:
            db.add(SystemConfig(key="excellence_min_score", value="96"))
            db.commit()
        self.assertEqual(self.client.post(approve, json={}).status_code, 409)
        with self.SessionLocal() as db:
            db.scalar(select(SystemConfig).where(SystemConfig.key == "excellence_min_score")).value = "91"
            db.commit()
        self.assertEqual(self.client.post(approve, json={"expected_version": nom["version_key"]}).status_code, 409)
        with self.SessionLocal() as db:
            db.scalar(select(DefenseResult).where(DefenseResult.cycle_id == self.c1_id)).score = 93
            db.commit()
        self.assertEqual(self.client.post(approve, json={}).status_code, 409)
        self.assertEqual(self._page("多智能体")["total"], 0)

    def _page(self, keyword):
        r = self.client.get("/api/v1/excellence/showcase", params={"keyword": keyword, "page": 1, "page_size": 1})
        self.assertEqual(r.status_code, 200)
        return r.json()["data"]

    def _award(self):
        self.current_user = self.admin
        req = {"cycle_id": self.c1_id, "nomination_reason": "实测交接效率并完成验收"}
        nom_id = self.client.post("/api/v1/excellence/nominate", json=req).json()["data"]["id"]
        self.assertEqual(self.client.post(f"/api/v1/admin/excellence/{nom_id}/approve", json={}).status_code, 200)
        self.current_user = self.s3
        return nom_id

    def test_consent_does_not_allow_exporting_the_first_unrelated_file(self):
        nom_id = self._award()
        with self.SessionLocal() as db:
            db.add(ArchiveConsent(package_id=self.pkg_id, student_user_id=self.u_s1_id,
                                  visibility="FULL_TEXT", consented_at=datetime.now()))
            db.scalar(select(ArchiveFile)).file_role = "SOURCE_CODE"
            db.commit()
        work = self._page("多智能体")["items"][0]
        self.assertFalse(work["full_text_allowed"])
        self.assertIsNone(work["public_file_name"])
        path = f"/api/v1/excellence/showcase/{nom_id}/file"
        self.assertEqual(self.client.get(path).status_code, 403)
        with self.SessionLocal() as db:
            af = db.scalar(select(ArchiveFile))
            af.file_role = "THESIS"
            af.sha256 = "0" * 64
            db.commit()
        self.assertEqual(self.client.get(path).status_code, 409)
        with self.SessionLocal() as db:
            self.assertEqual(list(db.scalars(select(ArchiveDownloadLog.allowed))), [0, 0])
            db.scalar(select(SysFile)).deleted_at = datetime.now()
            db.commit()
        self.assertFalse(self._page("多智能体")["items"][0]["full_text_allowed"])
        self.assertEqual(self.client.get(path).status_code, 403)

    def test_latest_withdrawal_hides_public_award_and_old_result_from_candidates(self):
        nom_id = self._award()
        with self.SessionLocal() as db:
            now = datetime.now()
            session = DefenseSession(academic_year="2025-2026", stage="FINAL", starts_at=now,
                                     ends_at=now + timedelta(hours=1), status="FINISHED", capacity=2)
            db.add(session)
            db.flush()
            seat = DefenseAssignment(session_id=session.id, cycle_id=self.c1_id, seat_status="ATTENDED")
            db.add(seat)
            db.flush()
            db.add(DefenseResult(assignment_id=seat.id, cycle_id=self.c1_id, stage="FINAL", status="WITHDRAWN"))
            db.commit()
        self.assertEqual(self._page("多智能体")["total"], 0)
        self.assertEqual(self.client.get(f"/api/v1/excellence/showcase/{nom_id}/file").status_code, 404)
        self.current_user = self.t1
        rows = self.client.get("/api/v1/excellence/eligible").json()["data"]["items"]
        self.assertNotIn(self.c1_id, [r["cycle_id"] for r in rows])
        from app.shared.admin_queue import task_page
        with self.SessionLocal() as db:
            _, queued, total = task_page(db, "excellence", 1, 10)
            self.assertEqual(total, 1)
            self.assertEqual(queued[0].record_id, nom_id)


if __name__ == "__main__":
    unittest.main()
