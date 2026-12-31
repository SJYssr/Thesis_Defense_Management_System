"""File 模块: 统一文件上传/下载, 随机存储名+日期目录防路径穿越(roadmap 八十七).

下载执行对象级权限过滤(app/shared/fileperm.py): 未授权用户无法经文件 URL 下载私有论文(P3 验收).

D70: 上传补齐两项治理能力
- 单用户每日上传字节配额(配置项 max_upload_daily_mb, 默认 200MB), 超限抛 FileException(40013);
- business_type / business_id 可选业务归属(向后兼容: 不传仍可上传)。
  这两列已落库(迁移 0003, 见 models/system.py), 供孤儿文件清理判定业务归属;
  business_type 为空的记录才是清理候选, 非空(如 MATERIAL/ARCHIVE)一条都不碰,
  清理实现见 app/tasks/file_gc.py, 管理员手动入口 POST /api/v1/admin/files/gc。
"""
import base64
import logging
from datetime import datetime
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.exceptions import FileException, ResourceNotFoundException
from app.core.permissions import CurrentUser, get_current_user, require_admin
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.system import OperationLog, SysFile
from app.shared.fileperm import ensure_file_access
from app.shared.report_preview import TEXT_LIMIT, extract_office_content, validate_legacy_word, validate_office_package
from app.shared.storage import read_upload, storage
from app.shared.upload_policy import (
    UPLOAD_QUOTA_EXCEEDED,  # noqa: F401  兼容既有 from ... import 引用
    ensure_daily_quota,
    max_upload_size_mb,
    normalize_business,
    upload_policy,
    user_import_policy,
)

log = logging.getLogger("app.file")

# 前缀下沉到各路由路径: 本模块要同时承载 /files/* 与 /admin/files/gc, 而 admin 端点
# 不能挂在 /files 前缀下(那会变成 /files/admin/files/gc)。写法与 archive/task/sysconfig/
# defense 等模块一致, 既有 URL 逐字不变(smoke_test 仍打 /files/upload-policy 等)。
router = APIRouter(tags=["File"])

