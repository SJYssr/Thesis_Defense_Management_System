"""解析真实文件并核对检索时可回查的位置。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import fitz
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches

from app.ai.document.loader import Section, parse_document, split_by_headings
from app.ai.document.pdf_layout import read_pages
from app.ai.document.splitter import split_section_content, split_sections


class DocumentStructureTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "报告"

    def test_docx_order_and_exact_position(self):
        doc = Document()
        doc.add_heading("研究设计", 1)
        sub = doc.styles.add_style("学校二级题目", WD_STYLE_TYPE.PARAGRAPH)
        sub.base_style = doc.styles["Heading 2"]
        doc.add_paragraph("指标", sub)
        doc.add_paragraph("样本量")
        doc.add_paragraph("37")
        table = doc.add_table(rows=5, cols=2)
        for index, cells in enumerate(table.rows):
            cells.cells[0].text = f"实验组{index}" if index else "组别"
            cells.cells[1].text = f"{index * 11}%" if index else "命中率"
        doc.add_paragraph("以第四组为准。")
        doc.add_heading("讨论", 1)
        doc.add_paragraph("仅供参考")
        path = self.file.with_suffix(".docx")
        doc.save(path)
        sections = parse_document(str(path))
        self.assertEqual([s.title for s in sections], ["研究设计 / 指标", "研究设计 / 指标 · 表格 1", "研究设计 / 指标", "讨论"])
        chunks = split_sections(sections, 31, 5)
        self.assertIn("第3–4段", chunks[0]["section_title"])
        self.assertIn("\n37", chunks[0]["content"])
        self.assertIn("第5段", chunks[-2]["section_title"])
        self.assertIn("第7段", chunks[-1]["section_title"])  # 含标题的原始段落编号
        self.assertGreater(len(chunks[1:-2]), 1)
        for row in chunks[1:-2]:
            self.assertIn("组别 | 命中率", row["content"])
            self.assertIn("行", row["section_title"])
        self.assertIn("实验组4 | 44%", chunks[-3]["content"])

    def test_pdf_repeated_header_two_columns_and_table(self):
        path = self.file.with_suffix(".pdf")
        with fitz.open() as pdf:
            for i in (1, 2):
                page = pdf.new_page(width=600, height=800)
                page.insert_text((45, 35), "School header")
                page.insert_text((295, 780), str(i))
                page.insert_text((210, 100), "An overall heading across two columns", fontsize=14)
                for y, t in ((150, "first"), (190, "second")):
                    page.insert_text((345, y), f"right {t}")
                    page.insert_text((50, y), f"left {t}")
                for x in (65, 320, 540):
                    page.draw_line((x, 250), (x, 350))
                for y in (250, 300, 350):
                    page.draw_line((65, y), (540, y))
                for x, a, b in ((70, "group", "test"), (345, "accuracy", "87.2%")):
                    page.insert_text((x, 275), a)
                    page.insert_text((x, 330), b)
                page.insert_text((60, 445), "42")
            pdf.save(path)
        pages = list(read_pages(str(path)))
        self.assertEqual([n for _, _, n in pages], [2, 2])
        sections = parse_document(str(path))
        self.assertEqual([s.page for s in sections], [1, 1, 1, 2, 2, 2])
        self.assertEqual(sections[0].content.splitlines()[1:], ["left first", "left second", "right first", "right second"])
        self.assertEqual(sections[1].content, "group | accuracy\ntest | 87.2%")
        self.assertEqual(sections[2].content, "42")
        self.assertIn("第2页", split_sections(sections)[-1]["section_title"])

    def test_short_data_and_long_unbroken_input(self):
        self.assertEqual(split_by_headings("# 数量\n9\n2026 年数据\n## 备注\n未通过。"),
                         [("数量", "9\n2026 年数据"), ("备注", "未通过。")])
        self.assertEqual(split_sections([Section("正文", "8")])[0]["content"], "8")
        self.assertEqual(split_sections([Section("正文", "  ")]), [])
        data = "题" * 59 + "。" + "值" * 901
        parts = split_section_content(data, 120, 120)
        self.assertLess(len(parts), 20)
        self.assertTrue(all(0 < len(p) <= 120 for p in parts))
        self.assertEqual(parts[0] + "".join(p[60:] for p in parts[1:]), data)
        with self.assertRaises(ValueError):
            split_section_content(data, 0)

    def test_visible_sheets_and_slide_table(self):
        path = self.file.with_suffix(".xlsx")
        book = Workbook()
        book.active.append(["编号", "总数"])
        book.active.append([1, 0])
        sheet = book.create_sheet("内部")
        sheet.append(["不公开"])
        sheet.sheet_state = "hidden"
        book.save(path)
        sections = parse_document(str(path))
        self.assertEqual([s.content for s in sections], ["编号 | 总数\n1 | 0"])
        path = self.file.with_suffix(".pptx")
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        table = slide.shapes.add_table(1, 2, Inches(1), Inches(1), Inches(3), Inches(1)).table
        table.cell(0, 0).text = "比例"
        table.cell(0, 1).text = "86%"
        prs.save(path)
        chunk = split_sections(parse_document(str(path)))[0]
        self.assertEqual(chunk["page"], 1)
        self.assertIn("比例 | 86%", chunk["content"])
