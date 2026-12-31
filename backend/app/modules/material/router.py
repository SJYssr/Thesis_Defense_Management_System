"""GraduationMaterial 模块: 毕业论文/设计/源码等多类型材料提交与审核.

论文(THESIS)提交后自动创建 AI 知识文档记录并触发 RAG 入库(roadmap 三十二章).
"""
import hashlib
import json
import logging
from datetime import date, time, timedelta
from datetime import datetime as dt
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.ai.rag.practice_sources import FILE_TYPES
from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import CurrentUser, require_admin, require_student, require_teacher
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.ai import AIDocument, AIDocumentChunk
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationMaterialFile,
    GraduationTopic,
)
from app.models.enums import AIDocumentType, BusinessType, MaterialType, ProcessStage
from app.models.system import ReviewRecord, SysFile
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.material.versions import (
    MATERIAL_TYPE_CN,
    compare_documents,
    comparison_groups,
    remember_submission,
)
from app.shared import state_machine as sm
from app.shared import sysconfig
from app.shared.defense_queue import scheduling_queue
from app.shared.events import push_notification
from app.shared.progress import ProgressService
from app.shared.query import paginate, time_range_conditions
from app.shared.review_list import review_page
from app.shared.storage import read_upload, storage
from app.shared.upload_policy import ensure_daily_quota, max_upload_size_mb, normalize_business
from app.shared.workflow import GraduationWorkflowService
from app.shared.workflow_notifications import notify_workflow
from app.tasks.dispatcher import index_uploaded_material

router = APIRouter(prefix="/student/material", tags=["Material-Student"])
teacher_router = APIRouter(prefix="/teacher/materials", tags=["Material-Teacher"])
admin_router = APIRouter(prefix="/admin/materials", tags=["Material-Admin"])
logger = logging.getLogger("app.material")


STATUS_CN = {
    "NOT_SUBMITTED": "未提交", "DRAFT": "草稿", "SUBMITTED": "已提交待审核",
    "APPROVED": "已通过", "REJECTED": "已驳回", "RESUBMIT_REQUIRED": "需重新提交",
}


REVIEW_DECISION = Literal["approve", "reject", "request_revision"]


class ReviewRequest(BaseModel):
    """审核请求体.

    decision 显式表达审核结论(与 stages 模块 P1-A 对齐), 不再靠"comment 是否为空"推断;
    缺省时按端点语义取值(approve 端点=approve, reject 端点=reject), 保持旧调用兼容。
    MATERIAL 表块三个动作齐全, request_revision 直接落到 state_machine。
    """

    comment: str | None = Field(default=None, max_length=500)
    expected_submission: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    decision: REVIEW_DECISION | None = Field(
        default=None, description="审核结论: approve/reject/request_revision")


def _get_or_create(db: Session, student_id: int, expected_cycle_id: int | None = None) -> GraduationMaterial:
    from app.shared.cycle import get_active_cycle

    cycle = get_active_cycle(db, student_id)
    if expected_cycle_id is not None and (cycle is None or cycle.id != expected_cycle_id):
        raise ConflictException("毕业材料已切换，请刷新页面后重试")
    m = db.execute(
        select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id)
        .with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none() if cycle else None
    if m and (m.student_id != student_id or (cycle.topic_id is not None and m.topic_id != cycle.topic_id)):
        raise BusinessException("材料与当前毕业流程不一致，请联系管理员核对", 40900)
    if m is None:
        sel = GraduationWorkflowService.require_selection_approved(db, student_id)
        m = GraduationMaterial(student_id=student_id, cycle_id=cycle.id,
                               topic_id=sel.topic_id, teacher_id=sel.teacher_id)
        db.add(m)
        db.flush()
    return m


def _purge_documents(db: Session, student_id: int, cycle_id: int, doc_type: str, *, file_id: int | None = None) -> list[int]:
    """作废该学生旧版论文的 AI 知识文档(D40).

    论文每次重传都新建 AIDocument; 若不作废旧文档, RAG 会同时召回新旧两版。
    AIDocument 没有 SUPERSEDED 状态(enums.IndexStatus = WAITING/PROCESSING/SUCCESS/FAILED),
    因此采用删除语义: 旧 AIDocument + 其 AIDocumentChunk 及 Redis 向量一并清理。
    """
    from app.ai.rag.vector_projection import record_projection

    conds = [
        AIDocument.student_id == student_id,
        AIDocument.document_type == doc_type, AIDocument.cycle_id == cycle_id,
        AIDocument.scope == "STUDENT",
    ]
    if file_id is not None:
        conds.append(AIDocument.file_id == file_id)
    docs = db.execute(select(AIDocument).where(*conds).with_for_update()).scalars().all()
    removed: list[int] = []
    for doc in docs:
        chunk_ids = list(db.execute(
            select(AIDocumentChunk.id).where(AIDocumentChunk.document_id == doc.id)
        ).scalars().all())
        if chunk_ids:
            db.execute(delete(AIDocumentChunk).where(AIDocumentChunk.document_id == doc.id))
            removed.append(record_projection(db, doc.id, chunk_ids))
        db.delete(doc)
    if docs:
        db.flush()
    return removed


