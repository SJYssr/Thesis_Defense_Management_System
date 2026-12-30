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

    def test_paragraph_and_page_settings_use_their_own_units_and_can_keep_zero(self):
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement

        doc = Document()
        page = doc.sections[0]
        page.page_width, page.page_height = Mm(210), Mm(297)
        page.header_distance, page.footer_distance, page.gutter = Mm(11), Mm(12), Mm(0)
        style = doc.styles["Normal"]
        style.font.name = "Times New Roman"
        style.paragraph_format.space_before = Pt(8)
        style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        props = style.element.get_or_add_pPr()
        props.find(qn("w:spacing")).set(qn("w:afterLines"), "50")
        first_line = OxmlElement("w:ind")
        first_line.set(qn("w:firstLineChars"), "200")
        first_line.set(qn("w:firstLine"), "320")  # 字符值优先，不能用磅值覆盖。
        props.append(first_line)
        doc.add_paragraph("第一段文字和 English 内容。")
        other = doc.add_paragraph("第二段也包含 English。")
        other.paragraph_format.first_line_indent = Pt(24)
        other.paragraph_format.space_before = Pt(0)
        other.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        doc.save(self.path)
        standard = sample(rules=[
            {"target": "body", "clause": "正文条款", "western_font": "Times New Roman", "alignment": "both",
             "indent": 2, "indent_unit": "char", "before": 0, "before_unit": "pt", "after": 0.5, "after_unit": "line"},
            {"target": "page", "clause": "页面条款", "width": 210, "height": 297,
             "header": 11, "footer": 12, "gutter": 0},
        ])
        saved = json.loads(set_layout_standard("thesis", standard, ADMIN, self.db).body)["data"]
        self.assertEqual(saved, read_standard(self.db, "thesis").model_dump(exclude_none=True))
        report = analyze_layout(self.path, standard)
        rows = {item["field"]: item for item in report["measurements"] if item["clause"]}
        for field in ("纸张宽度", "纸张高度", "页眉距边界", "页脚距边界", "装订线", "段后间距", "西文字体"):
            self.assertEqual(rows[field]["status"], "match", field)
        self.assertEqual(rows["首行缩进"]["status"], "unknown")
        self.assertEqual(rows["首行缩进"]["observed"][0]["value"], "24 磅")
        self.assertEqual(rows["首行缩进"]["observed"][1]["value"], "2 字符")
        self.assertEqual(rows["段前间距"]["status"], "mismatch")
        self.assertEqual(rows["段前间距"]["observed"][0]["locations"], ["第1段"])
        self.assertEqual(rows["对齐方式"]["observed"][0]["locations"], ["第2段"])
        self.assertEqual(rows["对齐方式"]["observed"][0]["value"], "居中")
        self.assertEqual(rows["对齐方式"]["clause"], "正文条款")

    def test_auto_spacing_is_not_a_confirmed_value_and_incomplete_units_are_invalid(self):
        doc = word()
        node = doc.paragraphs[1]._p.get_or_add_pPr().get_or_add_spacing()
        node.set(qn("w:beforeAutospacing"), "1")
        node.set(qn("w:before"), "240")
        doc.save(self.path)
        standard = sample(rules=[{"target": "body", "clause": "A", "before": 12, "before_unit": "pt"}])
        item = analyze_layout(self.path, standard)["measurements"][0]
        self.assertEqual(item["status"], "unknown")
        self.assertIsNone(item["observed"][0]["matches"])
        for values in ({"before": 0}, {"after_unit": "pt"}, {"indent": 1, "indent_unit": "line"},
                       {"alignment": "全都通过"}, {"gutter": 0}, {"western_font": "sample.org"}):
            with self.subTest(values), self.assertRaises(ValidationError):
                sample(rules=[{"target": "body", "clause": "A", **values}])

    def test_school_layout_questions_choose_only_relevant_active_paragraph_rules(self):
        from app.ai.rag.evidence import append_sources, school_sources
        from app.ai.rag.grounding import NO_STANDARD, check_answer

        standard = sample(rules=[
            {"target": "body", "clause": "正文条款", "western_font": "Arial", "font": "黑体", "size": 12,
             "alignment": "both", "indent": 2, "indent_unit": "char", "before": 6, "before_unit": "pt"},
            {"target": "page", "clause": "页面条款", "header": 10, "width": 210, "height": 297},
        ])
        set_layout_standard("thesis", standard, ADMIN, self.db)
        for subject, expected, missing, clause in [
            ("段前几磅", "6 磅", "字号", "正文条款"),
            ("西文字体", "Arial", "黑体", "正文条款"),
            ("首行缩进", "2 字符", "Arial", "正文条款"),
            ("正文对齐方式", "两端对齐", "字号", "正文条款"),
            ("纸张尺寸", "210 毫米", "页眉", "页面条款"),
            ("页眉距边界", "10 毫米", "字号", "页面条款"),
        ]:
            with self.subTest(subject):
                query = f"学校毕业论文{subject}有什么要求"
                sources = []
                append_sources(sources, school_sources(self.db, query))
                result = check_answer(query, "外部推断", sources)
                self.assertIn(expected, result.text)
                self.assertNotIn(missing, result.text)
                self.assertEqual(result.citations["sources"][0]["section"], clause)
        self.assertEqual(check_answer("论文段后间距", "自己估计", []).text, NO_STANDARD)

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

    def _opening_original(self):
        seed(self.db)
        self.db.commit()
        stage = StageEngine(OPENING_CONFIG)
        data = io.BytesIO()
        word().save(data)
        data.seek(0)
        key = stage.student_view(self.db, 1)["draft_key"]
        return upload_report(self.db, stage, STUDENT, UploadFile(filename="报告.docx", file=data), key)["file"]["file_id"]

    def test_qa_pairs_a_real_measurement_with_the_exact_rule_for_both_entrypoints(self):
        from app.ai.agent.super_agent import SuperAgentOrchestrator
        from app.ai.llm.factory import LLMFactory
        from app.ai.rag.rag_service import RAGService

        self._opening_original()
        set_layout_standard("opening", sample(), ADMIN, self.db)
        query = "我的开题报告正文字号符合学校要求吗？"
        with patch.object(LLMFactory, "get", side_effect=AssertionError("不得向模型发送原件")) as model:
            for events in (list(RAGService(self.db).answer_stream(query, 1, user_id=11)),
                           list(SuperAgentOrchestrator(self.db).stream(query, user=STUDENT, show_route=False))):
                text = "".join(e["data"] for e in events if e["event"] == "delta")
                self.assertIn("正文的字号为12 磅 [1]", text)
                self.assertIn("第5段", text)
                self.assertIn("14 磅，该处需调整 [2][1]", text)
                self.assertNotIn("标题", text)
                citations = next(e["data"] for e in events if e["event"] == "citations")
                self.assertEqual(citations["faithfulness"], "verified")
                self.assertEqual([c["source"] for c in citations["checks"]], [1, 2, 1])
                rule, measurement = citations["sources"]
                self.assertEqual(rule["section"], "第 2 条")
                self.assertEqual(measurement["document_name"], "报告.docx")
                self.assertEqual(measurement["kind"], "measurement")
                self.assertEqual(measurement["revision"], rule["revision"])
        model.assert_not_called()

    def test_qa_measurement_requires_owner_and_rechecks_presence_and_revision(self):
        from app.ai.rag.evidence import append_sources, direct_sources
        from app.ai.rag.grounding import NO_MEASUREMENT, NO_STANDARD, check_answer

        file_id = self._opening_original()
        query = "我的开题报告正文字号符合要求吗？"

        def answer(q=query, user_id=11):
            rows = []
            append_sources(rows, direct_sources(self.db, q, 1, user_id=user_id))
            return check_answer(q, "符合要求[1]。", rows)

        result = answer()
        self.assertIn("14 磅", result.text)
        self.assertIn("12 磅", result.text)
        self.assertIn(NO_STANDARD, result.text)
        self.assertNotIn("符合要求", result.text)
        self.assertEqual(result.citations["faithfulness"], "partial")
        set_layout_standard("opening", sample(), ADMIN, self.db)
        for who in (None, 12, 21, 99):
            attempt = answer(user_id=who)
            self.assertIn(NO_MEASUREMENT, attempt.text)
            self.assertNotIn("14 磅", attempt.text)
            self.assertNotIn("报告.docx", str(attempt.citations))
        for ambiguous in ("我的正文字号对吗", "我的开题和中期报告排版符合要求吗"):
            self.assertEqual(answer(ambiguous).text, NO_MEASUREMENT)
        with patch("app.modules.ai.layout_check.current_layout") as opened:
            self.assertIn("12 磅", answer("开题报告的字号有什么要求").text)
            opened.assert_not_called()
        self.assertIn("该处符合要求", answer("我的开题报告正文字体对吗").text)

        def replace_rule(path, standard):
            revised = sample(revision=standard.revision, rules=[{"target": "body", "clause": "同条", "size": 14}])
            set_layout_standard("opening", revised, ADMIN, self.db)
            return analyze_layout(path, standard)

        with patch("app.modules.ai.layout_check.analyze_layout", side_effect=replace_rule):
            fresh = answer()
            self.assertNotIn("12 磅", fresh.text)
            self.assertNotIn("需调整", fresh.text)
            self.assertEqual(fresh.citations["faithfulness"], "partial")
        self.storage.abs_path(self.db.get(SysFile, file_id).storage_path).write_bytes(b"changed")
        self.assertIn(NO_MEASUREMENT, answer().text)

    def test_chat_will_not_choose_the_latest_of_multiple_practice_uploads(self):
        from app.ai.rag.evidence import direct_sources
        from app.models.ai import AIDocument

        seed(self.db)
        for n in (1, 2):
            self.db.add(SysFile(id=n, original_name=f"{n}.docx", stored_name=str(n), storage_path=f"{n}.docx",
                                business_type="AI_PRACTICE", business_id=1, uploader_id=11))
            self.db.add(AIDocument(id=n, document_name=str(n), file_id=n, student_id=1, cycle_id=1, topic_id=1,
                                   document_type="PRACTICE_REPORT", scope="STUDENT"))
        self.db.commit()
        with patch("app.modules.ai.layout_check.check_layout") as inspect:
            self.assertEqual(direct_sources(self.db, "我的练习报告字号达标吗", 1, user_id=11), [])
            inspect.assert_not_called()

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
