"""归档文件访问控制(P3 验收: 未授权用户无法经 API 或文件 URL 下载私有论文).

sys_file 下载接口统一调用 ensure_file_access; 归档文件另有独立授权链路。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import PermissionDeniedException
from app.models.ai import AIDocument
from app.models.business import GraduationMaterial, GraduationMaterialFile, GraduationMaterialVersion
from app.models.defense import ArchiveConsent, DefenseAssignment, DefenseExaminer
from app.models.enums import ConsentVisibility
from app.models.system import SysFile


def _student_profile_id(db: Session, user) -> int | None:
    if user.role != "STUDENT":
        return None
    return user.profile_id


def _can_read_stage_as_examiner(db: Session, cycle_id: int | None, teacher_id: int) -> bool:
    """原件可能带有姓名和学号，不向仅有盲审席位的评委开放。"""
    from app.models.defense import DefenseSession

    return bool(cycle_id and db.scalar(select(DefenseExaminer.id)
        .join(DefenseAssignment, DefenseAssignment.session_id == DefenseExaminer.session_id)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .where(DefenseAssignment.cycle_id == cycle_id, DefenseExaminer.teacher_id == teacher_id,
               DefenseSession.is_blind.is_(False)).limit(1)))


def ensure_file_access(db: Session, user, file: SysFile) -> None:
    """对象级文件权限: 上传人/管理员/文件属主学生/指导教师/被指派评委/全文明授权."""
    if user.role == "ADMIN":
        return
    if file.business_type == "STAGE_TASK_BOOK":
        from app.models.business import TaskBook

        book = db.get(TaskBook, file.business_id) if file.business_id else None
        if book and book.file_id == file.id:
            if user.role == "TEACHER" and user.profile_id == book.teacher_id:
                return
            if user.role == "STUDENT" and user.profile_id == book.student_id and book.status in ("ISSUED", "ACKNOWLEDGED"):
                return
        raise PermissionDeniedException("任务书未下发或无权查看")
    if file.business_type == "STAGE_WEEKLY":
        from app.models.business import GuidanceRecord

        weekly = db.get(GuidanceRecord, file.business_id) if file.business_id else None
        if weekly and weekly.file_id == file.id:
            if user.role == "STUDENT" and user.profile_id == weekly.student_id:
                return
            if user.role == "TEACHER" and user.profile_id == weekly.teacher_id:
                return
        raise PermissionDeniedException("无权查看该周报")
    if file.uploader_id == user.id:
        return

    if (file.business_type or "").startswith("STAGE_"):
        # 只有实际送审过的版本才可通过审核入口读取。业务标签本身不能授予访问权。
        from app.modules.stages.catalog import REPORT_STAGES

        cfg = REPORT_STAGES.get(file.business_type.removeprefix("STAGE_").lower())
        if cfg and user.role == "TEACHER" and user.profile_id is not None:
            version = cfg.version_model
            report = db.scalar(select(cfg.model).join(version, getattr(version, cfg.version_fk) == cfg.model.id)
                               .where(cfg.model.id == file.business_id, version.file_id == file.id))
            if report and (report.teacher_id == user.profile_id or
                           _can_read_stage_as_examiner(db, report.cycle_id, user.profile_id)):
                return
        raise PermissionDeniedException("无权读取该阶段报告原件")

    if file.business_type == "AI_PRACTICE":
        raise PermissionDeniedException("练习材料只对上传学生开放")

    # 题目附件: 已发布/已关闭题目对已登录师生开放下载, 草稿仅题目归属导师可下载
    from app.models.business import GraduationTopic
    from app.models.system import TopicAttachment

    ta = db.execute(select(TopicAttachment).where(TopicAttachment.file_id == file.id)).scalars().first()
    if ta is not None:
        topic = db.get(GraduationTopic, ta.topic_id)
        if topic is not None and topic.deleted_at is None:
            if topic.status in ("PUBLISHED", "CLOSED"):
                return
            if user.role == "TEACHER" and user.profile_id == topic.teacher_id:
                return

    # 文件归属学生(材料文件 / AI 知识文档)
    owner_student_id: int | None = None
    owner_cycle_ids: set[int] = set()

    mf = db.execute(
        select(GraduationMaterialFile).where(GraduationMaterialFile.file_id == file.id)
    ).scalars().first()
    if mf is not None:
        material = db.get(GraduationMaterial, mf.material_id)
        if material is not None:
            owner_student_id = material.student_id
            if material.cycle_id is not None:
                owner_cycle_ids.add(material.cycle_id)
            if user.role == "STUDENT" and user.profile_id == owner_student_id:
                return
            if user.role == "TEACHER" and user.profile_id == material.teacher_id:
                return  # 指导教师

    # 从当前清单移除的送审原件仍可供所属导师核对。历史件不作为评委或成果库授权依据。
    if user.role == "TEACHER" and user.profile_id is not None:
        from app.models.user import StudentProfile

        historical = db.scalar(
            select(GraduationMaterialVersion.file_id)
            .join(GraduationMaterial, GraduationMaterial.id == GraduationMaterialVersion.material_id)
            .join(StudentProfile, StudentProfile.id == GraduationMaterial.student_id)
            .where(GraduationMaterialVersion.file_id == file.id, GraduationMaterial.teacher_id == user.profile_id,
                   StudentProfile.user_id == file.uploader_id)
        )
        if historical is not None:
            return

    plag_mat = db.execute(
        select(GraduationMaterial).where(GraduationMaterial.plagiarism_report_file_id == file.id)
    ).scalars().first()
    if plag_mat is not None:
        owner_student_id = owner_student_id or plag_mat.student_id
        if plag_mat.cycle_id is not None:
            owner_cycle_ids.add(plag_mat.cycle_id)
        if user.role == "STUDENT" and user.profile_id == plag_mat.student_id:
            return
        if user.role == "TEACHER" and user.profile_id == plag_mat.teacher_id:
            return

    doc = db.execute(
        select(AIDocument).where(AIDocument.file_id == file.id)
    ).scalars().first()
    if doc is not None:
        if user.role == "STUDENT" and user.profile_id == doc.student_id:
            return
        owner_student_id = owner_student_id or doc.student_id
        if doc.student_id is not None and doc.topic_id is not None:
            from app.models.business import GraduationCycle

            owner_cycle_ids.update(db.execute(select(GraduationCycle.id).where(
                GraduationCycle.student_id == doc.student_id,
                GraduationCycle.topic_id == doc.topic_id,
            )).scalars())

    # 归档文件: 走归档授权(全文明授权可见)
    from app.models.defense import ArchiveFile

    af = db.execute(select(ArchiveFile).where(ArchiveFile.file_id == file.id)).scalars().first()
    if af is not None:
        from app.models.defense import ArchivePackage

        pkg = db.get(ArchivePackage, af.package_id)
        if pkg is not None:
            consent = db.execute(
                select(ArchiveConsent).where(
                    ArchiveConsent.package_id == pkg.id,
                    ArchiveConsent.revoked_at.is_(None),
                ).order_by(ArchiveConsent.id.desc())
            ).scalars().first()
            if (pkg.status == "ARCHIVED" and consent is not None
                    and consent.visibility == ConsentVisibility.FULL_TEXT.value):
                return
            if pkg.cycle_id is not None:
                owner_cycle_ids.add(pkg.cycle_id)
            if user.role == "STUDENT":
                from app.models.business import GraduationCycle

                cycle = db.get(GraduationCycle, pkg.cycle_id)
                if cycle is not None and cycle.student_id == user.profile_id:
                    return
            if user.role == "TEACHER":
                from app.models.business import GraduationCycle

                cycle = db.get(GraduationCycle, pkg.cycle_id)
                if cycle is not None and cycle.teacher_id == user.profile_id:
                    return  # 导师
                # 评委: 被指派场次包含该学生席位
                if owner_student_id is None and cycle is not None:
                    owner_student_id = cycle.student_id

    # 教师评委: 被指派场次包含该学生的席位
    if user.role == "TEACHER" and owner_cycle_ids:
        from app.models.business import GraduationCycle

        linked = db.execute(
            select(DefenseExaminer.id)
            .join(DefenseAssignment, DefenseAssignment.session_id == DefenseExaminer.session_id)
            .join(GraduationCycle, GraduationCycle.id == DefenseAssignment.cycle_id)
            .where(DefenseExaminer.teacher_id == user.profile_id, GraduationCycle.id.in_(owner_cycle_ids))
        ).scalars().first()
        if linked is not None:
            return

    raise PermissionDeniedException("无权下载该文件")
