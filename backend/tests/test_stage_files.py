"""阶段原件的草稿、送审、换件、历史回看、访问权限及失败保护。"""
import base64
import io
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import fitz
from docx import Document
from fastapi import UploadFile
from openpyxl import Workbook
from sqlalchemy import func, select

from app.ai.rag.practice_sources import approved_report_files
from app.core.exceptions import (
    BusinessException,
    ConflictException,
    FileException,
    PermissionDeniedException,
    ResourceNotFoundException,
)
from app.core.permissions import CurrentUser
from app.models.business import GraduationCycle, OpeningReport, OpeningReportVersion
from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseSession
from app.models.system import SysFile
from app.modules.ai.router import StagePrecheckRequest, precheck_stage_report
from app.modules.archive.router import _unreferenced_condition
from app.modules.file.router import build_file_preview, build_inline_response, preview_file
from app.modules.opening.router import OPENING_CONFIG
from app.modules.stages.engine import StageEngine
from app.modules.stages.files import upload_report
from app.shared.fileperm import ensure_file_access
from app.shared.storage import LocalStorage
from app.shared.upload_policy import normalize_business
from app.tasks.file_gc import referenced_exists
from tests.test_stages_review import DRAFT_PAYLOAD, new_session, seed

STUDENT = CurrentUser(11, "s1", "学生甲", "STUDENT", 1)
OTHER = CurrentUser(12, "s2", "学生乙", "STUDENT", 2)
TEACHER = CurrentUser(21, "t1", "导师", "TEACHER", 1)
MEMBER = CurrentUser(22, "t2", "教师", "TEACHER", 2)


