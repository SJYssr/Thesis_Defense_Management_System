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

from app.ai.defense.evidence import excerpt
from app.ai.document.loader import Section, parse_document, split_by_headings
from app.ai.document.pdf_layout import read_pages
from app.ai.document.splitter import FRAGMENT_SUFFIX, search_preview, split_section_content, split_sections
from app.ai.rag.evidence import append_sources
from app.ai.rag.grounding import check_answer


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

    def test_overlap_never_turns_a_negative_into_a_positive_answer(self):
        original = "完整的结论为当前条件下没有达到验收要求。"
        content = original + "请核对。" * 8
        for metadata in ({}, {"paragraphs": [(3, content)]}):
            chunks = split_sections([Section("正文", content, metadata=metadata)], 20, 7)
            rows = []
            for chunk in chunks:
                section, text = chunk["section_title"], chunk["content"]
                body = text.removeprefix(f"[{section}] ")
                self.assertIn(body, content)
                self.assertLessEqual(len(body), 20)
                self.assertFalse(body.startswith("达到验收要求"))
                append_sources(rows, [{"content": text, "section": section}])
            answer = check_answer("是否达到验收要求？", "达到验收要求[2]。", rows)
            self.assertIn(original[:-1], answer.text)
            self.assertEqual(answer.citations["rejected"], 1)
            self.assertEqual(answer.citations["sources"][0]["quotes"], [original])

    def test_unbroken_sentences_and_table_rows_are_searchable_but_never_cited_in_parts(self):
        data = "前置条件" * 15 + "，只有同时满足才可通过，严禁提前放行。"
        cases = [Section("结论", data), Section("表格 1", "", metadata={"rows": ["条件 | 结果", data + " | 18"]})]
        for section in cases:
            parts = split_sections([section], 32, 8)
            self.assertGreater(len(parts), 1)
            self.assertIn("通过", "".join(row["content"] for row in parts))
            sources = []
            for part in parts:
                title, text = part["section_title"], part["content"]
                if title.endswith(FRAGMENT_SUFFIX):
                    self.assertEqual(excerpt(text, title), "")
                    append_sources(sources, [{"section": title, "content": text}])
                else:
                    self.assertNotIn("前置条件", text)
            self.assertFalse(sources)
        complete = "前置条件满足。"
        body = complete + "记录" * 600 + "未完成。"
        self.assertEqual(excerpt(body), complete)
        rows = []
        append_sources(rows, [{"content": search_preview(body)}])
        self.assertEqual(rows[0]["content"], complete)
        self.assertEqual(excerpt("指标 | 数据\n实验组 | " + "备注" * 500, "表格 1"), "")

    def test_whole_sentence_overlap_covers_long_sections_without_rewriting_content(self):
        text = "".join(f"第{i}项内容。" for i in range(80))
        chunks = split_sections([Section("正文", text)], 50, 18)
        self.assertLess(len(chunks), 25)
        self.assertTrue(all(c["content"] in text and len(c["content"]) <= 50 for c in chunks))
        self.assertEqual({s for c in chunks for s in c["content"].split("。")}, set(text.split("。")))
        self.assertTrue(set(chunks[0]["content"].split("。")[:-1]) & set(chunks[1]["content"].split("。")[:-1]))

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
