"""按 PDF 原件的坐标恢复阅读顺序。只取内嵌文字，不加载附件、外部链接或图片。"""
import re
from collections import Counter
from dataclasses import dataclass
from math import ceil


@dataclass(slots=True)
class PdfBlock:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    fonts: tuple[tuple[str, float, bool], ...] = ()
    rows: list[str] | None = None
    margin: str = ""


def _tables(page) -> list[PdfBlock]:
    """有明确边框的表格逐行读取，复杂或无边框表格保留原文字层。"""
    paths = page.get_drawings()
    if not paths or len(paths) > 1500 or sum(len(path["items"]) for path in paths) > 5000:
        return []
    result = []
    try:
        for table in page.find_tables(strategy="lines_strict").tables:
            if table.row_count < 2 or table.col_count < 2 or table.row_count * table.col_count > 5000:
                continue
            rows = [" | ".join((cell or "").strip().replace("\n", " ") for cell in row) for row in table.extract()]
            if any(row.strip(" |") for row in rows):
                result.append(PdfBlock(*table.bbox, "\n".join(rows), rows=rows))
    except (RuntimeError, ValueError, IndexError, TypeError, AttributeError, ZeroDivisionError):
        # PyMuPDF 对部分不规则线条无法还原网格，仍然可以利用原始文字。
        return []
    return result


def _blocks(page):
    import fitz

    width, height = page.cropbox.width, page.cropbox.height
    tables = _tables(page)
    yield from tables
    data = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
    for block in data["blocks"]:
        for line in block.get("lines", []):
            x0, y0, x1, y1 = line["bbox"]
            if any(t.x0 <= (x0 + x1) / 2 <= t.x1 and t.y0 <= (y0 + y1) / 2 <= t.y1 for t in tables):
                continue
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            if not text:
                continue
            margin = "top" if y1 <= height * 0.09 else "bottom" if y0 >= height * 0.91 else ""
            if margin and re.fullmatch(r"[-—]?\s*(?:第\s*)?\d{1,4}\s*(?:页|/\s*\d{1,4})?\s*[-—]?", text) and (
                abs((x0 + x1) / 2 - width / 2) < width * 0.12 or "页" in text or text.startswith(("-", "—"))
            ):
                continue
            fonts = tuple((re.sub(r"^[A-Z]{6}\+", "", s["font"]), round(s["size"], 2), bool(re.search(r"[\u3400-\u9fff]", s["text"])))
                          for s in spans if s["text"].strip())
            yield PdfBlock(x0, y0, x1, y1, text, fonts=fonts, margin=margin)


def reading_order(blocks: list[PdfBlock], width: float) -> tuple[list[PdfBlock], int]:
    """跨栏标题和表格是分隔点。仅当两侧存在纵向重叠的多行文字时按双栏读取。"""
    middle = width / 2
    ordered: list[PdfBlock] = []
    left, right = [], []
    columns = 1

    def flush():
        nonlocal columns
        if min(len(left), len(right)) >= 2 and (
            max(left[0].y0, right[0].y0) < min(left[-1].y1, right[-1].y1)
        ):
            columns = 2
            ordered.extend(left)
            ordered.extend(right)
        else:
            ordered.extend(sorted(left + right, key=lambda b: (b.y0, b.x0)))
        left.clear()
        right.clear()

    for block in sorted(blocks, key=lambda b: (b.y0, b.x0)):
        if block.x1 <= middle:
            left.append(block)
        elif block.x0 >= middle:
            right.append(block)
        else:
            flush()
            ordered.append(block)
    flush()
    return ordered, columns


def read_pages(path: str):
    import fitz

    repeated = Counter()
    pages = []
    with fitz.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass:
            raise ValueError("无法读取 PDF")
        for page in doc:
            blocks = list(_blocks(page))
            pages.append((page.cropbox.width, blocks))
            repeated.update({(b.margin, b.text) for b in blocks if b.margin and len(b.text) <= 100})
    for page_no, (width, blocks) in enumerate(pages, 1):
        visible = [b for b in blocks if not b.margin or repeated[b.margin, b.text] < max(2, ceil(len(pages) * 0.6))]
        ordered, columns = reading_order(visible, width)
        yield page_no, ordered, columns
