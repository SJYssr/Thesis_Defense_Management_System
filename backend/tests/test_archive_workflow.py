"""归档协作回归。复用真实状态机、资格查询和学生提交用例的数据。"""
from unittest.mock import patch

from sqlalchemy import select

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException
from app.models.business import GraduationMaterial, GraduationMaterialFile
from app.models.defense import ArchivePackage
from app.models.system import Notification
from app.modules.archive import router as ar
from tests.test_archive_student_submit import ADMIN, STUDENT_A, STUDENT_B, ArchiveBaseCase, body_json


class ArchiveWorkflowTest(ArchiveBaseCase):
    def eligibility(self):
        return body_json(ar.student_archive_eligibility(user=STUDENT_A, db=self.db))

    def search(self, user=ADMIN, **kwargs):
        return body_json(ar.search_packages(user=user, db=self.db, page=1, page_size=1, **kwargs))

    def test_preselect_current_approved_owned_material_only(self):
        for fid in (1, 2, 3, 5):
            self.db.add(GraduationMaterialFile(material_id=1, file_id=fid, material_type="THESIS"))
        self.db.get(GraduationMaterial, 1).plagiarism_report_file_id = 2
        self.db.commit()
        prefill = self.eligibility()["suggested"]
        self.assertEqual(prefill["title"], "毕业设计题目")
        self.assertEqual([(f["file_id"], f["file_role"]) for f in prefill["files"]], [(1, "THESIS")])
        data = body_json(ar.archive_candidates(keyword="学生甲", user=ADMIN, db=self.db, page_size=1))
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["files"], prefill["files"])
        for keyword in ("学生丙", "20230002"):
            self.assertEqual(body_json(ar.archive_candidates(keyword=keyword, user=ADMIN, db=self.db))["total"], 0)
        self.assertEqual(self.client(STUDENT_A).get("/api/v1/admin/archive-candidates").status_code, 403)
        self.submit(file_ids=(1,))
        self.assertEqual(body_json(ar.archive_candidates(user=ADMIN, db=self.db))["total"], 0)

    def test_admin_cannot_submit_another_owner_or_another_flow_or_duplicate(self):
        self.db.add(GraduationMaterialFile(material_id=3, file_id=2, material_type="THESIS"))
        self.db.commit()
        for ids, error in [([3], PermissionDeniedException), ([2], BusinessException),
                           ([4], BusinessException), ([1, 1], BusinessException)]:
            with self.assertRaises(error):
                ar.create_archive(ar.ArchiveCreate(cycle_id=1, files=[{"file_id": f} for f in ids]),
                                  user=ADMIN, db=self.db)
            self.assertEqual(self.package_count(), 0)

    def test_stale_or_incomplete_decisions_cannot_approve_a_resubmission(self):
        pid = body_json(self.submit())["id"]
        first = self.search(status="ARCHIVED", include_summary=True)
        self.assertEqual((first["total"], first["pending_total"]), (0, 1))
        self.assertEqual(self.search(keyword="丙", include_summary=True)["pending_total"], 0)
        before = self.search()["items"][0]["review_version"]
        self.assertGreater(before, 0)
        with self.assertRaises(BusinessException):
            ar.return_package(pid, ar.ArchiveReturn(comment="   "), ADMIN, self.db)
        ar.return_package(pid, ar.ArchiveReturn(comment="补充文件", expected_review=before), ADMIN, self.db)
        self.assertIsNone(self.eligibility()["suggested"])
        for args in ({"expected_review": before}, {"expected_cycle_id": 42}):
            with self.assertRaises(ConflictException):
                ar.submit_archive_package(ar.StudentArchiveSubmit(files=[{"file_id": 2}], **args), STUDENT_A, self.db)
        self.submit(file_ids=(2,))
        with self.assertRaises(ConflictException):
            ar.approve_package(pid, ar.ArchiveApprove(expected_review=before), ADMIN, self.db)
        with self.assertRaises(ConflictException):
            ar.return_package(pid, ar.ArchiveReturn(comment="过期意见", expected_review=before), ADMIN, self.db)
        for versions in ({pid: before}, {}):
            result = body_json(ar.batch_approve_packages(ar.BatchArchiveApprove(
                package_ids=[pid], expected_reviews=versions), ADMIN, self.db))
            self.assertEqual(result["failed"], 1)
        current = self.search()["items"][0]["review_version"]
        self.assertGreater(current, before)
        result = body_json(ar.batch_approve_packages(ar.BatchArchiveApprove(
            package_ids=[pid, pid, 404], expected_reviews={pid: current, 404: 1}), ADMIN, self.db))
        self.assertEqual(result["succeeded"], [pid])
        self.assertEqual(result["failed"], 1)
        with self.assertRaises(ConflictException):
            ar.revoke_package(pid, ADMIN, self.db, expected_review=current)
        self.assertEqual(self.db.get(ArchivePackage, pid).status, "ARCHIVED")
        notes = list(self.db.scalars(select(Notification).order_by(Notification.id)))
        self.assertEqual([n.user_id for n in notes], [ADMIN.id, STUDENT_A.id, ADMIN.id, STUDENT_A.id])
        self.assertTrue(all(n.business_id == pid and n.business_type == "ARCHIVE_PACKAGE" for n in notes))

    def test_notification_and_batch_errors_rollback_only_their_savepoints(self):
        with patch("app.shared.workflow_notifications.push_notification", side_effect=RuntimeError("private")):
            pid = body_json(self.submit())["id"]
        with patch.object(ar, "_recompute_progress", side_effect=RuntimeError("private")):
            result = body_json(ar.batch_approve_packages(ar.BatchArchiveApprove(package_ids=[pid]), ADMIN, self.db))
        self.assertNotIn("private", str(result))
        self.db.expire_all()
        self.assertEqual(self.db.get(ArchivePackage, pid).status, "PENDING")
        self.assertIsNone(self.db.get(ArchivePackage, pid).archived_at)
        self.assertIsNone(self.db.scalar(select(Notification)))
        ar.approve_package(pid, None, ADMIN, self.db)
        self.assertEqual(self.db.get(ArchivePackage, pid).status, "ARCHIVED")

    def test_public_search_separate_from_own_and_no_admin_versions(self):
        pid = body_json(self.submit())["id"]
        ar.approve_package(pid, None, ADMIN, self.db)
        ar.grant_consent(pid, ar.ConsentRequest(visibility="METADATA"), STUDENT_A, self.db)
        self.assertEqual(self.search(STUDENT_B, mine=True)["total"], 0)
        self.assertEqual(self.search(STUDENT_A, public_only=True)["total"], 0)
        public = self.search(STUDENT_B, public_only=True, include_summary=True)
        self.assertNotIn("pending_total", public)
        self.assertNotIn("review_version", public["items"][0])
        self.assertNotIn("student_no", public["items"][0])
        self.assertEqual(self.search(STUDENT_A, mine=True)["total"], 1)
