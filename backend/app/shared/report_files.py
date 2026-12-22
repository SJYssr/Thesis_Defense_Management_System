"""带业务归属的报告原件。上传调用方在同一事务中建立关联并提交。"""
from contextlib import contextmanager
from datetime import datetime
from hashlib import file_digest
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.core.exceptions import FileException
from app.models.system import SysFile
from app.shared.report_preview import report_text
from app.shared.storage import pathlib_suffix, read_upload, storage
from app.shared.upload_policy import REPORT_EXTENSIONS, ensure_daily_quota, max_upload_size_mb


def describe(file: SysFile | None) -> dict | None:
    if file is None or file.deleted_at is not None:
        return None
    return {"file_id": file.id, "original_name": file.original_name, "extension": file.extension,
            "size": file.size, "sha256": file.sha256,
            "uploaded_at": file.created_at.isoformat() if file.created_at else None}


def verify_original(db: Session, file_id: int, business_type: str, business_id: int,
                    *, uploader_id: int | None = None) -> SysFile:
    """送审、下发或确认前核对原件；损坏时仍能退回重传。"""
    record = db.get(SysFile, file_id, populate_existing=True)
    if (not record or record.deleted_at or record.business_type != business_type or record.business_id != business_id
            or (uploader_id is not None and record.uploader_id != uploader_id)):
        raise FileException("原件不存在或与当前记录不匹配，请重新上传")
    try:
        with storage.abs_path(record.storage_path).open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise FileException("原件不可用，请重新上传") from exc
    if digest != record.sha256:
        raise FileException("原件校验失败，请重新上传")
    return record


def release_draft(db: Session, file_id: int, business_type: str, business_id: int) -> None:
    """未被送审版本引用的旧草稿按孤儿文件保留期清理，仍计入当日上传量。"""
    previous = db.get(SysFile, file_id)
    if previous and previous.business_type == business_type and previous.business_id == business_id:
        previous.business_type = previous.business_id = None


@contextmanager
def store_report(db: Session, file: UploadFile, user_id: int, business_type: str):
    """先检查格式、大小、配额和可读性。调用方在退出前设置 business_id 并提交。"""
    ext = pathlib_suffix(file.filename)
    if ext not in REPORT_EXTENSIONS:
        raise FileException("支持的报告格式为 " + "、".join(sorted(REPORT_EXTENSIONS)))
    data, name, mime, size, digest = read_upload(file, max_upload_size_mb(db))
    if not size or len(name) > 255 or Path(name).name != name or "\\" in name or any(ord(c) < 32 for c in name):
        raise FileException("请上传非空文件，文件名不得包含路径或控制字符，最多 255 个字符")
    ensure_daily_quota(db, user_id, size)
    text = report_text(data, ext[1:])
    stored_name, path = storage.save(data, name)
    try:
        record = SysFile(original_name=name, stored_name=stored_name, extension=ext[1:], mime_type=mime[:128],
                         size=size, storage_path=path, storage_type="LOCAL", sha256=digest, uploader_id=user_id,
                         business_type=business_type, created_at=datetime.now())
        db.add(record)
        db.flush()
        yield record, text
    except Exception:
        db.rollback()
        storage.abs_path(path).unlink(missing_ok=True)
        raise
