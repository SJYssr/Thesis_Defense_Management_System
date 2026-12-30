"""按章节、段落和表格行切分。正文不满足长度上限时才打断单段。"""
import re
from collections import deque

from app.ai.document.loader import Section

DEFAULT_CHUNK_SIZE = 700
DEFAULT_OVERLAP = 120
FRAGMENT_SUFFIX = " · 非完整片段"
_BOUNDARY = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)(?=\s+[A-Z\u3400-\u9fff])")


def complete_prefix(text: str, limit: int, *, table: bool = False) -> str:
    """只在完整句子或表格行之后截短，不用残缺的条件、金额和单位作答。"""
    if len(text) <= limit:
        return text
    end = (text.rfind("\n", 0, limit) + 1 if table
           else max((m.start() for m in _BOUNDARY.finditer(text, 0, limit)), default=0))
    return text[:end].rstrip()


def search_preview(text: str) -> str:
    """兼容早期大块。仍可搜索的长句须明确标成截断，用于展示而不能取作引文。"""
    return text if len(text) <= 1200 else text[:1199] + "…"


def _shared_tail(left: str, right: str) -> int:
    """旧版从上一块的最后 120 字开始，短段或清理过空格时可能更短。"""
    width = min(DEFAULT_OVERLAP, len(left) - 1, len(right))
    if width < 16:
        return 0
    start = left.find(right[:16], len(left) - width)
    while start >= 0:
        if right.startswith(left[start:]):
            return len(left) - start
        start = left.find(right[:16], start + 1)
    return 0


def intact_body(text: str, previous: str, following: str) -> str:
    """旧索引兼容。相邻原文仅用于确定断点，不能补写或拼接当前片段的引文。"""
    shared = _shared_tail(previous, text)
    start = 0
    if shared and not _BOUNDARY.match(previous, len(previous) - shared):
        boundary = _BOUNDARY.search(text)
        if not boundary:
            return ""
        start = boundary.end()
    if _shared_tail(text, following) and not _BOUNDARY.match(text, len(text)):
        text = complete_prefix(text, len(text) - 1)
    return text[start:].strip()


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


def _index_parts(content: str, size: int, overlap: int, *, row: bool = False):
    """索引重叠区只重复完整原句。单句或单行已超长时，所有分片都仅供搜索。"""
    if size < 1:
        raise ValueError("分块长度必须大于零")
    content = content.strip()
    if len(content) <= size:
        yield "", content
        return
    overlap = min(max(0, overlap), size // 2)
    buf = deque()
    length = 0
    for sentence in ([content] if row else _BOUNDARY.split(content)):
        if not sentence:
            continue
        if buf and length + len(sentence) > size:
            yield "", "".join(buf)
            while buf and (length > overlap or length + len(sentence) > size):
                length -= len(buf.popleft())
        if len(sentence) > size:
            for part in split_section_content(sentence, size, overlap):
                yield FRAGMENT_SUFFIX, part
            continue
        buf.append(sentence)
        length += len(sentence)
    if buf:
        yield "", "".join(buf)


def _positioned_parts(sec: Section, size: int, overlap: int):
    """保留行号和段落号。后续表格块重复首行作为列上下文，但不推断首行一定是表头。"""
    rows = sec.metadata.get("rows")
    items = sec.metadata.get("paragraphs")
    if rows is None and items is None:
        yield from _index_parts(sec.content, size, overlap)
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
            for flag, part in _index_parts(line, size - len(prefix), overlap, row=rows is not None):
                yield location(number, number) + flag, prefix + part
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
