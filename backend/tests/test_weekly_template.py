"""周报下载使用独立的空白指导日志，原件和历史记录均不作为数据源。"""
import unittest
from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.shared import Pt, Twips

from app.shared.doc_export import build_weekly_template_docx


class WeeklyTemplateTest(unittest.TestCase):
    def test_blank_guidance_tables(self):
        data = build_weekly_template_docx("  示例大学 & 工程学院  ")
        doc = Document(BytesIO(data))
        self.assertEqual([p.text for p in doc.paragraphs], [
            "示例大学 & 工程学院毕业设计指导日志",
            "课题名称　________________________________________",
            "学生　________　　学号　______________　　指导教师　________",
            "指导日志（一）",
            "指导日志（二）",
        ])
        self.assertEqual(doc.paragraphs[0].runs[0].font.size, Pt(19))
        self.assertEqual(len(doc.tables), 2)
        for table in doc.tables:
            self.assertEqual([c.width for c in table.columns], [Twips(1389), Twips(8022)])
            self.assertEqual([r.cells[0].text for r in table.rows], ["指导时间", "指导地点", "指导方式", "指导内容"])
            self.assertTrue(all(not r.cells[1].text.strip() for r in table.rows))
            self.assertEqual(table.rows[-1].height_rule, WD_ROW_HEIGHT_RULE.AT_LEAST)
            self.assertEqual(table.rows[-1].height, Pt(160))

    def test_separate_downloads_without_personal_metadata(self):
        build_weekly_template_docx("示例大学")
        data = build_weekly_template_docx("  ")
        doc = Document(BytesIO(data))
        self.assertEqual(doc.paragraphs[0].text, "毕业设计指导日志")
        self.assertFalse(doc.core_properties.author)
        self.assertFalse(doc.core_properties.last_modified_by)
        with ZipFile(BytesIO(data)) as archive:
            self.assertFalse(any(name.startswith(("word/comments", "word/media/", "word/embeddings/"))
                                 for name in archive.namelist()))
            self.assertFalse(any("示例大学".encode() in archive.read(name) for name in archive.namelist()))