def _sync_removed_documents(db: Session, jobs: list[int]) -> None:
    from app.ai.rag.vector_projection import apply_projection

    for job_id in jobs:
        apply_projection(db, job_id)


def _next_thesis_version(db: Session, student_id: int) -> int:
    """版本号单调递增(即便旧文档已删除), 便于审计追溯第几版论文."""
    latest = db.execute(
        select(func.max(AIDocument.version)).where(
            AIDocument.student_id == student_id,
            AIDocument.document_type == AIDocumentType.THESIS.value,
        )
    ).scalar()
    return int(latest or 0) + 1


# ---------- 列表过滤(§9/D10: 全量下推 SQL, 先过滤后分页) ----------

# keyword 模糊匹配三条路径: 学生姓名(real_name) / 学号(student_no) / 题目名(topic.title).
# 关联路径: graduation_material.student_id → student_profile.id → sys_user.id,
#           graduation_material.topic_id   → graduation_topic.id(最短路径, 不经 cycle).
KEYWORD_FIELDS = (SysUser.real_name, StudentProfile.student_no, GraduationTopic.title)


def _list_stmt():
    """教师/管理员列表基础语句: 学生姓名/学号/题目名既要展示也要能关键字过滤(§9)."""
    return (
        select(GraduationMaterial)
        .outerjoin(StudentProfile, StudentProfile.id == GraduationMaterial.student_id)
        .outerjoin(SysUser, SysUser.id == StudentProfile.user_id)
        .outerjoin(GraduationTopic, GraduationTopic.id == GraduationMaterial.topic_id)
        .order_by(GraduationMaterial.id.desc())
    )


def _submission_key(m: GraduationMaterial, files: list[dict], submit_id: int | None) -> str:
    """同一材料可撤回重交，即使附件完全相同，新的提交留痕也会使旧审核失效。"""
    data = [
        m.id, m.student_id, m.teacher_id, m.cycle_id, m.status, submit_id,
        m.submitted_at.isoformat() if m.submitted_at else None,
        m.plagiarism_rate, m.plagiarism_source, m.plagiarism_report_file_id,
        [(f["id"], f["file_id"], f["material_type"]) for f in files],
    ]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def _check_submission(db: Session, m: GraduationMaterial, expected: str | None) -> None:
    """写路径已锁定父记录并完成归属校验，校验之后仍由状态机判断可执行动作。"""
    if expected is not None and _material_item(db, m)["submission_key"] != expected:
        raise ConflictException("材料已更新，请核对最新附件和审核状态后重试。")