@router.get("/files/upload-policy")
def get_upload_policy(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """上传策略(扩展名白名单 + 单文件上限 + 日配额), 前端据此生成 accept 与上传前校验.

    单一来源: 白名单来自 shared/storage.ALLOWED_EXTENSIONS, 上限来自系统配置。
    前端不再自行维护扩展名清单, 避免"accept 里有 .mp4 但后端拒收"这类错配。
    """
    policy = upload_policy(db)
    if user.role == "ADMIN":
        policy["user_import"] = user_import_policy(policy["max_upload_size_mb"])
    return ResponseUtil.success(policy)


@router.post("/files/upload")
def upload_file(file: UploadFile,
                business_type: str | None = Form(default=None, max_length=32,
                                                 description="业务归属类型(可选, 如 TOPIC/OPENING)"),
                business_id: int | None = Form(default=None, ge=1,
                                               description="业务归属主键(可选)"),
                user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """D70: 上传带日配额与业务归属; 单文件上限由系统配置 max_upload_size_mb 控制."""
    content, original_name, mime, size, sha256 = read_upload(file, max_upload_size_mb(db))
    used = ensure_daily_quota(db, user.id, size)
    business_type, business_id = normalize_business(business_type, business_id)
    stored_name, storage_path = storage.save(content, original_name)
    try:
        record = SysFile(
            original_name=original_name, stored_name=stored_name,
            extension=original_name.rsplit(".", 1)[-1].lower() if "." in original_name else None,
            mime_type=mime, size=size, storage_type="LOCAL", storage_path=storage_path,
            sha256=sha256, uploader_id=user.id,
            business_type=business_type, business_id=business_id,
            # 显式写应用时钟: 日配额按"本地日历日"统计, 与 created_at 必须同一时钟
            # (纯 server_default 在 sqlite/UTC 下与本地 now() 差 8 小时, 00:00-08:00 区间会漏计)
            created_at=datetime.now(),
        )
        db.add(record)
        db.commit()
    except Exception:
        db.rollback()
        storage.abs_path(storage_path).unlink(missing_ok=True)
        raise
    log.info("file upload id=%s uploader=%s size=%s business_type=%s business_id=%s",
             record.id, user.id, size, business_type, business_id)
    return ResponseUtil.success({
        "id": record.id, "original_name": record.original_name, "size": record.size,
        "extension": record.extension, "url": f"/api/v1/files/{record.id}/download",
        "business_type": business_type, "business_id": business_id,
        "daily_used_bytes": used + size,
    })


def _blind_display_name(db: Session, user: CurrentUser, record: SysFile) -> str:
    """若当前用户以盲审评委身份访问毕业材料文件, 返回脱敏后的匿名文件名."""
    if user.role != "TEACHER" or user.profile_id is None:
        return record.original_name
    from sqlalchemy import select

    from app.models.business import GraduationCycle, GraduationMaterial, GraduationMaterialFile
    from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseSession
    from app.modules.defense.service import blind_masked_filename

    row = db.execute(
        select(DefenseAssignment.anonymous_code, GraduationMaterialFile.material_type, GraduationCycle.teacher_id)
        .join(GraduationMaterial, GraduationMaterial.id == GraduationMaterialFile.material_id)
        .join(GraduationCycle, GraduationCycle.id == GraduationMaterial.cycle_id)
        .join(DefenseAssignment, DefenseAssignment.cycle_id == GraduationCycle.id)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .join(DefenseExaminer, DefenseExaminer.session_id == DefenseSession.id)
        .where(
            GraduationMaterialFile.file_id == record.id,
            DefenseSession.is_blind.is_(True),
            DefenseExaminer.teacher_id == user.profile_id,
        )
        .limit(1)
    ).first()
    if row is not None and row[2] != user.profile_id:
        return blind_masked_filename(row[0], row[1], record.original_name)
    return record.original_name


@router.get("/files/{file_id}/download")
def download_file(file_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    record = db.get(SysFile, file_id)
    if record is None or record.deleted_at is not None:
        raise ResourceNotFoundException("文件不存在")
    ensure_file_access(db, user, record)
    path = storage.abs_path(record.storage_path)
    if not path.exists():
        raise ResourceNotFoundException("文件已丢失")
    return FileResponse(path, filename=_blind_display_name(db, user, record))


_IMAGE_EXTS = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
_INLINE_MEDIA = {
    **_IMAGE_EXTS,
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
_TEXT_EXTS = {
    "md", "markdown", "txt", "csv", "json", "yaml", "yml", "xml", "sql",
    "py", "ts", "tsx", "js", "jsx", "vue", "java", "c", "cpp", "h", "go", "rs", "html", "css", "sh",
}


def build_file_preview(record: SysFile, *, display_name: str | None = None,
                       inline_path: str | None = None) -> dict:
    """Word、演示文稿、PDF 和图片均由浏览器读取原件，归档沿用自己的权限范围。"""
    path = storage.abs_path(record.storage_path)
    if not path.exists():
        raise ResourceNotFoundException("文件已丢失")
    ext = (record.extension or (record.original_name.rsplit(".", 1)[-1] if "." in record.original_name else "")).lower()
    name = display_name or record.original_name
    base = {"file_id": record.id, "original_name": name, "extension": ext, "size": record.size}

    if ext in ("doc", "docx", "pptx"):
        try:
            if ext == "doc":
                validate_legacy_word(path)
            else:
                validate_office_package(path)
        except FileException:
            return {**base, "mode": "unsupported", "previewable": False, "message": "文档损坏、已加密或解压后过大，请下载原件查看"}
    if ext in _INLINE_MEDIA:
        mode = "image" if ext in _IMAGE_EXTS else ext
        return {**base, "mode": mode, "previewable": True, "inline_url": inline_path or f"/files/{record.id}/inline"}
    if ext in _TEXT_EXTS:
        raw = path.read_bytes()
        truncated = len(raw) > TEXT_LIMIT
        text = raw[:TEXT_LIMIT].decode("utf-8", errors="replace")
        mode = "markdown" if ext in ("md", "markdown") else "text"
        return {**base, "mode": mode, "previewable": True, "content": text, "truncated": truncated}
    if ext == "xlsx":
        try:
            parts = extract_office_content(path.read_bytes(), ext)
        except Exception as exc:
            log.warning("文档预览解析失败 file_id=%s: %s", record.id, type(exc).__name__)
            return {**base, "mode": "unsupported", "previewable": False, "message": "解析失败，请下载原文件查看"}
        return {**base, "mode": ext, "previewable": True, **parts}
    return {**base, "mode": "unsupported", "previewable": False, "message": "当前格式暂不支持在线预览，请下载到本地查看"}


def build_inline_response(record: SysFile) -> FileResponse:
    path = storage.abs_path(record.storage_path)
    if not path.exists():
        raise ResourceNotFoundException("文件已丢失")
    ext = (record.extension or record.original_name.rpartition(".")[2]).lower()
    return FileResponse(path, media_type=_INLINE_MEDIA.get(ext, "application/octet-stream"), headers={
        "Content-Disposition": "inline",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


_pdf_page_lock = Lock()


def pdf_page_response(record: SysFile, number: int):
    """不支持 PDF 内嵌预览的浏览器按需读取单页，每次都先走对应原件的权限校验。"""
    import fitz

    if (record.extension or record.original_name.rpartition(".")[2]).lower() != "pdf":
        raise FileException("只有 PDF 可以按页预览")
    path = storage.abs_path(record.storage_path)
    if not path.is_file():
        raise ResourceNotFoundException("文件已丢失")
    try:
        # 并排阅读时同一进程依次渲染，限制单页位图的长边，避免一次解码整篇扫描件。
        with _pdf_page_lock, fitz.open(path) as pdf:
            if not pdf.is_pdf or pdf.needs_pass or not pdf.page_count:
                raise FileException("无法读取 PDF，请检查文件或下载原件")
            if number < 1 or number > pdf.page_count:
                raise ResourceNotFoundException("指定的 PDF 页码不存在")
            page = pdf.load_page(number - 1)
            scale = min(3.0, 1800 / max(1, page.rect.width, page.rect.height))
            image = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
            data = base64.b64encode(image.tobytes("jpeg", jpg_quality=88)).decode("ascii")
            count = pdf.page_count
    except (FileException, ResourceNotFoundException):
        raise
    except Exception as exc:
        raise FileException("此页无法显示，请下载原件查看") from exc
    response = ResponseUtil.success({"page": number, "count": count, "jpeg": data})
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/files/{file_id}/preview")
def preview_file(file_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db),
                 pdf_page: Annotated[int | None, Query(ge=1)] = None):
    record = db.get(SysFile, file_id)
    if record is None or record.deleted_at is not None:
        raise ResourceNotFoundException("文件不存在")
    ensure_file_access(db, user, record)
    if pdf_page is not None:
        return pdf_page_response(record, pdf_page)
    return ResponseUtil.success(build_file_preview(record, display_name=_blind_display_name(db, user, record)))


@router.get("/files/{file_id}/inline")
def inline_file(file_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    record = db.get(SysFile, file_id)
    if record is None or record.deleted_at is not None:
        raise ResourceNotFoundException("文件不存在")
    ensure_file_access(db, user, record)
    return build_inline_response(record)


@router.post("/admin/files/gc")
def files_gc(retention_days: int = Query(7, ge=1, le=365, description="保留期(天): 早于该期限且无引用的孤儿文件才清理"),
             dry_run: bool = Query(True, description="true 只统计不删(默认), false 才删记录与物理文件"),
             user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """P9-B 孤儿文件清理(管理员手动触发), 与每日 02:30 Celery 任务共用同一实现.

    单一实现: app/tasks/file_gc.collect(db, retention_days, dry_run); 本端点只负责鉴权、
    留痕与响应包装。dry_run=true 只统计; dry_run=false 才删记录与物理文件。
    """
    from app.tasks.file_gc import collect

    data = collect(db, retention_days=retention_days, dry_run=dry_run)
    # 手动清理是写操作: 留一条 operation_log; 逐文件的留痕在 tasks/file_gc 里走 logger.info(避免刷表)
    db.add(OperationLog(user_id=user.id, username=user.username, module="FILE", action="GC",
                        detail=f"retention_days={retention_days} dry_run={dry_run} deleted={data['deleted']} failed={data['failed']}"))
    db.commit()
    message = "孤儿文件清理试运行完成" if dry_run else "孤儿文件清理完成"
    if data["failed"]:
        message = f"已清理 {data['deleted']} 条记录，{data['failed']} 个文件删除失败，已保留以供重试"
    return ResponseUtil.success(data, message=message)
