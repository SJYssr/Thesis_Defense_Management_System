"""Authoritative evidence for a student's current defense practice."""
from sqlalchemy import and_, literal, or_, select, union_all
from sqlalchemy.orm import Session, aliased, defer

from app.ai.document.loader import PARSERS
from app.models.ai import AIDocument, AIDocumentChunk
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationMaterialFile,
    MidtermReport,
    OpeningReport,
)
from app.models.defense import ArchiveFile, ArchivePackage
from app.models.system import SysFile, TopicAttachment
from app.models.user import StudentProfile, SysUser
from app.shared.workflow import GraduationWorkflowService

FILE_TYPES = ("THESIS", "SOURCE_CODE", "DESIGN", "MANUAL")
REPORTS = {
    "OPENING_REPORT": (OpeningReport, ("title", "research_background", "research_significance",
                                       "research_content", "research_method", "technical_route", "schedule_plan")),
    "MIDTERM_REPORT": (MidtermReport, ("progress_description", "completed_content", "remaining_content",
                                       "existing_problems", "next_plan")),
    "FINAL_REPORT": (FinalDefense, ("summary", "innovation", "technical_solution", "test_result")),
}


_FIELD_LABELS = {
    "title": "标题", "research_background": "研究背景", "research_significance": "研究意义",
    "research_content": "研究内容", "research_method": "研究方法", "technical_route": "技术路线",
    "schedule_plan": "进度计划", "progress_description": "进展说明", "completed_content": "已完成内容",
    "remaining_content": "待完成内容", "existing_problems": "存在问题", "next_plan": "下一步计划",
    "summary": "工作总结", "innovation": "创新点", "technical_solution": "技术方案", "test_result": "测试结果",
}


def report_text(report, fields) -> str:
    text = "\n\n".join(f"## {_FIELD_LABELS[field]}\n{getattr(report, field)}" for field in fields if getattr(report, field, None))
    return text.encode("utf-8")[:65000].decode("utf-8", errors="ignore")


def material_files(db: Session, cycle) -> list:
    """Only the latest thesis is authoritative; other attachments are individually selectable."""
    # Historical seed imports were performed by an administrator on behalf of the student.
    # Only an unambiguous formal attachment can establish ownership for such imports.
    other_link = aliased(GraduationMaterialFile)
    conflicting_link = select(other_link.id).where(other_link.file_id == SysFile.id,
                                                   other_link.material_id != GraduationMaterial.id).exists()
    conflicting_archive = select(ArchiveFile.id).join(ArchivePackage, ArchivePackage.id == ArchiveFile.package_id).where(
        ArchiveFile.file_id == SysFile.id,
        (ArchivePackage.student_id != GraduationMaterial.student_id) | (ArchivePackage.cycle_id != GraduationMaterial.cycle_id)
    ).exists()
    admin_import = ((SysUser.role == "ADMIN") & ~conflicting_link & ~conflicting_archive
                    & (SysFile.business_type.is_(None) | (SysFile.business_type == "MATERIAL"))
                    & (SysFile.business_id.is_(None) | (SysFile.business_id == GraduationMaterial.id)))
    rows = db.execute(
        select(GraduationMaterialFile.material_type, SysFile.id, SysFile.original_name)
        .join(SysFile, SysFile.id == GraduationMaterialFile.file_id)
        .join(GraduationMaterial, GraduationMaterial.id == GraduationMaterialFile.material_id)
        .join(StudentProfile, StudentProfile.id == GraduationMaterial.student_id)
        .join(SysUser, SysUser.id == SysFile.uploader_id)
        .where((SysFile.uploader_id == StudentProfile.user_id) | admin_import,
               GraduationMaterial.student_id == cycle.student_id, GraduationMaterial.cycle_id == cycle.id,
               GraduationMaterial.topic_id == cycle.topic_id, SysFile.deleted_at.is_(None),
               GraduationMaterialFile.material_type.in_(FILE_TYPES))
        .order_by(GraduationMaterialFile.id.desc())
    ).all()
    result, seen_thesis = [], False
    for row in rows:
        if row.material_type == "THESIS":
            if seen_thesis:
                continue
            seen_thesis = True
        result.append(row)
    return result


def approved_report_files(db: Session, cycle) -> list:
    """与审批、历史版本和草稿隔离。索引只认本人在本课题通过的当前原件。"""
    statements = [
        select(literal(kind).label("material_type"), SysFile.id, SysFile.original_name)
        .select_from(model).join(SysFile, SysFile.id == model.file_id)
        .join(StudentProfile, StudentProfile.id == model.student_id)
        .where(model.student_id == cycle.student_id, model.cycle_id == cycle.id, model.topic_id == cycle.topic_id,
               model.status == "APPROVED", SysFile.uploader_id == StudentProfile.user_id,
               SysFile.extension.in_([suffix[1:] for suffix in PARSERS]),
               SysFile.business_id == model.id, SysFile.business_type == "STAGE_" + kind.removesuffix("_REPORT"),
               SysFile.deleted_at.is_(None))
        for kind, (model, _) in REPORTS.items()
    ]
    return db.execute(union_all(*statements)).all()


def practice_upload_filter(owner_user_id, cycle_id):
    """Used in both the document list and retrieval; a formal attachment cannot masquerade as a practice upload."""
    attached = select(GraduationMaterialFile.id).where(GraduationMaterialFile.file_id == SysFile.id).exists()
    return ((SysFile.business_type == "AI_PRACTICE") & (SysFile.uploader_id == owner_user_id)
            & (SysFile.business_id == cycle_id) & SysFile.deleted_at.is_(None) & ~attached)