def _material_items(db: Session, materials: list[GraduationMaterial]) -> list[dict]:
    if not materials:
        return []
    ids = [m.id for m in materials]
    teacher_user = aliased(SysUser)
    info = db.execute(
        _list_stmt().with_only_columns(
            GraduationMaterial.id, SysUser.real_name.label("student_name"), StudentProfile.student_no,
            College.name.label("college_name"), Major.name.label("major_name"), GraduationCycle.academic_year,
            teacher_user.real_name.label("teacher_name"), GraduationTopic.title.label("topic_title"),
        )
        .outerjoin(TeacherProfile, TeacherProfile.id == GraduationMaterial.teacher_id)
        .outerjoin(teacher_user, teacher_user.id == TeacherProfile.user_id)
        .outerjoin(GraduationCycle, GraduationCycle.id == GraduationMaterial.cycle_id)
        .outerjoin(College, College.id == StudentProfile.college_id)
        .outerjoin(Major, Major.id == StudentProfile.major_id)
        .where(GraduationMaterial.id.in_(ids))
    ).mappings()
    items = {row["id"]: {**row, "files": []} for row in info}
    files = db.execute(
        select(GraduationMaterialFile, SysFile).join(SysFile, SysFile.id == GraduationMaterialFile.file_id)
        .where(GraduationMaterialFile.material_id.in_(ids)).order_by(GraduationMaterialFile.id)
    )
    for mf, f in files:
        items[mf.material_id]["files"].append({
            "id": mf.id, "file_id": f.id, "material_type": mf.material_type,
            "material_type_cn": MATERIAL_TYPE_CN.get(mf.material_type, mf.material_type),
            "original_name": f.original_name, "size": f.size, "extension": f.extension,
            "url": f"/api/v1/files/{f.id}/download",
        })
    submitted = {
        (material_id, student_id): submit_id
        for material_id, student_id, submit_id in db.execute(
            select(ReviewRecord.business_id, ReviewRecord.student_id, func.max(ReviewRecord.id))
            .where(ReviewRecord.business_type == BusinessType.GRADUATION_MATERIAL.value,
                   ReviewRecord.action.in_(("SUBMIT", "RESUBMIT")), ReviewRecord.business_id.in_(ids))
            .group_by(ReviewRecord.business_id, ReviewRecord.student_id)
        )
    }
    max_plag = sysconfig.get_int(db, "max_plagiarism_rate", 30)
    enforce_plag = sysconfig.get_bool(db, "enforce_plagiarism_gate", False)
    plag_file_ids = [m.plagiarism_report_file_id for m in materials if getattr(m, "plagiarism_report_file_id", None)]
    plag_files = {
        f.id: f.original_name
        for f in db.execute(select(SysFile).where(SysFile.id.in_(plag_file_ids))).scalars().all()
    } if plag_file_ids else {}
    return [{
        **items[m.id], "cycle_id": m.cycle_id, "student_id": m.student_id, "teacher_id": m.teacher_id, "status": m.status,
        "submission_key": _submission_key(m, items[m.id]["files"], submitted.get((m.id, m.student_id))),
        "status_cn": STATUS_CN.get(m.status, m.status), "review_comment": m.review_comment,
        "plagiarism_rate": m.plagiarism_rate,
        "plagiarism_source": m.plagiarism_source,
        "plagiarism_report_file_id": m.plagiarism_report_file_id,
        "plagiarism_report_name": plag_files.get(m.plagiarism_report_file_id) if m.plagiarism_report_file_id else None,
        "max_plagiarism_rate": max_plag,
        "enforce_plagiarism_gate": enforce_plag,
        "plagiarism_passed": (None if m.plagiarism_rate is None else m.plagiarism_rate <= max_plag),
        "submitted_at": m.submitted_at.isoformat() if m.submitted_at else None,
        "reviewed_at": m.reviewed_at.isoformat() if m.reviewed_at else None,
        "can_edit": m.status in ("NOT_SUBMITTED", "DRAFT", "REJECTED", "RESUBMIT_REQUIRED"),
    } for m in materials if m.id in items]


def _material_item(db: Session, m: GraduationMaterial, *, with_history: bool = False) -> dict:
    items = _material_items(db, [m])
    if not items:
        raise ResourceNotFoundException("材料不存在")
    item = items[0]
    if with_history:
        records = db.execute(
            select(ReviewRecord, SysUser.real_name).outerjoin(SysUser, SysUser.id == ReviewRecord.reviewer_id)
            .where(ReviewRecord.business_type == BusinessType.GRADUATION_MATERIAL.value,
                   ReviewRecord.business_id == m.id, ReviewRecord.student_id == m.student_id)
            .order_by(ReviewRecord.id)
        )
        item["review_history"] = [{
            "action": r.action, "comment": r.comment, "reviewer_name": reviewer_name,
            "before_status": r.before_status, "after_status": r.after_status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        } for r, reviewer_name in records]
    return item


# ---------- 学生 ----------

@router.get("")
def my_material(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    from app.shared.cycle import get_active_cycle

    cycle = get_active_cycle(db, user.profile_id)
    m = db.execute(
        select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id, GraduationMaterial.student_id == user.profile_id)
    ).scalar_one_or_none() if cycle else None
    if m is None:
        item = {"status": "NOT_SUBMITTED", "status_cn": "未提交", "can_edit": True,
                "cycle_id": cycle.id if cycle else None, "files": [],
                "max_plagiarism_rate": sysconfig.get_int(db, "max_plagiarism_rate", 30),
                "enforce_plagiarism_gate": sysconfig.get_bool(db, "enforce_plagiarism_gate", False)}
    else:
        item = _material_item(db, m, with_history=True)
    return ResponseUtil.success(_student_access(db, user.profile_id, m, item))


