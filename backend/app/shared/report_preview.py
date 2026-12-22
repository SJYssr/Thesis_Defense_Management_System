"""阶段报告上传前核对可读性。Office 预览只返回文本、表格和内嵌位图。"""
from __future__ import annotations

import base64
from io import BytesIO
from zipfile import ZipFile

from app.core.exceptions import FileException

TEXT_LIMIT = 512 * 1024
_MAX_OFFICE_BYTES = 128 * 1024 * 1024
_MAX_IMAGES_BYTES = 6 * 1024 * 1024


def _office_blocks(data: bytes, ext: str, *, images: bool):
    with ZipFile(BytesIO(data)) as archive:
        parts = archive.infolist()
        if len(parts) > 5000 or sum(p.file_size for p in parts) > _MAX_OFFICE_BYTES:
            raise FileException("文档解压后过大，请压缩图片或另存为 PDF 后重试")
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
            if images:
                for drawing in block._element.xpath(".//a:blip/@r:embed"):
                    part = doc.part.related_parts.get(drawing)
                    if part and part.content_type in ("image/png", "image/jpeg", "image/gif", "image/webp"):
                        yield {"image": part.blob, "mime": part.content_type}
    elif ext == "pptx":
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        for number, slide in enumerate(Presentation(BytesIO(data)).slides, 1):
            yield {"text": f"第 {number} 页", "heading": True}
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text.strip():
                    yield {"text": shape.text}
                if shape.has_table:
                    for row in shape.table.rows:
                        yield {"cells": [cell.text for cell in row.cells]}
                if images and shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    pic = shape.image
                    if pic.content_type in ("image/png", "image/jpeg", "image/gif", "image/webp"):
                        yield {"image": pic.blob, "mime": pic.content_type}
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
        raise FileException("当前文件不支持预览，请另存为 PDF 后上传")


def office_preview(data: bytes, ext: str, *, images: bool = True) -> dict:
    lines, blocks = [], []
    remaining = TEXT_LIMIT
    image_space = _MAX_IMAGES_BYTES
    truncated = False
    try:
        for item in _office_blocks(data, ext, images=images):
            if item.get("truncated"):
                truncated = True
                continue
            if len(blocks) >= 3000:
                truncated = True
                break
            if "image" in item:
                raw = item["image"]
                if len(raw) > image_space:
                    truncated = True
                    continue
                image_space -= len(raw)
                blocks.append({"image": "data:" + item["mime"] + ";base64," + base64.b64encode(raw).decode("ascii")})
                continue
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
        raise FileException("无法读取文档，请检查文件格式、加密状态或另存为 PDF 后重试") from exc
    return {"content": "\n\n".join(lines), "blocks": blocks, "truncated": truncated}


def report_text(data: bytes, ext: str) -> str:
    """正文只作辅助。扫描版 PDF 可以送审，不能用文件名拼造正文。"""
    if ext == "pdf":
        import fitz

        try:
            with fitz.open(stream=data, filetype="pdf") as doc:
                if not doc.is_pdf or doc.needs_pass or not doc.page_count:
                    raise ValueError
                lines = []
                remaining = TEXT_LIMIT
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
            return text[:TEXT_LIMIT]
        except ValueError as exc:
            raise FileException("请上传非空的 UTF-8 文本文件") from exc
    return office_preview(data, ext, images=False)["content"].replace("\x00", "").strip()