class StageFilesTest(unittest.TestCase):
    def setUp(self):
        self.db = new_session()
        self.addCleanup(self.db.close)
        seed(self.db)
        self.db.commit()
        self.stage = StageEngine(OPENING_CONFIG)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = LocalStorage(tmp.name)
        for module in ("app.shared.report_files", "app.modules.file.router"):
            self.enterContext(patch(f"{module}.storage", self.storage))

    def upload(self, data=b"first draft", name="开题报告.txt", key=None):
        key = key or self.stage.student_view(self.db, 1)["draft_key"]
        return upload_report(self.db, self.stage, STUDENT,
                             UploadFile(filename=name, file=io.BytesIO(data)), key)

    def submit(self, draft):
        return self.stage.student_submit(self.db, 1, STUDENT.id, expected_draft=draft["draft_key"], require_file=True)

    def test_invalid_files_and_quota_do_not_create_rows(self):
        for data, name in ((b"", "empty.txt"), (b"wrong", "bad.docx"), (b"not pdf", "a.pdf"),
                           (b"abc", "a.exe"), (b"\x00", "a.txt"), (b"zip", "a.zip"), (b"abc", "../a.md")):
            with self.subTest(name=name), self.assertRaises(FileException):
                self.upload(data, name)
        with patch("app.shared.report_files.ensure_daily_quota", side_effect=FileException("超限")):
            with self.assertRaises(FileException):
                self.upload()
        with patch("app.shared.report_files.max_upload_size_mb", return_value=1):
            with self.assertRaises(FileException):
                self.upload(b"x" * (1024 * 1024 + 1))
        self.assertIsNone(self.stage.get_report(self.db, 1))
        self.assertEqual(list(self.storage.base_dir.rglob("*")), [])
        with self.assertRaises(FileException):
            normalize_business("STAGE_OPENING", 1)

    def test_same_name_stale_writes_rejected_and_old_unsubmitted_file_released(self):
        key = self.stage.student_view(self.db, 1)["draft_key"]
        first = self.upload()
        with self.assertRaises(ConflictException):
            self.upload(key=key)
        self.db.rollback()
        second = self.upload(b"changed")
        self.assertNotEqual(first["draft_key"], second["draft_key"])
        with self.assertRaises(ConflictException):
            self.submit(first)
        self.db.rollback()
        self.assertIsNone(self.db.get(SysFile, first["file"]["file_id"]).business_type)
        self.assertEqual(list(self.db.scalars(select(SysFile.id).where(referenced_exists()))),
                         [second["file"]["file_id"]])
        with self.assertRaises(ConflictException):
            self.stage.student_submit(self.db, 1, STUDENT.id)
        self.db.rollback()
        with self.assertRaises(ConflictException):
            self.stage.student_save(self.db, 1, DRAFT_PAYLOAD)
        self.assertEqual(self.stage.student_view(self.db, 1)["file"], second["file"])

    def test_two_unsent_drafts_compare_only_for_student_until_first_submission(self):
        first = self.upload("开头\n旧段落\n设两组实验\n结尾".encode())
        self.assertIsNone(first["previous_draft"])
        second = self.upload("开头\n设四组实验\n新增段落\n结尾".encode())
        self.db.expire_all()
        reloaded = self.stage.student_view(self.db, 1)
        self.assertEqual(reloaded["previous_draft"], first["file"])
        self.assertEqual(reloaded["current_version"], 0)
        self.assertEqual(self.stage.student_versions(self.db, 1), [])
        result = self.stage.student_draft_diff(self.db, 1, second["draft_key"])
        body = result["fields"][0]["lines"]
        self.assertEqual([row["op"] for row in body], ["equal", "remove", "modify", "add", "equal"])
        self.assertEqual((body[2]["before"], body[2]["text"]), ("设两组实验", "设四组实验"))
        with self.assertRaises(ConflictException):
            self.stage.student_draft_diff(self.db, 1, first["draft_key"])
        with self.assertRaises(ConflictException):
            self.stage.student_draft_diff(self.db, OTHER.profile_id, second["draft_key"])
        for version in (first, second):
            with self.assertRaises(PermissionDeniedException):
                ensure_file_access(self.db, TEACHER, self.db.get(SysFile, version["file"]["file_id"]))
        third = self.upload("保留最后一版".encode())
        self.assertEqual(third["previous_draft"], second["file"])
        sent = self.submit(third)
        self.assertIsNone(sent["previous_draft"])
        self.assertEqual(len(self.stage.student_versions(self.db, 1)), 1)
        with self.assertRaises(ResourceNotFoundException):
            self.stage.student_draft_diff(self.db, 1, sent["draft_key"])
        ensure_file_access(self.db, TEACHER, self.db.get(SysFile, third["file"]["file_id"]))
        with self.assertRaises(PermissionDeniedException):
            ensure_file_access(self.db, TEACHER, self.db.get(SysFile, second["file"]["file_id"]))

    def test_previous_draft_can_expire_without_blocking_submission(self):
        from app.tasks import file_gc

        first = self.upload()
        second = self.upload(b"changed")
        old_id = first["file"]["file_id"]
        self.db.get(SysFile, old_id).created_at = datetime.now() - timedelta(days=10)
        self.db.commit()
        with patch.object(file_gc, "storage", self.storage):
            self.assertEqual(file_gc.collect(self.db, retention_days=7, dry_run=False)["deleted"], 1)
        self.assertIsNone(self.db.get(SysFile, old_id))
        self.assertIsNone(self.stage.student_view(self.db, 1)["previous_draft"])
        with self.assertRaises(ResourceNotFoundException):
            self.stage.student_draft_diff(self.db, 1, second["draft_key"])
        self.assertEqual(self.submit(second)["current_version"], 1)

    def test_commit_failure_removes_new_bytes_and_keeps_last_draft(self):
        original = self.upload()
        with patch.object(self.db, "commit", side_effect=RuntimeError("commit")):
            with self.assertRaises(RuntimeError):
                self.upload(b"second")
        self.assertEqual(self.db.scalar(select(func.count(SysFile.id))), 1)
        self.assertEqual([f.read_bytes() for f in self.storage.base_dir.rglob("*") if f.is_file()], [b"first draft"])
        self.assertEqual(self.stage.student_view(self.db, 1)["draft_key"], original["draft_key"])

    def test_withdraw_replace_and_resubmit_keeps_both_originals(self):
        v1 = self.submit(self.upload())
        with self.assertRaises(BusinessException):
            self.upload(b"locked")
        self.db.rollback()
        self.stage.student_withdraw(self.db, 1, STUDENT.id, expected_draft=v1["draft_key"])
        draft = self.upload(b"second draft")
        old_file = self.db.get(SysFile, v1["file"]["file_id"])
        new_file = self.db.get(SysFile, draft["file"]["file_id"])
        ensure_file_access(self.db, TEACHER, old_file)
        with self.assertRaises(PermissionDeniedException):
            ensure_file_access(self.db, TEACHER, new_file)
        self.assertIsNone(self.stage.review_detail(self.db, self.stage.get_for_review(self.db, v1["id"], 1))["file"])
        v2 = self.submit(draft)
        self.assertEqual([v["file"] for v in self.stage.student_versions(self.db, 1)], [v2["file"], v1["file"]])
        self.assertEqual(self.db.scalar(select(func.count(OpeningReportVersion.id))), 2)
        self.assertEqual(self.stage.diff_versions(self.db, v2["id"], 1, 2)["changed_fields_count"], 1)
        self.assertFalse(self.db.scalar(select(SysFile.id).where(_unreferenced_condition())))
        self.assertEqual(build_file_preview(old_file)["content"], "first draft")
        self.assertEqual(build_file_preview(new_file)["content"], "second draft")
        cycle = self.db.get(GraduationCycle, 1)
        self.assertEqual(approved_report_files(self.db, cycle), [])
        self.stage.review(self.db, v2["id"], 21, "TEACHER", teacher_profile_id=1, decision="approve", expected_version=2)
        self.assertEqual([row.id for row in approved_report_files(self.db, cycle)], [new_file.id])

    def test_word_changes_before_and_after_resubmission(self):
        def word(*paragraphs):
            document = Document()
            for paragraph in paragraphs:
                document.add_paragraph(paragraph)
            data = io.BytesIO()
            document.save(data)
            return self.upload(data.getvalue(), "开题报告.docx")

        v1 = self.submit(word("一、背景", "取消旧流程", "实验采用两组检索方案。", "三、进度"))
        self.stage.student_withdraw(self.db, 1, STUDENT.id, expected_draft=v1["draft_key"])
        draft = word("一、背景", "实验采用四组检索方案。", "另做语音测试", "三、进度")
        for stale in (None, v1["draft_key"]):
            with self.assertRaises(BusinessException):
                self.stage.student_diff(self.db, 1, 1, 0, expected_draft=stale, aligned=True)
        pending = self.stage.student_diff(self.db, 1, 1, 0, expected_draft=draft["draft_key"], aligned=True)
        self.assertEqual(pending["changed_fields_count"], 1)
        lines = pending["fields"][0]["lines"]
        self.assertEqual([line["op"] for line in lines], ["equal", "remove", "modify", "add", "equal"])
        self.assertEqual(lines[2]["edits"], [(4, 5, 4, 5)])
        self.assertEqual(lines[2]["before"], "实验采用两组检索方案。")
        self.assertEqual(lines[2]["text"], "实验采用四组检索方案。")
        self.assertEqual(len(self.stage.report_versions(self.db, draft["id"])), 1)
        with self.assertRaises(ResourceNotFoundException):
            self.stage.diff_versions(self.db, draft["id"], 1, 0, aligned=True)
        with self.assertRaises(ResourceNotFoundException):
            self.stage.get_for_review(self.db, draft["id"], MEMBER.profile_id)
        v2 = self.submit(draft)
        with self.assertRaises(ConflictException):
            self.stage.student_diff(self.db, 1, 1, 0, expected_draft=draft["draft_key"], aligned=True)
        with self.assertRaises(BusinessException):
            self.stage.diff_versions(self.db, v2["id"], 2, 2, aligned=True)
        reviewed = self.stage.get_for_review(self.db, v2["id"], TEACHER.profile_id)
        diff = self.stage.diff_versions(self.db, reviewed.report.id, 1, 2, aligned=True)
        self.assertEqual(diff["fields"], pending["fields"])

    def test_comparison_reads_beyond_preview_without_changing_rag_snapshot(self):
        from app.shared.report_preview import TEXT_LIMIT

        start = "同一份正文" * (TEXT_LIMIT // 5 + 1)
        v1 = self.submit(self.upload((start + "第一版末尾").encode()))
        self.stage.student_withdraw(self.db, 1, STUDENT.id, expected_draft=v1["draft_key"])
        self.submit(self.upload((start + "第二版末尾").encode()))
        self.assertEqual(len(self.stage.get_report(self.db, 1).file_text), TEXT_LIMIT)
        result = self.stage.diff_versions(self.db, v1["id"], 1, 2, aligned=True)
        self.assertFalse(result["truncated"])
        self.assertIsNone(result["warning"])
        line = result["fields"][0]["lines"][0]
        self.assertEqual(line["before"], start + "第一版末尾")
        self.assertEqual(line["text"], start + "第二版末尾")
        self.assertEqual(len(self.stage.get_report(self.db, 1).file_text), TEXT_LIMIT)

    def test_examiner_needs_assignment_and_cannot_read_blind_original(self):
        pending = self.submit(self.upload())
        file = self.db.get(SysFile, pending["file"]["file_id"])
        for user in (OTHER, MEMBER):
            with self.assertRaises(PermissionDeniedException):
                ensure_file_access(self.db, user, file)
        start = datetime(2026, 5, 1, 8)
        session = DefenseSession(id=10, academic_year="2026-2027", stage="FINAL", title="答辩", is_blind=True,
                                 starts_at=start, ends_at=start + timedelta(hours=2), status="PUBLISHED")
        self.db.add_all([session, DefenseAssignment(session_id=10, cycle_id=1, seat_status="SCHEDULED"),
                         DefenseExaminer(session_id=10, teacher_id=2)])
        self.db.flush()
        with self.assertRaises(PermissionDeniedException):
            ensure_file_access(self.db, MEMBER, file)
        with self.assertRaises(ResourceNotFoundException):
            self.stage.get_for_review(self.db, pending["id"], 2)
        session.is_blind = False
        self.db.flush()
        ensure_file_access(self.db, MEMBER, file)
        self.assertFalse(self.stage.get_for_review(self.db, pending["id"], 2).can_edit)

    def test_tampered_file_cannot_submit_or_pass_and_can_be_returned(self):
        draft = self.upload()
        file = self.db.get(SysFile, draft["file"]["file_id"])
        path = self.storage.abs_path(file.storage_path)
        path.write_bytes(b"changed on disk")
        with self.assertRaises(FileException):
            self.submit(draft)
        self.assertEqual(self.db.get(OpeningReport, draft["id"]).status, "DRAFT")
        pending = self.submit(self.upload(b"recovered"))
        self.storage.abs_path(self.db.get(SysFile, pending["file"]["file_id"]).storage_path).unlink()
        with self.assertRaises(FileException):
            self.stage.review(self.db, pending["id"], 21, "TEACHER", teacher_profile_id=1, decision="approve")
        self.stage.review(self.db, pending["id"], 21, "TEACHER", teacher_profile_id=1,
                          decision="request_revision", comment="请核对原件")
        self.assertEqual(self.stage.student_view(self.db, 1)["status"], "RESUBMIT_REQUIRED")

    def test_image_pdf_and_legacy_view_do_not_need_text_fields(self):
        self.stage.student_save(self.db, 1, DRAFT_PAYLOAD)
        with self.assertRaises(BusinessException):
            self.submit(self.stage.student_view(self.db, 1))
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.draw_rect((20, 20, 200, 220))
            draft = self.upload(pdf.tobytes(), "开题报告.PDF")
        self.assertFalse(draft["has_file_text"])
        check = StagePrecheckRequest(stage="opening", file_id=draft["file"]["file_id"], content=DRAFT_PAYLOAD)
        result = json.loads(precheck_stage_report(check, STUDENT, self.db).body)["data"]
        self.assertIn("未提取到正文", result["summary"])
        self.assertEqual(self.submit(draft)["status"], "SUBMITTED")

    def test_pdf_page_without_native_viewer_checks_each_request_and_bounds_render_size(self):
        with fitz.open() as pdf:
            pdf.new_page(width=300, height=500)
            pdf.new_page(width=2200, height=2900).draw_rect((30, 50, 800, 400))
            draft = self.upload(pdf.tobytes(), "报告.PDF")
        file_id = draft["file"]["file_id"]
        response = preview_file(file_id, STUDENT, self.db, pdf_page=2)
        page = json.loads(response.body)["data"]
        self.assertEqual((page["page"], page["count"]), (2, 2))
        self.assertIn("no-store", response.headers["cache-control"])
        bitmap = fitz.Pixmap(base64.b64decode(page["jpeg"]))
        self.assertGreater(bitmap.width, 500)
        self.assertLessEqual(bitmap.height, 1801)
        with self.assertRaises(ResourceNotFoundException):
            preview_file(file_id, STUDENT, self.db, pdf_page=3)
        for other in (TEACHER, OTHER):
            with self.assertRaises(PermissionDeniedException):
                preview_file(file_id, other, self.db, pdf_page=1)
        self.submit(draft)
        self.assertEqual(json.loads(preview_file(file_id, TEACHER, self.db, pdf_page=1).body)["data"]["page"], 1)
        with self.assertRaises(PermissionDeniedException):
            preview_file(file_id, OTHER, self.db, pdf_page=2)

    def test_page_preview_rejects_non_pdf_files(self):
        draft = self.upload()
        with self.assertRaises(FileException):
            preview_file(draft["file"]["file_id"], STUDENT, self.db, pdf_page=1)

    def test_office_preview_preserves_paragraph_and_table_order(self):
        buffer = io.BytesIO()
        doc = Document()
        doc.add_heading("开题报告", level=1)
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "研究计划"
        doc.add_paragraph("导师签字")
        doc.save(buffer)
        draft = self.upload(buffer.getvalue(), "报告.docx")
        file = self.db.get(SysFile, draft["file"]["file_id"])
        self.assertEqual(self.stage.get_report(self.db, 1).file_text, "开题报告\n\n研究计划\n\n导师签字")
        self.assertNotIn("blocks", build_file_preview(file))
        inline = build_inline_response(file)
        self.assertEqual(Path(inline.path).read_bytes(), buffer.getvalue())
        self.assertIn("wordprocessingml", inline.media_type)
        self.assertIn("no-store", inline.headers["cache-control"])

        with patch("app.shared.report_preview._MAX_OFFICE_BYTES", 16):
            self.assertFalse(build_file_preview(file)["previewable"])
        Path(inline.path).write_bytes(b"broken zip")
        self.assertFalse(build_file_preview(file)["previewable"])

    def test_legacy_word_validated_and_not_registered_as_ai_text(self):
        with self.assertRaises(FileException):
            self.upload(b"broken", "old.doc")
        header = bytearray(32)
        header[:2] = b"\xec\xa5"
        with patch("olefile.OleFileIO") as ole:
            doc = ole.return_value.__enter__.return_value
            read = doc.openstream.return_value.__enter__.return_value.read
            doc.exists.return_value = True
            header[11] = 3
            read.return_value = bytes(header)
            with self.assertRaises(FileException):
                self.upload(b"encrypted", "old.doc")
            header[11] = 2
            read.return_value = bytes(header)
            doc.exists.return_value = False
            with self.assertRaises(FileException):
                self.upload(b"missing table", "old.doc")
            doc.exists.return_value = True
            draft = self.upload(b"sample", "old.DOC")
            doc.exists.assert_called_with("1Table")
            file = self.db.get(SysFile, draft["file"]["file_id"])
            self.assertEqual(build_file_preview(file)["mode"], "doc")
        self.assertEqual(build_inline_response(file).media_type, "application/msword")
        self.assertFalse(draft["has_file_text"])
        pending = self.submit(draft)
        self.stage.review(self.db, pending["id"], 21, "TEACHER", teacher_profile_id=1, decision="approve", expected_version=1)
        self.assertEqual(approved_report_files(self.db, self.db.get(GraduationCycle, pending["cycle_id"])), [])

    def test_sheet_preview_preserves_order_and_zero(self):
        buf = io.BytesIO()
        book = Workbook()
        book.active.append(["内容", "进度"])
        book.active.append(["开题", 0])
        book.save(buf)
        draft = self.upload(buf.getvalue(), "工作表.xlsx")
        self.assertEqual(build_file_preview(self.db.get(SysFile, draft["file"]["file_id"]))["blocks"][-1]["cells"],
                         ["开题", "0"])