def _student_access(db: Session, student_id: int, m: GraduationMaterial | None,
                    item: dict | None = None) -> dict:
    if item is None:
        if m is None:
            raise ResourceNotFoundException("材料不存在")
        item = _material_item(db, m)
    if item["can_edit"]:
        item.update(GraduationWorkflowService.stage_access(db, student_id, ProcessStage.MATERIAL))
        item["can_edit"] = item["edit_block_reason"] is None
        if item["can_edit"]:
            item["missing_requirements"] = GraduationWorkflowService.material_requirements(db, m)
    item["comparison_groups"] = comparison_groups(db, m, student=True) if m else []
    item["can_withdraw"] = item["status"] == "SUBMITTED"
    item["deadline_info"] = ProgressService.stage_deadline_info(db, "MATERIAL")
    return item


@router.get("/diff")
def student_material_diff(from_file_id: Annotated[int, Query(ge=1)], to_file_id: Annotated[int, Query(ge=1)],
                          user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    from app.shared.cycle import get_active_cycle

    cycle = get_active_cycle(db, user.profile_id)
    m = db.scalar(select(GraduationMaterial).where(
        GraduationMaterial.cycle_id == cycle.id, GraduationMaterial.student_id == user.profile_id,
    )) if cycle else None
    if not m:
        raise ResourceNotFoundException("当前学年没有可对比的材料")
    return ResponseUtil.success(compare_documents(db, m, from_file_id, to_file_id, student=True))


@router.post("/files")
def upload_material_file(file: UploadFile,
                         material_type: str = Query(..., description="THESIS/DESIGN/SOURCE_CODE/MANUAL/VIDEO/OTHER"),
                         business_type: str | None = Form(default=None, max_length=32,
                                                          description="业务归属类型(可选, 前端传 MATERIAL)"),
                         business_id: int | None = Form(default=None, ge=1,
                                                        description="业务归属主键(可选, 材料记录 id)"),
                         user: CurrentUser = Depends(require_student), db: Session = Depends(get_db),
                         background_tasks: BackgroundTasks = None,
                         expected_cycle_id: Annotated[int | None, Query(ge=1)] = None):
    try:
        MaterialType(material_type)
    except ValueError:
        raise BusinessException("材料类型错误")
    GraduationWorkflowService.require_can_submit_material(db, user.profile_id)
    m = _get_or_create(db, user.profile_id, expected_cycle_id)
    if m.status not in ("NOT_SUBMITTED", "DRAFT", "REJECTED", "RESUBMIT_REQUIRED"):
        raise BusinessException("当前状态不允许增删文件")
    # 先做"只读校验"(读流 + 大小 + 配额), 再做有副作用的状态迁移与落盘:
    # 配额不足时不该留下已迁移的状态, 否则同一事务回滚语义依赖调用方的 get_db 实现
    content, original_name, mime, size, sha256 = read_upload(file, max_upload_size_mb(db))
    ensure_daily_quota(db, user.id, size)

    business_type, business_id = normalize_business(business_type, business_id or m.id)
    if m.status == "NOT_SUBMITTED":
        # 首次落草稿走 MATERIAL 转移表(save: {NOT_SUBMITTED,DRAFT,REJECTED,RESUBMIT_REQUIRED}→DRAFT)
        sm.transition(db, sm.MATERIAL, m, "save", user)

    stored_name, storage_path = storage.save(content, original_name)
    try:
        f = SysFile(original_name=original_name, stored_name=stored_name,
                    extension=original_name.rsplit(".", 1)[-1].lower() if "." in original_name else None,
                    mime_type=mime, size=size, storage_type="LOCAL", storage_path=storage_path,
                    sha256=sha256, uploader_id=user.id,
                    business_type=business_type, business_id=business_id,
                    # 与日配额统计同一时钟(见 shared/upload_policy.used_today)
                    created_at=dt.now())
        db.add(f)
        db.flush()
        db.add(GraduationMaterialFile(material_id=m.id, file_id=f.id, material_type=material_type))

        # 论文文件 → 自动进入 AI 知识库待索引队列; 重传时先作废旧版, 保证 RAG 只命中最新一版(D40)
        cleanup_jobs = []
        document = None
        if material_type in FILE_TYPES:
            version = 1
            if material_type == MaterialType.THESIS.value:
                version = _next_thesis_version(db, m.student_id)
                cleanup_jobs = _purge_documents(db, m.student_id, m.cycle_id, material_type)
            document = AIDocument(
                student_id=m.student_id, topic_id=m.topic_id, cycle_id=m.cycle_id, document_type=material_type,
                document_name=original_name, file_id=f.id, scope="STUDENT",
                index_status="WAITING", version=version,
            )
            db.add(document)
        db.commit()
    except Exception:
        db.rollback()
        storage.abs_path(storage_path).unlink(missing_ok=True)
        raise
    _sync_removed_documents(db, cleanup_jobs)
    if document is not None:
        tasks = background_tasks if background_tasks is not None else BackgroundTasks()
        tasks.add_task(index_uploaded_material, document.id)
    return ResponseUtil.success(_student_access(db, user.profile_id, m))


@router.delete("/files/{mf_id}")
def delete_material_file(mf_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    mf = db.get(GraduationMaterialFile, mf_id)
    if mf is None:
        raise ResourceNotFoundException("材料文件不存在")
    m = db.get(GraduationMaterial, mf.material_id, with_for_update=True, populate_existing=True)
    # 等待父记录锁期间，同一文件可能已被其他窗口删除。
    mf = db.get(GraduationMaterialFile, mf_id, populate_existing=True)
    if mf is None or (m is not None and mf.material_id != m.id):
        raise ResourceNotFoundException("材料文件不存在")
    if m is None or m.student_id != user.profile_id:
        raise PermissionDeniedException("无权操作该材料")
    cycle = GraduationWorkflowService.get_active_cycle(db, user.profile_id)
    if cycle is None or m.cycle_id != cycle.id:
        raise ConflictException("毕业材料已切换，请刷新页面查看当前学年的附件")
    GraduationWorkflowService.require_can_submit_material(db, user.profile_id)
    if m.status not in ("NOT_SUBMITTED", "DRAFT", "REJECTED", "RESUBMIT_REQUIRED"):
        raise BusinessException("当前状态不允许增删文件")
    db.delete(mf)
    cleanup_jobs = []
    if mf.material_type in FILE_TYPES:
        cleanup_jobs = _purge_documents(db, m.student_id, m.cycle_id, mf.material_type, file_id=mf.file_id)
    db.commit()
    _sync_removed_documents(db, cleanup_jobs)
    return ResponseUtil.success(_student_access(db, user.profile_id, m))


class PlagiarismUpdateRequest(BaseModel):
    plagiarism_rate: float = Field(ge=0, le=100, description="查重率(%)")
    plagiarism_source: str | None = Field(default="中国知网", max_length=64)


@router.put("/plagiarism")
def update_plagiarism(
    body: PlagiarismUpdateRequest,
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
    expected_cycle_id: Annotated[int | None, Query(ge=1)] = None,
):
    """学生登记或更新论文查重率与查重检测平台."""
    GraduationWorkflowService.require_can_submit_material(db, user.profile_id)
    m = _get_or_create(db, user.profile_id, expected_cycle_id)
    if m.status not in ("NOT_SUBMITTED", "DRAFT", "REJECTED", "RESUBMIT_REQUIRED"):
        raise BusinessException("当前状态不允许修改查重信息")
    if m.status == "NOT_SUBMITTED":
        sm.transition(db, sm.MATERIAL, m, "save", user)
    m.plagiarism_rate = round(float(body.plagiarism_rate), 2)
    m.plagiarism_source = (body.plagiarism_source or "").strip() or "其他平台"
    db.commit()
    return ResponseUtil.success(_student_access(db, user.profile_id, m), message="查重信息已保存")


@router.post("/plagiarism-report")
def upload_plagiarism_report(
    file: UploadFile,
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
    expected_cycle_id: Annotated[int | None, Query(ge=1)] = None,
):
    """学生上传查重报告附件(统一经 upload_policy 与 storage 校验落盘)."""
    GraduationWorkflowService.require_can_submit_material(db, user.profile_id)
    m = _get_or_create(db, user.profile_id, expected_cycle_id)
    if m.status not in ("NOT_SUBMITTED", "DRAFT", "REJECTED", "RESUBMIT_REQUIRED"):
        raise BusinessException("当前状态不允许上传查重报告")
    content, original_name, mime, size, sha256 = read_upload(file, max_upload_size_mb(db))
    ensure_daily_quota(db, user.id, size)
    if m.status == "NOT_SUBMITTED":
        sm.transition(db, sm.MATERIAL, m, "save", user)
    stored_name, storage_path = storage.save(content, original_name)
    try:
        f = SysFile(
            original_name=original_name, stored_name=stored_name,
            extension=original_name.rsplit(".", 1)[-1].lower() if "." in original_name else None,
            mime_type=mime, size=size, storage_type="LOCAL", storage_path=storage_path,
            sha256=sha256, uploader_id=user.id,
            business_type="MATERIAL", business_id=m.id, created_at=dt.now(),
        )
        db.add(f)
        db.flush()
        m.plagiarism_report_file_id = f.id
        db.commit()
    except Exception:
        db.rollback()
        storage.abs_path(storage_path).unlink(missing_ok=True)
        raise
    return ResponseUtil.success(_student_access(db, user.profile_id, m), message="查重报告已上传")


@router.post("/submit")
def submit_material(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db),
                    expected_cycle_id: Annotated[int | None, Query(ge=1)] = None,
                    expected_submission: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None):
    from app.shared.task_policy import ensure_task_submission_open

    GraduationWorkflowService.require_can_submit_material(db, user.profile_id)
    ensure_task_submission_open(db, user.profile_id, "MATERIAL")
    m = _get_or_create(db, user.profile_id, expected_cycle_id)
    _check_submission(db, m, expected_submission)
    if m.status not in ("NOT_SUBMITTED", "DRAFT", "REJECTED", "RESUBMIT_REQUIRED"):
        raise BusinessException("当前状态不允许提交")
    missing = GraduationWorkflowService.material_requirements(db, m)
    if missing:
        raise BusinessException("。".join(missing))

    sm.transition(db, sm.MATERIAL, m, "submit", user)
    remember_submission(db, m)
    ProgressService.recompute(db, user.profile_id, cycle_id=m.cycle_id)
    from app.models.user import TeacherProfile

    teacher_user_id = db.execute(select(TeacherProfile.user_id).where(TeacherProfile.id == m.teacher_id)).scalar()
    student_name = db.execute(select(SysUser.real_name).join(StudentProfile, StudentProfile.user_id == SysUser.id).where(StudentProfile.id == m.student_id)).scalar()
    push_notification(db, user_id=teacher_user_id, type="REVIEW_RESULT",
                      title=f"毕业材料待审核: {student_name}",
                      content=f"学生 {student_name} 提交了毕业材料, 请及时审核",
                      business_type=BusinessType.GRADUATION_MATERIAL.value, business_id=m.id)
    db.commit()
    return ResponseUtil.success(_student_access(db, user.profile_id, m))


@router.post("/withdraw")
def withdraw_material(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db),
                      expected_submission: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None):
    """学生撤回待审核的毕业材料为草稿，允许增删文件后重新提交."""
    from app.shared.cycle import get_active_cycle

    cycle = get_active_cycle(db, user.profile_id)
    m = db.execute(
        select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id)
        .with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none() if cycle else None
    if m is None:
        raise BusinessException("尚未提交毕业材料，无需撤回")
    if m.student_id != user.profile_id:
        raise PermissionDeniedException("无权操作该材料")
    _check_submission(db, m, expected_submission)
    sm.transition(db, sm.MATERIAL, m, "withdraw", user)
    ProgressService.recompute(db, user.profile_id, cycle_id=m.cycle_id)
    db.commit()
    item = _student_access(db, user.profile_id, m, _material_item(db, m, with_history=True))
    return ResponseUtil.success(item, message="已撤回为草稿，可增删文件后重新提交")


