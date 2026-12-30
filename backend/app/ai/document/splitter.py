"""按章节、段落和表格行切分。正文不满足长度上限时才打断单段。"""
import re

from app.ai.document.loader import Section

DEFAULT_CHUNK_SIZE = 700
DEFAULT_OVERLAP = 120


def split_section_content(content: str, chunk_size: int = DEFAULT_CHUNK_SIZE, overlap: int = DEFAULT_OVERLAP) -> list[str]:
    """按句子边界切分，重叠区不得造成在同一标点重复截断。"""
    if chunk_size < 1:
        raise ValueError("分块长度必须大于零")
    overlap = min(max(0, overlap), chunk_size // 2)
    content = content.strip()
    pieces = []
    start = 0
    while start < len(content):
        end = min(start + chunk_size, len(content))
        if end < len(content):
            cut = max(content.rfind(mark, start + chunk_size // 2, end) for mark in "。；\n，！？")
            if cut >= 0:
                end = cut + 1
        pieces.append(content[start:end])
        if end >= len(content):
            break
        start = end - overlap
    return pieces


def _positioned_parts(sec: Section, size: int, overlap: int):
    """保留行号和段落号。后续表格块重复首行作为列上下文，但不推断首行一定是表头。"""
    rows = sec.metadata.get("rows")
    items = sec.metadata.get("paragraphs")
    if rows is None and items is None:
        for part in split_section_content(sec.content, size, overlap):
            yield "", part
        return
    unit = "行" if rows is not None else "段"

    def location(first, last):
        numbers = f"{first}–{last}" if first != last else str(first)
        return f" · 第{numbers}{unit}"

    header = ""
    if rows is not None:
        items = [(i, row) for i, row in enumerate(rows, 1) if row.strip(" |")]
        if items and len(items[0][1]) < size // 2:
            header = items[0][1] + "\n"
    buf = ""
    start = end = 0
    for number, line in items:
        if buf and len(buf) + 1 + len(line) > size:
            yield location(start, end), buf
            buf = ""
        prefix = header if not buf and number != items[0][0] else ""
        if len(prefix) + len(line) > size:
            for part in split_section_content(line, size - len(prefix), overlap):
                yield location(number, number), prefix + part
            continue
        if not buf:
            start = number
            buf = prefix + line
        else:
            buf += "\n" + line
        end = number
    if buf:
        yield location(start, end), buf


def split_sections(sections: list[Section], chunk_size: int = DEFAULT_CHUNK_SIZE, overlap: int = DEFAULT_OVERLAP) -> list[dict]:
    """标题自带位置。短结论、数据和源码与长正文使用同样的可追溯规则。"""
    chunks: list[dict] = []
    for sec in sections:
        page = f"第{sec.page}页 · " if sec.page else ""
        for location, part in _positioned_parts(sec, chunk_size, overlap):
            if not part.strip():
                continue
            remaining = 255 - len(page) - len(location)
            name = sec.title if len(sec.title) <= remaining else "…" + sec.title[1 - remaining:]
            title = page + name + location
            prefix = f"[{title}] " if title and title != "正文" else ""
            text = f"{prefix}{part}".strip()
            chunks.append({
                "section_title": title,
                "content": text,
                "page": sec.page,
                "chunk_index": len(chunks),
                "token_count": len(re.sub(r"\s", "", text)),
            })
    return chunks
