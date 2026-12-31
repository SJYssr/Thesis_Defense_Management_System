"""毕业材料按同一学生、同一流程、同一材料类别对照首次送审的原件。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ResourceNotFoundException
from app.models.business import GraduationMaterial, GraduationMaterialFile, GraduationMaterialVersion
from app.models.system import SysFile
from app.models.user import StudentProfile
from app.shared.report_files import comparison_text, describe
from app.shared.upload_policy import REPORT_EXTENSIONS
from app.shared.version_diff import compare_fields

MATERIAL_TYPE_CN = {
    "THESIS": "毕业论文", "DESIGN": "毕业设计", "SOURCE_CODE": "源代码",
    "MANUAL": "说明文档", "VIDEO": "演示视频", "OTHER": "其他",
}


@dataclass(frozen=True)
class Document:
    kind: str
    file: SysFile
    submitted_at: datetime | None


def _documents(db: Session, material: GraduationMaterial, *, include_current: bool) -> dict[int, Document]:
    """只从该材料实际关联、上传者一致的文档取数，绝不凭文件名或业务标签推定归属。"""
    result = {}
    for link in ([GraduationMaterialVersion, GraduationMaterialFile] if include_current else [GraduationMaterialVersion]):
        rows = db.execute(
            select(link, SysFile).join(SysFile, SysFile.id == link.file_id)
            .join(StudentProfile, StudentProfile.user_id == SysFile.uploader_id)
            .where(link.material_id == material.id, StudentProfile.id == material.student_id,
                   SysFile.deleted_at.is_(None), SysFile.extension.in_([ext[1:] for ext in REPORT_EXTENSIONS]))
        )
        for entry, file in rows:
            if file.id not in result:
                sent = entry.submitted_at if isinstance(entry, GraduationMaterialVersion) else None
                result[file.id] = Document(entry.material_type, file, sent)
    return result


def remember_submission(db: Session, material: GraduationMaterial) -> None:
    """父记录已加锁。重交未更换的文件不重复计版，撤回与退回也不会抹去送审过的原件。"""
    for doc in _documents(db, material, include_current=True).values():
        if doc.submitted_at is None:
            db.add(GraduationMaterialVersion(
                material_id=material.id, file_id=doc.file.id, material_type=doc.kind, submitted_at=material.submitted_at,
            ))
    db.flush()


def comparison_groups(db: Session, material: GraduationMaterial, *, student: bool) -> list[dict]:
    groups: dict[str, list] = {}
    documents = _documents(db, material, include_current=student)
    for file_id in sorted(documents):
        doc = documents[file_id]
        items = groups.setdefault(doc.kind, [])
        items.append({
            "version_no": len(items) + 1, "file": describe(doc.file),
            "submitted_at": doc.submitted_at.isoformat() if doc.submitted_at else None,
            "draft": doc.submitted_at is None,
        })
    return [{"material_type": kind, "label": MATERIAL_TYPE_CN.get(kind, kind), "versions": items[::-1]}
            for kind, items in groups.items()]


def compare_documents(db: Session, material: GraduationMaterial, from_file_id: int, to_file_id: int, *,
                      student: bool) -> dict:
    """按不可变文件 ID 核对所选两版。先查齐授权关系，后读取原件。"""
    docs = _documents(db, material, include_current=student)
    old, new = docs.get(from_file_id), docs.get(to_file_id)
    if not old or not new or old.kind != new.kind:
        raise ResourceNotFoundException("所选材料版本不可用，请刷新后重新选择")
    if from_file_id >= to_file_id:
        raise BusinessException("请选择同一类材料的两个版本，按上传先后对比")
    before, first_limited = comparison_text(old.file)
    after, second_limited = comparison_text(new.file)
    return compare_fields(
        {"file_text": before, "file_name": old.file.original_name},
        {"file_text": after, "file_name": new.file.original_name},
        truncated=first_limited or second_limited,
    )