# ---------- 教师 ----------

@teacher_router.get("")
def teacher_materials(status: str | None = None, keyword: str | None = None,
                      date_from: str | None = None, date_to: str | None = None,
                      page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                      user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db),
                      include_summary: bool = False, pending_first: bool = False):
    """教师材料审核列表.

    - keyword: 模糊匹配 学生姓名 / 学号 / 题目名(OR, 见 KEYWORD_FIELDS);
    - date_from / date_to: 按**提交时间** `graduation_material.submitted_at` 过滤
      (纯日期含当日整日, 带时刻按精确时刻比较; 非法日期 → 40002).
      该列可空: 一旦给了日期边界, 尚未提交(submitted_at 为 NULL)的草稿不会命中;
    - 归属约束始终生效: 只返回 teacher_id == 当前教师 的记录, 关键字/日期不会绕过它;
    - 过滤与分页全部在 SQL 内完成, total 是过滤后的总数(先过滤后分页).
    """
    filters = [GraduationMaterial.teacher_id == user.profile_id]
    return ResponseUtil.success(review_page(
        db, _list_stmt(), GraduationMaterial, _material_items, filters=filters,
        page=page, page_size=page_size, status=status, keyword=keyword, keyword_fields=KEYWORD_FIELDS,
        timestamp=GraduationMaterial.submitted_at, date_from=date_from, date_to=date_to,
        include_summary=include_summary, pending_first=pending_first,
    ))


