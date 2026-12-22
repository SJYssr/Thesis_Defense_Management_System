"""P1.1 测试: 阶段报告历史版本 Diff 对比与文件安全在线预览(PDF/MD/DOCX/权限隔离)."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from docx import Document
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationTopic,
    OpeningReport,
    OpeningReportVersion,
    TopicSelection,
)
from app.models.system import SysFile
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.file.router import build_file_preview, preview_file
from app.modules.opening.router import OPENING_CONFIG
from app.modules.stages.engine import StageEngine


class VersionDiffAndPreviewTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [4000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (OpeningReport, OpeningReportVersion, SysFile)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add_all([
            SysUser(id=1, username="t1", real_name="张老师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=2, username="s1", real_name="李同学", password_hash="x", role="STUDENT", status=1),
            SysUser(id=3, username="s2", real_name="王同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add(TeacherProfile(id=10, user_id=1, teacher_no="T01"))
        self.db.add_all([
            StudentProfile(id=20, user_id=2, student_no="2026301"),
            StudentProfile(id=21, user_id=3, student_no="2026302"),
        ])
        self.db.add(GraduationTopic(id=30, teacher_id=10, title="智能论文预览系统", max_students=1, status="CLOSED"))
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1))
        self.db.commit()

        self.student1 = CurrentUser(id=2, username="s1", real_name="李同学", role="STUDENT", profile_id=20)
        self.student2 = CurrentUser(id=3, username="s2", real_name="王同学", role="STUDENT", profile_id=21)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_stage_version_diff(self):
        eng = StageEngine(OPENING_CONFIG)
        rep = OpeningReport(
            id=100, student_id=20, cycle_id=40, topic_id=30, teacher_id=10,
            title="开题报告", research_background="旧背景\n公共行", research_content="初版研究内容",
            status="SUBMITTED", current_version=2,
        )
        self.db.add(rep)
        self.db.add_all([
            OpeningReportVersion(
                id=101, opening_report_id=100, version_no=1,
                content_json=json.dumps({"title": "开题报告", "research_background": "旧背景\n公共行", "research_content": "初版研究内容"}, ensure_ascii=False),
            ),
            OpeningReportVersion(
                id=102, opening_report_id=100, version_no=2,
                content_json=json.dumps({"title": "开题报告", "research_background": "新背景补充\n公共行", "research_content": "初版研究内容"}, ensure_ascii=False),
            ),
        ])
        self.db.commit()

        versions = eng.report_versions(self.db, 100)
        self.assertEqual([v["version_no"] for v in versions], [2, 1])

        diff = eng.diff_versions(self.db, 100, 1, 2)
        self.assertEqual(diff["changed_fields_count"], 1)
        bg = next(f for f in diff["fields"] if f["field"] == "research_background")
        self.assertTrue(bg["changed"])
        self.assertEqual(bg["label"], "研究背景")
        ops = {(l["op"], l["text"]) for l in bg["lines"]}
        self.assertIn(("remove", "旧背景"), ops)
        self.assertIn(("add", "新背景补充"), ops)
        self.assertIn(("equal", "公共行"), ops)

        with self.assertRaises(ResourceNotFoundException):
            eng.diff_versions(self.db, 100, 1, 9)

    def test_file_preview_formats_and_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # PDF
            pdf_path = root / "paper.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 sample")
            # Markdown
            md_path = root / "readme.md"
            md_path.write_text("# 标题\n正文内容", encoding="utf-8")
            # DOCX
            docx_path = root / "thesis.docx"
            doc = Document()
            doc.add_paragraph("毕业论文第一章：绪论")
            buf = io.BytesIO()
            doc.save(buf)
            docx_path.write_bytes(buf.getvalue())
            # ZIP (unsupported)
            zip_path = root / "code.zip"
            zip_path.write_bytes(b"PK\x03\x04")

            with mock.patch("app.modules.file.router.storage.abs_path", side_effect=lambda rel: root / rel):
                f_pdf = SysFile(id=1, original_name="paper.pdf", stored_name="paper.pdf", extension="pdf",
                                size=15, storage_path="paper.pdf", uploader_id=2)
                f_md = SysFile(id=2, original_name="readme.md", stored_name="readme.md", extension="md",
                               size=20, storage_path="readme.md", uploader_id=2)
                f_docx = SysFile(id=3, original_name="thesis.docx", stored_name="thesis.docx", extension="docx",
                                 size=100, storage_path="thesis.docx", uploader_id=2)
                f_zip = SysFile(id=4, original_name="code.zip", stored_name="code.zip", extension="zip",
                                size=4, storage_path="code.zip", uploader_id=2)
                self.db.add_all([f_pdf, f_md, f_docx, f_zip])
                self.db.commit()

                p_pdf = build_file_preview(f_pdf)
                self.assertEqual(p_pdf["mode"], "pdf")
                self.assertTrue(p_pdf["previewable"])

                p_md = build_file_preview(f_md)
                self.assertEqual(p_md["mode"], "markdown")
                self.assertIn("正文内容", p_md["content"])

                p_docx = build_file_preview(f_docx)
                self.assertEqual(p_docx["mode"], "docx")
                self.assertNotIn("content", p_docx)
                self.assertEqual(p_docx["inline_url"], "/files/3/inline")
                archive = build_file_preview(f_docx, inline_path="/archive-files/3/inline")
                self.assertEqual(archive["inline_url"], "/archive-files/3/inline")

                p_zip = build_file_preview(f_zip)
                self.assertEqual(p_zip["mode"], "unsupported")
                self.assertFalse(p_zip["previewable"])

                # 本人可预览，他人学生越权被拒
                ok_resp = json.loads(preview_file(2, user=self.student1, db=self.db).body)
                self.assertEqual(ok_resp["code"], 0)
                with self.assertRaises(PermissionDeniedException):
                    preview_file(2, user=self.student2, db=self.db)


if __name__ == "__main__":
    unittest.main()
