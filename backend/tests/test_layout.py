"""临时规范仅作为测试输入，生产库不预设任何学校要求。"""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import fitz
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
from fastapi import UploadFile
from pydantic import ValidationError

from app.ai.document.layout import analyze_layout
from app.ai.document.standards import Standard, read_standard
from app.core.exceptions import ConflictException, FileException, ResourceNotFoundException
from app.core.permissions import CurrentUser
from app.models.system import SysFile
from app.modules.ai.layout_check import LayoutRequest, check_layout
from app.modules.ai.router import StagePrecheckRequest, precheck_stage_report
from app.modules.opening.router import OPENING_CONFIG
from app.modules.stages.engine import StageEngine
from app.modules.stages.files import upload_report
from app.modules.sysconfig.router import get_layout_standard, set_layout_standard
from app.shared.storage import LocalStorage
from app.shared.sysconfig import SystemConfigError, update_configs
from tests.test_stage_files import STUDENT
from tests.test_stages_review import new_session, seed

ADMIN = CurrentUser(99, "testadmin", "测试管理", "ADMIN", 99)


def sample(**changes):
    body = {"source": "测试用文件", "version": "测试版", "active": True,
            "rules": [{"target": "body", "clause": "第 2 条", "font": "宋体", "size": 12, "spacing": 1.5,
                       "spacing_unit": "multiple"},
                      {"target": "h1", "clause": "第 3 条", "size": 16},
                      {"target": "page", "clause": "第 1 条", "top": 25.4},
                      {"target": "outline", "clause": "第 4 条", "continuous": True}]}
    return Standard(**{**body, **changes})


def word():
    doc = Document()
    doc.sections[0].top_margin = Mm(25.4)
    style = doc.styles["Normal"]
    style.font.size = Pt(12)
    style.element.rPr.get_or_add_rFonts().set(qn("w:eastAsia"), "SimSun")
    style.paragraph_format.line_spacing = 1.5
    doc.add_heading("研究目标", 1)
    doc.add_paragraph("通过样式指定格式。")
    doc.add_heading("跳过二级标题", 3)
    doc.add_paragraph()
    p = doc.add_paragraph("混合")
    p.add_run("字号").font.size = Pt(14)
    p.paragraph_format.line_spacing = Pt(20)
    return doc


