"""毕业材料两份全文的归属、原件保留、换件和权限。"""
import io
import json
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import BackgroundTasks, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import CurrentUser
from app.models.ai import AIDocument
from app.models.business import GraduationMaterialFile, GraduationMaterialVersion
from app.models.system import SysFile
from app.modules.material import router
from app.shared.cycle import ensure_cycle
from app.shared.fileperm import ensure_file_access
from app.shared.storage import LocalStorage
from app.tasks.file_gc import referenced_exists
from tests.test_material_version import STUDENT, TEACHER, new_engine, seed

OTHER_ADVISER = CurrentUser(3, "t002", "导师乙", "TEACHER", 2)
OTHER_STUDENT = CurrentUser(4, "s002", "学生乙", "STUDENT", 2)


def data(response):
    return json.loads(response.body)["data"]


class MaterialComparisonTest(unittest.TestCase):
    def setUp(self):
        engine = new_engine()
        self.addCleanup(engine.dispose)
        self.db = self.enterContext(Session(engine))
        seed(self.db)
        self.db.commit()
        storage = LocalStorage(self.enterContext(TemporaryDirectory()))
        for module in ("app.shared.report_files", "app.modules.material.router"):
            self.enterContext(patch(f"{module}.storage", storage))
        self.storage = storage

    def upload(self, text, kind="THESIS", name="同名.txt"):
        return data(router.upload_material_file(
            file=UploadFile(filename=name, file=io.BytesIO(text.encode())), material_type=kind,
            business_type="MATERIAL", business_id=None, user=STUDENT, db=self.db,
            expected_cycle_id=1, background_tasks=BackgroundTasks(),
        ))

    def submit(self, item):
        return data(router.submit_material(STUDENT, self.db, expected_cycle_id=1, expected_submission=item["submission_key"]))

    def withdraw(self, item):
        return data(router.withdraw_material(STUDENT, self.db, expected_submission=item["submission_key"]))

    def test_replacement_preserves_submitted_original_without_readding_it_to_active_or_ai_files(self):
        first = self.submit(self.upload("第一章\n旧流程\n设置两组实验\n致谢"))
        previous = first["files"][0]
        self.withdraw(first)
        after_remove = data(router.delete_material_file(previous["id"], user=STUDENT, db=self.db))
        self.assertFalse(after_remove["files"])
        self.assertTrue(after_remove["missing_requirements"])
        older = previous["file_id"]
        self.assertTrue(self.db.scalar(select(referenced_exists()).where(SysFile.id == older)))
        draft = self.upload("第一章\n设置四组实验\n对照测试\n致谢")
        self.assertEqual(len(draft["files"]), 1)
        newer = draft["files"][0]["file_id"]
        self.assertEqual(list(self.db.scalars(select(AIDocument.file_id))), [newer])
        views = draft["comparison_groups"][0]["versions"]
        self.assertEqual([(v["version_no"], v["draft"]) for v in views], [(2, True), (1, False)])
        expected = data(router.student_material_diff(older, newer, STUDENT, self.db))
        lines = expected["fields"][0]["lines"]
        self.assertEqual([line["op"] for line in lines], ["equal", "remove", "modify", "add", "equal"])
        self.assertEqual([lines[0]["text"], lines[-1]["text"]], ["第一章", "致谢"])
        self.assertEqual([lines[2]["before"], lines[2]["text"]], ["设置两组实验", "设置四组实验"])
        with self.assertRaises(ResourceNotFoundException):
            router.teacher_material_diff(first["id"], older, newer, TEACHER, self.db)
        sent = self.submit(draft)
        reviewed = data(router.teacher_material_detail(sent["id"], TEACHER, self.db))
        self.assertEqual(len(reviewed["files"]), 1)
        self.assertEqual(reviewed["comparison_groups"], sent["comparison_groups"])
        self.assertEqual(data(router.teacher_material_diff(sent["id"], older, newer, TEACHER, self.db)), expected)
        old_file = self.db.get(SysFile, older)
        for authorized in [STUDENT, TEACHER]:
            ensure_file_access(self.db, authorized, old_file)
        for unrelated in [OTHER_ADVISER, OTHER_STUDENT]:
            with self.assertRaises(PermissionDeniedException):
                ensure_file_access(self.db, unrelated, old_file)
        with self.assertRaises(ResourceNotFoundException):
            router.teacher_material_diff(sent["id"], older, newer, OTHER_ADVISER, self.db)
        with self.assertRaises(ResourceNotFoundException):
            router.student_material_diff(older, newer, OTHER_STUDENT, self.db)
        reissued = self.submit(self.withdraw(sent))
        self.assertEqual(reissued["comparison_groups"], sent["comparison_groups"])
        self.assertEqual(self.db.scalar(select(func.count()).select_from(GraduationMaterialVersion)), 2)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(GraduationMaterialFile)), 1)
        ensure_cycle(self.db, 1, topic_id=1, teacher_id=1, academic_year="2027-2028")
        self.db.commit()
        with self.assertRaises(ResourceNotFoundException):
            router.student_material_diff(older, newer, STUDENT, self.db)

    def test_same_student_multiple_drafts_do_not_cross_categories_or_become_teacher_history(self):
        first = self.upload("第一版")
        second = self.upload("第二版")
        combined = self.upload("说明文档", "MANUAL")
        left, right, manual = [f["file_id"] for f in combined["files"]]
        actual = data(router.student_material_diff(left, right, STUDENT, self.db))
        self.assertEqual(actual["fields"][0]["lines"][0]["op"], "modify")
        with patch("app.modules.material.versions.comparison_text") as read:
            for a, b in [(right, manual), (right, right), (right, left), (left, 12345)]:
                with self.assertRaises(BusinessException):
                    router.student_material_diff(a, b, STUDENT, self.db)
            with self.assertRaises(ResourceNotFoundException):
                router.teacher_material_diff(first["id"], left, right, TEACHER, self.db)
            read.assert_not_called()
        self.assertEqual(data(router.teacher_material_detail(first["id"], TEACHER, self.db))["comparison_groups"], [])
        router.delete_material_file(second["files"][0]["id"], STUDENT, self.db)
        with self.assertRaises(ResourceNotFoundException):
            router.student_material_diff(left, right, STUDENT, self.db)
        self.assertEqual(self.db.query(GraduationMaterialVersion).count(), 0)

    def test_failed_submission_is_atomic_and_unreadable_original_does_not_become_a_deletion(self):
        self.upload("旧版正文")
        draft = self.upload("新版正文")
        with patch.object(router, "push_notification", side_effect=RuntimeError("模拟失败")):
            with self.assertRaises(RuntimeError):
                self.submit(draft)
        self.db.rollback()
        self.assertEqual(self.db.query(GraduationMaterialVersion).count(), 0)
        sent = self.submit(draft)
        a, b = [f["file_id"] for f in sent["files"]]
        self.storage.abs_path(self.db.get(SysFile, a).storage_path).write_bytes(b"wrong")
        result = data(router.teacher_material_diff(sent["id"], a, b, TEACHER, self.db))
        self.assertIn("无法核对", result["warning"])
        self.assertEqual(result["changed_fields_count"], 0)
        self.db.get(SysFile, b).uploader_id = OTHER_STUDENT.id
        self.db.flush()
        with self.assertRaises(ResourceNotFoundException):
            router.teacher_material_diff(sent["id"], a, b, TEACHER, self.db)
