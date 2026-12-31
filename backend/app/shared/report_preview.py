"""上传时校验可读性并提取辅助正文。Word 和演示文稿预览直接使用鉴权原件。"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from app.core.exceptions import FileException

TEXT_LIMIT = 512 * 1024
OFFICE_BLOCK_LIMIT = 3000
_MAX_OFFICE_BYTES = 128 * 1024 * 1024


def validate_legacy_word(source: BytesIO | Path) -> None:
    """验证 Word 二进制文档和对应表流，不执行宏，也不把任意 OLE 文件当作 Word。"""
    import olefile

    try:
        with olefile.OleFileIO(source) as doc:
            with doc.openstream("WordDocument") as stream:
                header = stream.read(32)
            if len(header) < 32 or header[:2] != b"\xec\xa5":
                raise ValueError
            flags = int.from_bytes(header[10:12], "little")
            if flags & 0x8100 or not doc.exists("1Table" if flags & 0x0200 else "0Table"):
                raise ValueError
    except Exception as exc:
        raise FileException("无法读取 Word 原件，请检查文件格式并解除密码保护") from exc


def validate_office_package(source: BytesIO | Path) -> None:
    """其他材料及历史归档不一定经过报告上传校验，交给浏览器前也限制解压规模。"""
    try:
        with ZipFile(source) as archive:
            parts = archive.infolist()
            if len(parts) > 5000 or sum(p.file_size for p in parts) > _MAX_OFFICE_BYTES:
                raise FileException("文档解压后过大，请压缩文档中的图片后重试")
    except (BadZipFile, OSError, ValueError) as exc:
        raise FileException("无法读取文档，请检查文件格式和加密状态后重试") from exc


def _office_blocks(data: bytes, ext: str):
    validate_office_package(BytesIO(data))
    if ext == "docx":
        from docx import Document
        from docx.table import Table

        doc = Document(BytesIO(data))
        for block in doc.iter_inner_content():
            if isinstance(block, Table):
                for row in block.rows:
                    yield {"cells": [cell.text.strip() for cell in row.cells]}
            elif block.text.strip():
                yield {"text": block.text, "heading": (block.style.name or "").startswith(("Heading", "Title", "标题"))}
    elif ext == "pptx":
        from pptx import Presentation

        for number, slide in enumerate(Presentation(BytesIO(data)).slides, 1):
            yield {"text": f"第 {number} 页", "heading": True}
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text.strip():
                    yield {"text": shape.text}
                if shape.has_table:
                    for row in shape.table.rows:
                        yield {"cells": [cell.text for cell in row.cells]}
    elif ext == "xlsx":
        from openpyxl import load_workbook

        book = load_workbook(BytesIO(data), read_only=True, data_only=True)
        try:
            for sheet in book.worksheets:
                if sheet.sheet_state != "visible":
                    continue
                yield {"text": sheet.title, "heading": True}
                for row in sheet.iter_rows(max_row=500, max_col=50, values_only=True):
                    cells = [str(value) if value is not None else "" for value in row]
                    while cells and not cells[-1]:
                        cells.pop()
                    if cells:
                        yield {"cells": cells}
                if (sheet.max_row or 0) > 500 or (sheet.max_column or 0) > 50:
                    yield {"truncated": True}
        finally:
            book.close()
    else:
        raise FileException("当前文件格式不受支持")


def extract_office_content(data: bytes, ext: str, *, limit: int = TEXT_LIMIT,
                           block_limit: int = OFFICE_BLOCK_LIMIT) -> dict:
    lines, blocks = [], []
    remaining = limit
    truncated = False
    try:
        for item in _office_blocks(data, ext):
            if item.get("truncated"):
                truncated = True
                continue
            if len(blocks) >= block_limit:
                truncated = True
                break
            text = item["text"] if "text" in item else " | ".join(item["cells"])
            lines.append(text[:remaining])
            if len(text) > remaining:
                blocks.append({"text": text[:remaining]})
                truncated = True
                break
            blocks.append(item)
            remaining -= len(text) + 2
            if remaining <= 0:
                truncated = True
                break
    except FileException:
        raise
    except Exception as exc:
        raise FileException("无法读取文档，请检查文件格式和加密状态后重试") from exc
    return {"content": "\n\n".join(lines), "blocks": blocks, "truncated": truncated}


def report_text(data: bytes, ext: str, *, limit: int = TEXT_LIMIT) -> str:
    """正文只作辅助。扫描版 PDF 可以送审，不能用文件名拼造正文。"""
    if ext == "doc":
        validate_legacy_word(BytesIO(data))
        return ""  # 保留原件，避免把二进制片段或文件名当作可供模型引用的正文。
    if ext == "pdf":
        import fitz

        try:
            with fitz.open(stream=data, filetype="pdf") as doc:
                if not doc.is_pdf or doc.needs_pass or not doc.page_count:
                    raise ValueError
                lines = []
                remaining = limit
                for page in doc:
                    part = page.get_text("text")[:remaining]
                    lines.append(part)
                    remaining -= len(part) + 1
                    if remaining <= 0:
                        break
                return "\n".join(lines).replace("\x00", "").strip()
        except Exception as exc:
            raise FileException("无法预览 PDF，请确认内容完整且已解除密码保护") from exc
    if ext in ("txt", "md"):
        try:
            text = data.decode("utf-8-sig")
            if not text.strip() or "\x00" in text:
                raise ValueError
            return text[:limit]
        except ValueError as exc:
            raise FileException("请上传非空的 UTF-8 文本文件") from exc
    return extract_office_content(data, ext, limit=limit)["content"].replace("\x00", "").strip()
