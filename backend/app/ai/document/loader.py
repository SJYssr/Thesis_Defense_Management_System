"""解析原件的章节、页、段落和表格，按阅读顺序建立可回查的位置。"""
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.ai.document.pdf_layout import read_pages
from app.shared.report_preview import validate_office_package


@dataclass
class Section:
    title: str
    content: str
    page: int | None = None
    metadata: dict = field(default_factory=dict)


def clean_text(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    # 纯数字可能是样本量或分数。页码只在有物理位置依据的 PDF 页边识别。
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def heading_level(text: str) -> int | None:
    if not text or "\n" in text or len(text) > 120:
        return None
    if m := re.fullmatch(r"(#{1,6})[ \t]+.+", text):
        return len(m[1])
    if text.endswith(("。", "；", "！", "？")):
        return None
    if re.fullmatch(r"(第[一二三四五六七八九十百\d]+(?:章|部分)|[一二三四五六七八九十]+、).{0,60}", text):
        return 1
    if re.fullmatch(r"第[一二三四五六七八九十百\d]+节.{0,60}", text):
        return 2
    if m := re.fullmatch(r"(\d{1,2}(?:\.\d{1,2}){0,5})[ \t]+[^\d\s].{0,79}", text):
        return m[1].count(".") + 1
    if re.fullmatch(r"摘\s*要|目\s*录|参考文献|致\s*谢|附录(?:\s*[A-Z])?|abstract", text, re.I):
        return 1
    return None


def word_heading_level(para) -> int | None:
    """优先使用 Word 大纲和自定义样式的继承关系，最后识别手输的章节编号。"""
    from docx.oxml.ns import qn

    def outline(node):
        prop = node.find(qn("w:pPr"))
        item = prop.find(qn("w:outlineLvl")) if prop is not None else None
        return item.get(qn("w:val")) if item is not None else None

    value = outline(para._p)
    style = para.style
    visited = set()
    while style is not None and style.style_id not in visited and value is None:
        if m := re.fullmatch(r"(?:heading|标题)\s*([1-9])", style.name or "", re.I):
            return int(m[1])
        visited.add(style.style_id)
        value = outline(style.element)
        style = style.base_style
    if value is not None and value.isdigit():
        return int(value) + 1 if int(value) < 9 else None
    return heading_level(para.text.strip())


def split_by_headings(text: str) -> list[tuple[str, str]]:
    result = []
    title = ""
    buf = []
    for line in text.splitlines():
        if heading_level(line.strip()):
            if buf and (body := "\n".join(buf).strip()):
                result.append((title or "前言", body))
            title = line.strip().lstrip("#").strip()
            buf.clear()
        else:
            buf.append(line)
    if buf and (body := "\n".join(buf).strip()):
        result.append((title or "正文", body))
    return result


def _table(title, rows, number, page=None) -> Section:
    return Section(f"{title} · 表格 {number}", "\n".join(rows), page, {"table": number, "rows": rows})


def parse_pdf(path: str) -> list[Section]:
    sections: list[Section] = []
    title = "正文"
    for page_no, blocks, columns in read_pages(path):
        lines = []
        tables = 0

        def flush():
            if lines:
                sections.append(Section(title, clean_text("\n".join(lines)), page_no, {"columns": columns}))
                lines.clear()

        for block in blocks:
            if block.rows:
                flush()
                tables += 1
                sections.append(_table(title, block.rows, tables, page_no))
            elif heading_level(block.text):
                flush()
                title = block.text.lstrip("#").strip()
            else:
                lines.append(block.text)
        flush()
    return sections


def parse_docx(path: str) -> list[Section]:
    from docx import Document
    from docx.table import Table

    doc = Document(path)
    sections: list[Section] = []
    headings = {}
    buf = []
    paragraph = table = 0

    def title():
        return " / ".join(headings.values()) or "正文"

    def flush():
        if buf:
            sections.append(Section(title(), "\n".join(text for _, text in buf),
                                    metadata={"paragraphs": list(buf)}))
            buf.clear()

    for block in doc.iter_inner_content():
        if isinstance(block, Table):
            flush()
            table += 1
            rows = [" | ".join(clean_text(cell.text).replace("\n", " ") for cell in row.cells) for row in block.rows]
            if any(row.strip(" |") for row in rows):
                sections.append(_table(title(), rows, table))
            continue
        paragraph += 1
        text = clean_text(block.text)
        if not text:
            continue
        if level := word_heading_level(block):
            flush()
            headings = {k: v for k, v in headings.items() if k < level}
            headings[level] = text.lstrip("#").strip()
        else:
            buf.append((paragraph, text))
    flush()
    return sections


def parse_pptx(path: str) -> list[Section]:
    from pptx import Presentation

    sections = []
    for idx, slide in enumerate(Presentation(path).slides, start=1):
        heading = slide.shapes.title
        title = (heading.text.strip() if heading is not None else "") or f"幻灯片 {idx}"
        texts = []
        table = 0
        for shape in sorted(slide.shapes, key=lambda s: (s.top or 0, s.left or 0)):
            if shape.has_table:
                if texts:
                    sections.append(Section(title, "\n".join(texts), idx))
                    texts.clear()
                table += 1
                rows = [" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells) for row in shape.table.rows]
                sections.append(_table(title, rows, table, idx))
            elif shape.has_text_frame and shape.text.strip():
                texts.append(shape.text.strip())
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            note = slide.notes_slide.notes_text_frame.text.strip()
            if note:
                texts.append(f"[备注] {note}")
        if texts:
            sections.append(Section(title, "\n".join(texts), idx))
    return sections


def parse_xlsx(path: str) -> list[Section]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    sections = []
    try:
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            rows = []
            for row in ws.iter_rows(max_row=500, max_col=min(100, ws.max_column or 100), values_only=True):
                cells = [str(c).replace("\n", " ") if c is not None else "" for c in row]
                rows.append(" | ".join(cells).rstrip(" |"))
            if any(rows):
                sections.append(_table(f"工作表 {ws.title}", rows, 1))
    finally:
        wb.close()
    return sections


def parse_txt(path: str) -> list[Section]:
    for enc in ("utf-8-sig", "utf-16", "gbk"):
        try:
            with open(path, encoding=enc) as f:
                text = f.read()
            break
        except UnicodeError:
            continue
    else:
        return []
    return [Section(title=t, content=c) for t, c in split_by_headings(clean_text(text))]


PARSERS = {
    ".pdf": parse_pdf, ".docx": parse_docx, ".pptx": parse_pptx,
    ".xlsx": parse_xlsx, ".txt": parse_txt, ".md": parse_txt,
}


def parse_document(path: str) -> list[Section]:
    ext = Path(path).suffix.lower()
    parser = PARSERS.get(ext)
    if parser is None:
        raise ValueError(f"不支持的文档格式: {ext}")
    if ext in {".docx", ".pptx", ".xlsx"}:
        validate_office_package(Path(path))
    return parser(path)