def _advised_material(db: Session, material_id: int, teacher_id: int) -> GraduationMaterial:
    m = db.get(GraduationMaterial, material_id)
    if m is None or m.teacher_id != teacher_id:
        raise ResourceNotFoundException("材料不存在")
    return m


@teacher_router.get("/{material_id}")
def teacher_material_detail(material_id: int, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    m = _advised_material(db, material_id, user.profile_id)
    item = _material_item(db, m, with_history=True)
    item["comparison_groups"] = comparison_groups(db, m, student=False)
    return ResponseUtil.success(item)


@teacher_router.get("/{material_id}/diff")
def teacher_material_diff(material_id: int, from_file_id: Annotated[int, Query(ge=1)],
                          to_file_id: Annotated[int, Query(ge=1)], user: CurrentUser = Depends(require_teacher),
                          db: Session = Depends(get_db)):
    m = _advised_material(db, material_id, user.profile_id)
    return ResponseUtil.success(compare_documents(db, m, from_file_id, to_file_id, student=False))


def _review_material(db: Session, material_id: int, user: CurrentUser,
                     decision: str, comment: str | None, expected_submission: str | None = None):
    """审核核心: 三值显式结论 → state_machine MATERIAL 动作.

    approve / reject / request_revision 与转移表一一对应; 不再用"comment 是否为空"推断。
    """
    if decision not in ("approve", "reject", "request_revision"):
        raise BusinessException("审核结论非法")
    m = db.get(GraduationMaterial, material_id, with_for_update=True, populate_existing=True)
    if m is None:
        raise ResourceNotFoundException("材料不存在")
    if user.role != "ADMIN" and m.teacher_id != user.profile_id:
        raise ResourceNotFoundException("材料不存在")
    _check_submission(db, m, expected_submission)
    if m.status != "SUBMITTED":
        raise BusinessException("该材料不在待审核状态")

    # MATERIAL 表块与模型状态 1:1, 直接走唯一入口; 留痕角色取 actor.role(D36)
    sm.transition(db, sm.MATERIAL, m, decision, user, comment=comment)
    if decision == "approve":
        # 传本记录自己的 cycle_id: 跨学年审核历史材料不得改写当前学年流程实例(D30, 内部已调 recompute)
        GraduationWorkflowService.on_stage_approved(db, m.student_id, ProcessStage.MATERIAL, cycle_id=m.cycle_id)
    else:
        ProgressService.recompute(db, m.student_id, cycle_id=m.cycle_id)
    approved = decision == "approve"
    result_cn = {"approve": "通过，请在「毕设进度」查看答辩安排和下一步", "reject": "被驳回",
                 "request_revision": "被要求修改后重新提交"}[decision]
    notify_workflow(db, student_id=m.student_id, category="REVIEW_RESULT", title="毕业材料审核结果",
                    content=f"您的毕业材料已{result_cn}。意见：{comment or '无'}",
                    business_type="MATERIAL_APPROVED" if approved else BusinessType.GRADUATION_MATERIAL.value,
                    business_id=m.id)
    if approved and m.cycle_id:
        try:
            with db.begin_nested():
                waiting = scheduling_queue().subquery()
                if db.scalar(select(waiting.c.record_id).where(waiting.c.record_id == m.cycle_id)):
                    notify_workflow(db, admins=True, business_type="DEFENSE_ELIGIBILITY", business_id=m.cycle_id,
                                    title="终期答辩待排期", content="毕业材料已通过，请核对该生的答辩资格并安排场次。")
        except Exception as exc:
            logger.warning("排期待办通知未发送 material=%s error=%s", m.id, type(exc).__name__)
    db.commit()
    return _material_item(db, m)


@teacher_router.post("/{material_id}/approve")
def approve_material(material_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_teacher),
                     db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "approve"
    return ResponseUtil.success(_review_material(db, material_id, user, decision, body.comment, body.expected_submission))


@teacher_router.post("/{material_id}/reject")
def reject_material(material_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_teacher),
                    db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "reject"
    return ResponseUtil.success(_review_material(db, material_id, user, decision, body.comment, body.expected_submission))


# ---------- 管理员 ----------

@admin_router.get("")
def admin_materials(status: str | None = None, academic_year: str | None = None,
                    college_id: int | None = None, major_id: int | None = None,
                    teacher_id: int | None = None, student: str | None = None,
                    material_type: str | None = None, from_date: date | None = None,
                    to_date: date | None = None,
                    keyword: str | None = None,
                    date_from: str | None = None, date_to: str | None = None,
                    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                    _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db),
                    record_id: int | None = None):
    """管理员全局材料列表(与 teacher_materials 同口径扩展, 无归属约束).

    - keyword: 模糊匹配 学生姓名 / 学号 / 题目名(OR, 见 KEYWORD_FIELDS);
    - date_from / date_to: 按**提交时间** `graduation_material.submitted_at` 过滤(ISO 字符串);
      与既有的 from_date/to_date(date 类型, 只按整日)并存, 后者仅为旧调用兼容;
    - 过滤与分页全部在 SQL 内完成, total 是过滤后的总数(先过滤后分页).
    """
    conds = []
    if record_id is not None:
        conds.append(GraduationMaterial.id == record_id)
    if status:
        conds.append(GraduationMaterial.status.in_(status.split(",")))
    if academic_year:
        conds.append(GraduationMaterial.cycle_id.in_(select(GraduationCycle.id).where(
            GraduationCycle.academic_year == academic_year)))
    if college_id or major_id or student:
        student_query = select(StudentProfile.id).join(SysUser, SysUser.id == StudentProfile.user_id)
        if college_id:
            student_query = student_query.where(StudentProfile.college_id == college_id)
        if major_id:
            student_query = student_query.where(StudentProfile.major_id == major_id)
        if student:
            student_query = student_query.where(or_(SysUser.real_name.icontains(student),
                                                   StudentProfile.student_no.icontains(student)))
        conds.append(GraduationMaterial.student_id.in_(student_query))
    if teacher_id:
        conds.append(GraduationMaterial.teacher_id == teacher_id)
    if material_type:
        conds.append(GraduationMaterial.id.in_(select(GraduationMaterialFile.material_id).where(
            GraduationMaterialFile.material_type == material_type)))
    if from_date:
        conds.append(GraduationMaterial.submitted_at >= dt.combine(from_date, time.min))
    if to_date:
        conds.append(GraduationMaterial.submitted_at < dt.combine(to_date + timedelta(days=1), time.min))
    conds.extend(time_range_conditions(GraduationMaterial.submitted_at, date_from, date_to))
    rows, total = paginate(db, _list_stmt(), page=page, size=page_size,
                           keyword=keyword, keyword_fields=KEYWORD_FIELDS, filters=conds)
    return ResponseUtil.page(_material_items(db, rows), total, page, page_size)