class LayoutTest(TestCase):
    def setUp(self):
        self.db = new_session()
        self.addCleanup(self.db.close)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "原件.docx"
        self.storage = LocalStorage(tmp.name)
        self.enterContext(patch("app.shared.report_files.storage", self.storage))

    def test_admin_round_trip_disable_and_stale_version(self):
        def current():
            return json.loads(get_layout_standard("thesis", ADMIN, self.db).body)["data"]

        self.assertIsNone(current())
        saved = json.loads(set_layout_standard("thesis", sample(), ADMIN, self.db).body)["data"]
        self.assertEqual(saved, current())
        self.assertIsNone(read_standard(self.db, "opening"))
        with self.assertRaises(ConflictException):
            set_layout_standard("thesis", sample(), ADMIN, self.db)
        with self.assertRaises(SystemConfigError):
            update_configs(self.db, {"layout.thesis.source": "篡改"}, ADMIN.id)
        set_layout_standard("thesis", sample(active=False, revision=saved["revision"], rules=saved["rules"][:1]), ADMIN, self.db)
        self.assertIsNone(read_standard(self.db, "thesis"))
        self.assertFalse(current()["active"])
        self.assertEqual(len(current()["rules"]), 1)

    def test_refuse_missing_or_ambiguous_rule_sources(self):
        for fields in [{"rules": []}, {"version": " "}, {"source": "https://example.org"},
                       {"rules": [{"target": "page", "clause": "", "top": 4}]},
                       {"rules": [{"target": "h1", "clause": "a", "size": float("nan")}]},
                       {"rules": [{"target": "body", "clause": "a", "spacing": 1.5}]},
                       {"rules": [{"target": "body", "clause": "a", "top": 2}]}]:
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                sample(**fields)

    def test_inherited_overrides_and_no_unconfigured_judgment(self):
        word().save(self.path)
        unconfigured = analyze_layout(self.path)
        self.assertIsNone(unconfigured["standard"])
        self.assertTrue(unconfigured["measurements"])
        self.assertEqual({row["status"] for row in unconfigured["measurements"]}, {"measured"})
        result = analyze_layout(self.path, sample())
        checks = {(r["target"], r["field"]): r for r in result["measurements"]}
        self.assertEqual(checks["正文", "中文字体"]["status"], "match")
        self.assertEqual(checks["页面", "上边距"]["status"], "match")
        self.assertEqual(checks["正文", "行距"]["status"], "mismatch")
        self.assertEqual(checks["正文", "字号"]["observed"][0]["locations"], ["第5段"])
        self.assertEqual(checks["正文", "字号"]["clause"], "第 2 条")
        self.assertEqual(checks["标题层级", "标题连续性"]["status"], "mismatch")
        self.assertEqual(result["outline"][1]["location"], "第3段")

    def test_blank_pdf_does_not_pass_or_invent_measurements(self):
        path = self.path.with_suffix(".pdf")
        with fitz.open() as doc:
            doc.new_page()
            doc.save(path)
        result = analyze_layout(path, sample())
        self.assertEqual(result["structure"]["页数"], 1)
        self.assertEqual({m["status"] for m in result["measurements"]}, {"unknown"})
        self.assertIn("扫描件", result["notes"][0])

    def test_precheck_uses_uploaded_values_and_discards_school_change_during_inference(self):
        seed(self.db)
        self.db.commit()
        stage = StageEngine(OPENING_CONFIG)
        data = io.BytesIO()
        word().save(data)
        data.seek(0)
        key = stage.student_view(self.db, 1)["draft_key"]
        draft = upload_report(self.db, stage, STUDENT, UploadFile(filename="报告.docx", file=data), key)
        body = StagePrecheckRequest(stage="opening", file_id=draft["file"]["file_id"])
        llm = Mock()
        llm.name = "test"
        self.enterContext(patch("app.modules.ai.router._check_ai_rate"))
        self.enterContext(patch("app.ai.llm.factory.LLMFactory.get", return_value=llm))
        fake = json.dumps({"score": 87, "level": "优秀", "format_issues": ["学校要求行距77磅"],
                           "summary": "抽样400份，已经审核通过", "reviews": [{"field": "原件正文",
                           "quote": "分析样本条件", "focus": "test"}]}, ensure_ascii=False)
        llm.complete.return_value = fake
        initial = json.loads(precheck_stage_report(body, STUDENT, self.db).body)["data"]
        self.assertEqual(initial["format_issues"], [])
        self.assertIsNone(initial["score"])
        self.assertIn("尚未启用", initial["layout_note"])
        self.assertNotIn("400份", str(initial))

        standard = json.loads(set_layout_standard("opening", sample(), ADMIN, self.db).body)["data"]
        active = json.loads(precheck_stage_report(body, STUDENT, self.db).body)["data"]
        self.assertNotIn("77磅", str(active))
        self.assertTrue(any("14 磅" in item and "12 磅" in item for item in active["format_issues"]))
        self.assertTrue(any("第 2 条" in note["source"] for note in active["source_notes"]))

        def disable(**kwargs):
            set_layout_standard("opening", sample(active=False, revision=standard["revision"]), ADMIN, self.db)
            return fake

        llm.complete.side_effect = disable
        with self.assertRaises(ConflictException):
            precheck_stage_report(body, STUDENT, self.db)

    def test_current_stage_only_and_original_integrity(self):
        seed(self.db)
        self.db.commit()
        stage = StageEngine(OPENING_CONFIG)
        set_layout_standard("opening", sample(), ADMIN, self.db)

        def upload():
            data = io.BytesIO()
            word().save(data)
            data.seek(0)
            key = stage.student_view(self.db, 1)["draft_key"]
            return upload_report(self.db, stage, STUDENT, UploadFile(filename="报告.docx", file=data), key)

        draft = upload()
        body = LayoutRequest(source="opening", file_id=draft["file"]["file_id"])
        checked = check_layout(self.db, body, STUDENT)
        self.assertEqual(checked["standard"]["version"], "测试版")
        self.assertEqual(checked["file_name"], "报告.docx")
        self.assertEqual(stage.student_view(self.db, 1)["draft_key"], draft["draft_key"])
        with self.assertRaises(ResourceNotFoundException):
            check_layout(self.db, LayoutRequest(source="document", file_id=body.file_id, document_id=888), STUDENT)
        self.storage.abs_path(self.db.get(SysFile, body.file_id).storage_path).write_bytes(b"changed")
        with self.assertRaises(FileException):
            check_layout(self.db, body, STUDENT)
        upload()
        with self.assertRaises(ConflictException):
            check_layout(self.db, body, STUDENT)
