"""归档表单预填、名单筛选和审核版本。只从已核准的当前流程取候选文件。"""
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException
from app.models.business import GraduationCycle, GraduationMaterial, GraduationMaterialFile, GraduationTopic
from app.models.defense import ArchivePackage, DefenseResult
from app.models.enums import ArchiveStatus, BusinessType, MaterialType, ResultStatus
from app.models.system import ReviewRecord, SysFile
from app.models.user import StudentProfile, SysUser
from app.shared.query import paginate

_ROLES = {kind.value for kind in MaterialType}


def package_versions(db: Session, ids: list[int]) -> dict[int, int]:
    """同一个包退回、重交时沿用主键，以最新流转记录标识操作者看到的那一次。"""
    if not ids:
        return {}
    return dict(db.execute(
        select(ReviewRecord.business_id, func.max(ReviewRecord.id)).where(
            ReviewRecord.business_type == BusinessType.ARCHIVE_PACKAGE.value,
            ReviewRecord.business_id.in_(ids),
        ).group_by(ReviewRecord.business_id)
    ).all())


def verify_package(db: Session, pkg: ArchivePackage | None, expected_review: int | None) -> None:
    if expected_review is None:
        return
    current = package_versions(db, [pkg.id]).get(pkg.id, 0) if pkg else 0
    if current != expected_review:
        raise ConflictException("归档申请已更新，请核对最新文件与审核意见后再操作")


def approved_files(db: Session, cycle_ids: list[int]) -> dict[int, list[dict]]:
    """仅推荐当前流程中学生本人上传的正式材料，查重证明和练习文件不参与预填。"""
    if not cycle_ids:
        return {}
    rows = db.execute(select(GraduationCycle.id, GraduationMaterialFile.material_type, SysFile)
                      .join(GraduationMaterial, GraduationMaterial.cycle_id == GraduationCycle.id)
                      .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
                      .join(GraduationMaterialFile, GraduationMaterialFile.material_id == GraduationMaterial.id)
                      .join(SysFile, SysFile.id == GraduationMaterialFile.file_id)
                      .where(GraduationCycle.id.in_(cycle_ids), GraduationMaterial.status == "APPROVED",
                             GraduationMaterial.student_id == GraduationCycle.student_id,
                             GraduationMaterial.topic_id == GraduationCycle.topic_id,
                             SysFile.uploader_id == StudentProfile.user_id, SysFile.deleted_at.is_(None),
                             or_(GraduationMaterial.plagiarism_report_file_id.is_(None),
                                 SysFile.id != GraduationMaterial.plagiarism_report_file_id))
                      .order_by(GraduationMaterialFile.id))
    by_cycle = {}
    for cid, role, f in rows:
        by_cycle.setdefault(cid, {})[f.id] = {
            "file_id": f.id, "original_name": f.original_name, "size": f.size,
            "file_role": role if role in _ROLES else "OTHER",
        }
    return {cid: list(files.values()) for cid, files in by_cycle.items()}


def candidates(db: Session, academic_year: str | None, keyword: str | None, page: int, size: int):
    """与写入口一样按最近一条正式终期结论筛选。写入前会锁定并重新检查资格。"""
    last = select(func.max(DefenseResult.id)).where(
        DefenseResult.cycle_id == GraduationCycle.id, DefenseResult.stage == "FINAL",
    ).correlate(GraduationCycle).scalar_subquery()
    stmt = (select(GraduationCycle)
            .join(GraduationMaterial, GraduationMaterial.cycle_id == GraduationCycle.id)
            .join(DefenseResult, DefenseResult.id == last)
            .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
            .join(SysUser, SysUser.id == StudentProfile.user_id)
            .outerjoin(GraduationTopic, GraduationTopic.id == GraduationCycle.topic_id)
            .outerjoin(ArchivePackage, ArchivePackage.cycle_id == GraduationCycle.id)
            .order_by(DefenseResult.published_at.desc(), GraduationCycle.id.desc()))
    filters = [GraduationMaterial.status == "APPROVED", GraduationMaterial.student_id == GraduationCycle.student_id,
               DefenseResult.status == ResultStatus.PUBLISHED.value, DefenseResult.decision == "PASS",
               or_(ArchivePackage.id.is_(None), ArchivePackage.status == ArchiveStatus.REVOKED.value)]
    if academic_year:
        filters.append(GraduationCycle.academic_year == academic_year)
    cycles, total = paginate(db, stmt, filters=filters, page=page, size=size, keyword=keyword,
                             keyword_fields=[StudentProfile.student_no, SysUser.real_name, GraduationTopic.title])
    ids = [c.id for c in cycles]
    if not ids:
        return [], total
    profiles = {row.id: row for row in db.execute(
        select(StudentProfile.id, StudentProfile.student_no, SysUser.real_name)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(StudentProfile.id.in_([c.student_id for c in cycles]))
    )}
    titles = dict(db.execute(select(GraduationTopic.id, GraduationTopic.title).where(
        GraduationTopic.id.in_([c.topic_id for c in cycles]))).all())
    packages = {pkg.cycle_id: pkg for pkg in db.scalars(select(ArchivePackage).where(ArchivePackage.cycle_id.in_(ids)))}
    versions = package_versions(db, [pkg.id for pkg in packages.values()])
    files = approved_files(db, ids)
    return [{
        "cycle_id": c.id, "academic_year": c.academic_year, "student_no": profiles[c.student_id].student_no,
        "student_name": profiles[c.student_id].real_name, "topic_title": titles.get(c.topic_id),
        "review_version": versions.get(packages[c.id].id, 0) if c.id in packages else 0,
        "files": files.get(c.id, []),
    } for c in cycles], total