@admin_router.get("/stats")
def admin_material_stats(academic_year: str | None = None,
                         _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    base = [GraduationMaterial.cycle_id.in_(select(GraduationCycle.id).where(
        GraduationCycle.academic_year == academic_year))] if academic_year else []
    counts = {status: db.execute(select(func.count(GraduationMaterial.id)).where(
        *base, GraduationMaterial.status == status)).scalar_one()
              for status in ("APPROVED", "SUBMITTED", "REJECTED", "RESUBMIT_REQUIRED")}
    drafts = db.execute(select(func.count(GraduationMaterial.id)).where(
        *base, GraduationMaterial.status.in_(["NOT_SUBMITTED", "DRAFT"]))).scalar_one()
    submitted_total = sum(counts.values())
    return ResponseUtil.success({"total": submitted_total, "approved": counts["APPROVED"],
                                 "pending": counts["SUBMITTED"],
                                 "rejected": counts["REJECTED"] + counts["RESUBMIT_REQUIRED"],
                                 "not_submitted": drafts})


@admin_router.get("/filters")
def admin_material_filters(_: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    years = db.execute(select(GraduationCycle.academic_year).distinct().order_by(
        GraduationCycle.academic_year.desc())).scalars().all()
    colleges = db.execute(select(College.id, College.name).order_by(College.name)).all()
    majors = db.execute(select(Major.id, Major.name, Major.college_id).order_by(Major.name)).all()
    teachers = db.execute(select(TeacherProfile.id, SysUser.real_name).join(
        SysUser, SysUser.id == TeacherProfile.user_id).order_by(SysUser.real_name)).all()
    return ResponseUtil.success({"years": years,
                                 "colleges": [{"id": row.id, "name": row.name} for row in colleges],
                                 "majors": [{"id": row.id, "name": row.name, "college_id": row.college_id}
                                            for row in majors],
                                 "teachers": [{"id": row.id, "name": row.real_name} for row in teachers]})


@admin_router.post("/{material_id}/approve")
def admin_approve(material_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_admin),
                  db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "approve"
    return ResponseUtil.success(_review_material(db, material_id, user, decision, body.comment, body.expected_submission))


@admin_router.post("/{material_id}/reject")
def admin_reject(material_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_admin),
                 db: Session = Depends(get_db)):
    decision = "request_revision" if body.decision == "request_revision" else "reject"
    return ResponseUtil.success(_review_material(db, material_id, user, decision, body.comment, body.expected_submission))