def practice_cycle(db: Session, student_id: int) -> GraduationCycle | None:
    selection = GraduationWorkflowService.get_active_selection(db, student_id)
    if selection is None or selection.status != "APPROVED":
        return None
    return db.get(GraduationCycle, selection.cycle_id)


def authorized_files(db: Session, cycle) -> tuple[set[tuple[int, str]], set[int]]:
    files = {(row.id, row.material_type) for row in material_files(db, cycle) + approved_report_files(db, cycle)}
    owner = select(StudentProfile.user_id).where(StudentProfile.id == cycle.student_id).scalar_subquery()
    uploads = set(db.scalars(select(SysFile.id).where(practice_upload_filter(owner, cycle.id))))
    return files, uploads


def has_file_source(doc: AIDocument, files: set[tuple[int, str]], uploads: set[int]) -> bool:
    return ((doc.file_id, doc.document_type) in files or
            (doc.document_type in ("PRACTICE_REPORT", "SOURCE_CODE") and doc.file_id in uploads))


def indexable_file(db: Session, doc: AIDocument, file: SysFile) -> bool:
    if doc.scope == "GLOBAL":
        # Public reference files may have been imported without a business tag. A private
        # upload, archive, or attachment can never become public through a document label.
        if (doc.student_id is not None or doc.cycle_id is not None or doc.topic_id is not None
                or doc.document_type not in ("DEFENSE_RULE", "REFERENCE")
                or file.business_type not in (None, doc.document_type)
                or file.business_id not in (None, doc.id)):
            return False
        private_doc = select(AIDocument.id).where(
            AIDocument.file_id == file.id, (AIDocument.scope != "GLOBAL") | AIDocument.student_id.is_not(None))
        private_links = [select(model.id).where(model.file_id == file.id).exists()
                         for model in (GraduationMaterialFile, ArchiveFile, TopicAttachment)]
        return bool(db.scalar(select(SysUser.id).where(
            SysUser.id == file.uploader_id, SysUser.role == "ADMIN",
            ~private_doc.exists(), *(~link for link in private_links))))
    if doc.student_id is None or doc.scope != "STUDENT":
        return False
    cycle = practice_cycle(db, doc.student_id)
    return bool(cycle and cycle.id == doc.cycle_id and cycle.topic_id == doc.topic_id
                and has_file_source(doc, *authorized_files(db, cycle)))


def practice_documents(db: Session, student_id: int) -> list[AIDocument]:
    cycle = practice_cycle(db, student_id)
    return cycle_documents(db, cycle) if cycle else []


def _indexed():
    """已就绪必须有本人、本类型的实际片段，不能只信文档状态或计数。"""
    return and_(AIDocument.index_status == "SUCCESS", AIDocument.chunk_count > 0,
                select(AIDocumentChunk.id).where(
                    AIDocumentChunk.document_id == AIDocument.id,
                    AIDocumentChunk.student_id == AIDocument.student_id, AIDocumentChunk.scope == "STUDENT",
                    AIDocumentChunk.document_type == AIDocument.document_type).exists())


def cycle_documents(db: Session, cycle: GraduationCycle) -> list[AIDocument]:
    return _current_sources(db, cycle, _indexed())


def question_document_ids(db: Session, student_id: int) -> list[int]:
    """本期问答沿用材料归属和版本判定。向量待补建的材料仍可进行关键词检索。"""
    cycle = practice_cycle(db, student_id)
    if not cycle:
        return []
    condition = AIDocument.index_status.in_(("SUCCESS", "PARTIAL"))
    return [doc.id for doc in _current_sources(db, cycle, condition, refresh=True)]


def practice_states(db: Session, student_id: int, document_ids: list[int]) -> dict[int, str]:
    """仅追踪本页、本期且符合练习来源要求的材料。待索引的材料永远不能作为出题依据。"""
    cycle = practice_cycle(db, student_id)
    if not cycle or not document_ids:
        return {}
    track = AIDocument.index_status.in_(("WAITING", "PROCESSING", "PARTIAL", "FAILED"))
    scope = and_(AIDocument.id.in_(document_ids), or_(_indexed(), track))
    return {
        doc.id: ("READY" if doc.index_status == "SUCCESS" else
                 "FAILED" if doc.index_status == "FAILED" and not doc.index_retry_at else "PENDING")
        for doc in _current_sources(db, cycle, scope, refresh=True)
    }


def _current_sources(db: Session, cycle: GraduationCycle, condition, *, refresh: bool = False) -> list[AIDocument]:
    student_id = cycle.student_id
    files, practice_files = authorized_files(db, cycle)
    # 列表读取和判定之间可能恰好完成索引，按本次查询刷新会话中的旧文档。
    docs = db.scalars(select(AIDocument).execution_options(populate_existing=refresh)
                      .options(defer(AIDocument.content_text))
                      .where(AIDocument.student_id == student_id, AIDocument.scope == "STUDENT",
                             AIDocument.cycle_id == cycle.id, AIDocument.topic_id == cycle.topic_id, condition)
                      .order_by(AIDocument.id)).all()
    valid = []
    for doc in docs:
        if doc.file_id:
            if has_file_source(doc, files, practice_files):
                valid.append(doc)
        elif doc.document_type in REPORTS:
            model, fields = REPORTS[doc.document_type]
            report = db.scalar(select(model).where(model.student_id == student_id, model.cycle_id == cycle.id,
                                                    model.topic_id == cycle.topic_id, model.status == "APPROVED")
                               .execution_options(populate_existing=refresh))
            if report is not None and not report.file_id and doc.content_text == report_text(report, fields):
                valid.append(doc)
    return valid
