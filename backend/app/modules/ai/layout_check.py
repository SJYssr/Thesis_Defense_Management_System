"""仅按当前业务关联解析学生可访问的原件。请求不接受文件路径或规范内容。"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.document.layout import analyze_layout
from app.ai.document.standards import SCOPES, read_standard
from app.ai.rag.practice_sources import indexable_file, material_files, practice_upload_filter
from app.core.exceptions import BusinessException, ConflictException, FileException, ResourceNotFoundException
from app.core.permissions import CurrentUser
from app.models.ai import AIDocument
from app.models.system import SysFile
from app.models.user import StudentProfile, SysUser
from app.modules.stages.catalog import REPORT_STAGES
from app.modules.stages.engine import StageEngine
from app.shared import report_files
from app.shared.cycle import get_active_cycle
from app.shared.fileperm import ensure_file_access

DOCUMENT_SCOPES = {"OPENING_REPORT": "opening", "MIDTERM_REPORT": "midterm", "FINAL_REPORT": "final",
                   "THESIS": "thesis", "PRACTICE_REPORT": "practice"}


class LayoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["opening", "midterm", "final", "thesis", "document"]
    file_id: int = Field(gt=0)
    document_id: int | None = Field(None, gt=0)

    @model_validator(mode="after")
    def check_source(self):
        if (self.source == "document") != (self.document_id is not None):
            raise ValueError("请指定当前材料或文档")
        return self


def _resolve(db: Session, body: LayoutRequest, user: CurrentUser):
    if body.source in REPORT_STAGES:
        cfg = REPORT_STAGES[body.source]
        report = StageEngine(cfg).get_report(db, user.profile_id)
        if not report or report.file_id != body.file_id:
            raise ConflictException("报告原件已更新，请刷新页面后重新核对")
        return body.source, report_files.verify_original(db, body.file_id, "STAGE_" + cfg.stage.value, report.id,
                                                         uploader_id=user.id)
    missing = ResourceNotFoundException("本期未找到这份原件，请刷新材料列表后重试")
    file = db.get(SysFile, body.file_id)
    if not file or file.deleted_at:
        raise missing
    if body.source == "document":
        doc = db.get(AIDocument, body.document_id)
        if (not doc or doc.scope != "STUDENT" or doc.student_id != user.profile_id or doc.file_id != file.id
                or doc.document_type not in DOCUMENT_SCOPES or not indexable_file(db, doc, file)):
            raise missing
        scope = DOCUMENT_SCOPES[doc.document_type]
    else:
        cycle = get_active_cycle(db, user.profile_id)
        if not cycle or not any(row.id == file.id and row.material_type == "THESIS" for row in material_files(db, cycle)):
            raise missing
        scope = "thesis"
    ensure_file_access(db, user, file)
    return scope, report_files.verify_original(db, file.id, file.business_type, file.business_id)


def check_layout(db: Session, body: LayoutRequest, user: CurrentUser):
    scope, file = _resolve(db, body, user)
    standard = read_standard(db, scope)
    try:
        result = analyze_layout(report_files.storage.abs_path(file.storage_path), standard)
    except FileException:
        raise
    except Exception as exc:
        raise FileException("无法读取排版，请检查文件是否完整、可打开且未加密") from exc
    return {"file_id": file.id, "file_name": file.original_name, "scope": SCOPES[scope], **result}


def _current_request(db: Session, scope: str, student_id: int, user_id: int):
    account = db.execute(select(SysUser.username, SysUser.real_name).join(
        StudentProfile, StudentProfile.user_id == SysUser.id,
    ).where(SysUser.id == user_id, SysUser.role == "STUDENT", SysUser.status == 1, SysUser.deleted_at.is_(None),
            StudentProfile.id == student_id, StudentProfile.deleted_at.is_(None))).one_or_none()
    cycle = get_active_cycle(db, student_id)
    if not account or not cycle:
        return None
    user = CurrentUser(user_id, account.username, account.real_name, "STUDENT", student_id)
    if scope in REPORT_STAGES:
        report = StageEngine(REPORT_STAGES[scope]).get_report(db, student_id)
        if report and report.file_id and report.topic_id == cycle.topic_id:
            return user, LayoutRequest(source=scope, file_id=report.file_id)
    elif scope == "thesis":
        for row in material_files(db, cycle):
            if row.material_type == "THESIS":
                return user, LayoutRequest(source=scope, file_id=row.id)
    elif scope == "practice":
        rows = db.execute(select(AIDocument.id, AIDocument.file_id).join(SysFile, SysFile.id == AIDocument.file_id)
                          .where(AIDocument.student_id == student_id, AIDocument.scope == "STUDENT",
                                 AIDocument.cycle_id == cycle.id, AIDocument.topic_id == cycle.topic_id,
                                 AIDocument.document_type == "PRACTICE_REPORT", practice_upload_filter(user_id, cycle.id))
                          .limit(2)).all()
        if len(rows) == 1:
            return user, LayoutRequest(source="document", file_id=rows[0].file_id, document_id=rows[0].id)
    return None


def current_layout(db: Session, scope: str, student_id: int, user_id: int):
    """问答只认本人本期唯一原件，解析后重查归属与内容，期间替换、删除或停用时放弃实测。"""
    try:
        selected = _current_request(db, scope, student_id, user_id)
        if not selected:
            return None
        user, body = selected
        digest = db.scalar(select(SysFile.sha256).where(SysFile.id == body.file_id))
        result = check_layout(db, body, user)
        # 解析期间学生可能已切换原件，或上传了第二份练习报告。
        db.expire_all()
        if _current_request(db, scope, student_id, user_id) != selected:
            return None
        _, file = _resolve(db, body, user)
        if not digest or file.sha256 != digest or file.original_name != result["file_name"]:
            return None
        return result
    except BusinessException:
        return None
