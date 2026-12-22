"""开题空白模板只保留校名抬头和七个一级标题，与旧表单导出分开验证。"""
import unittest
from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt

from app.shared.doc_export import build_opening_template_docx


class OpeningTemplateTest(unittest.TestCase):
    def test_heading_only(self):
        doc = Document(BytesIO(build_opening_template_docx("  测试大学（东校区）  ")))
        self.assertEqual([p.text for p in doc.paragraphs], [
            "测试大学（东校区）毕业论文（设计）开题报告",
            "一、研究意义",
            "二、研究（设计）的目的",
            "三、文献综述（或设计资料的准备情况）",
            "四、研究思路",
            "五、研究方法",
            "六、研究内容与预期结果",
            "七、时间安排",
        ])
        self.assertFalse(doc.tables)
        self.assertFalse(doc.inline_shapes)
        self.assertEqual(doc.paragraphs[0].alignment, WD_ALIGN_PARAGRAPH.CENTER)
        self.assertEqual(doc.paragraphs[0].runs[0].font.size, Pt(18))
        for heading in doc.paragraphs[1:]:
            self.assertEqual(heading.style.name, "Heading 1")
            self.assertEqual(heading.style.next_paragraph_style.name, "Normal")
            run = heading.runs[0]
            self.assertEqual(run.font.size, Pt(14))
            self.assertEqual(run._element.rPr.rFonts.get(qn("w:eastAsia")), "黑体")

    def test_no_school_name(self):
        doc = Document(BytesIO(build_opening_template_docx("  ")))
        self.assertEqual(doc.paragraphs[0].text, "毕业论文（设计）开题报告")
