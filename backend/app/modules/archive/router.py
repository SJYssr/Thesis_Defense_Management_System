"""毕业成果归档(roadmap P3): 归档包/授权/检索/下载审计/撤回公开.

归档前置校验(全部服务端强制):
1. 该流程正式结论(defense_result, FINAL)已发布且为 PASS
2. 毕业材料审核通过
3. 归档文件来自 sys_file 且记录哈希快照
公开范围默认私有; 学生授权后才可展示元数据或全文; 撤回立即失效。
"""
import csv
import hashlib
import io
import json
import logging
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import CurrentUser, get_current_user, require_admin, require_student
from app.core.response import ResponseUtil, page_dict
from app.db.session import get_db
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationMaterialFile,
    GraduationTopic,
)
from app.models.defense import (
    ArchiveConsent,
    ArchiveDownloadLog,
    ArchiveFile,
    ArchivePackage,
    DefenseAssignment,
    DefenseExaminer,
    DefenseResult,
)
from app.models.enums import ArchiveStatus, BusinessType, ConsentVisibility, ResultStatus
from app.models.system import OperationLog, ReviewRecord, SysFile
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.archive.workflow import approved_files, candidates, package_versions, verify_package
from app.shared import state_machine as sm
from app.shared.batch_review import review_batch
from app.shared.cycle import get_active_cycle, latest_final_result
from app.shared.query import paginate
from app.shared.storage import storage
from app.shared.workflow_notifications import notify_workflow

router = APIRouter(tags=["Archive"])


def _active_consent(db: Session, package_id: int) -> ArchiveConsent | None:
    return db.execute(
        select(ArchiveConsent).where(
            ArchiveConsent.package_id == package_id, ArchiveConsent.revoked_at.is_(None)
        ).order_by(ArchiveConsent.id.desc())
    ).scalars().first()


@dataclass(frozen=True)
class ArchiveView:
    """归档可见性判定结果 —— 先判定, 再决定"构造哪些字段"(D26).

    判定口径(与任务书授权集合一致): 本人 / 导师 / 该流程答辩评委 / 管理员 为"有权查看";
    其余人只有作者显式授权(FULL_TEXT)时才拿到作者身份, 授权 METADATA 只放摘要与关键词。
    """

    is_admin: bool = False
    is_owner: bool = False
    is_supervisor: bool = False
    is_examiner: bool = False
    visibility: str = "PRIVATE"
    consent: ArchiveConsent | None = None

    @property
    def published(self) -> bool:
        return self.visibility == ConsentVisibility.FULL_TEXT.value

    @property
    def meta_public(self) -> bool:
        return self.visibility in (ConsentVisibility.METADATA.value, ConsentVisibility.FULL_TEXT.value)

    @property
    def detail(self) -> bool:
        """作者本人/导师/评委/管理员: 可看成绩与答辩结论."""
        return self.is_admin or self.is_owner or self.is_supervisor or self.is_examiner

    def can_download(self, status: str) -> bool:
        if status == ArchiveStatus.PENDING.value:
            return self.is_admin or self.is_owner
        return status == ArchiveStatus.ARCHIVED.value and (
            self.is_admin or self.is_owner or self.is_supervisor or self.published)

    @property
    def identity(self) -> bool:
        """姓名/学号/学院/专业/导师: 有权者或作者已授权公开全文."""
        return self.detail or self.published

    @property
    def summary(self) -> bool:
        return self.detail or self.meta_public


def _is_examiner(db: Session, cycle_id: int | None, teacher_profile_id: int | None) -> bool:
    """该流程存在答辩场次的评委记录 → 视为有权查看(P1-A §8 同一口径)."""
    if cycle_id is None or teacher_profile_id is None:
        return False
    row = db.execute(
        select(DefenseExaminer.id)
        .join(DefenseAssignment, DefenseAssignment.session_id == DefenseExaminer.session_id)
        .where(DefenseAssignment.cycle_id == cycle_id, DefenseExaminer.teacher_id == teacher_profile_id)
    ).first()
    return row is not None


def _archive_view(db: Session, pkg: ArchivePackage, cycle: GraduationCycle,
                  viewer: CurrentUser | None) -> ArchiveView:
    role = getattr(viewer, "role", None)
    profile_id = getattr(viewer, "profile_id", None)
    consent = _active_consent(db, pkg.id)
    return ArchiveView(
        is_admin=role == "ADMIN",
        is_owner=bool(role == "STUDENT" and profile_id is not None and profile_id == cycle.student_id),
        is_supervisor=bool(role == "TEACHER" and profile_id is not None and profile_id == cycle.teacher_id),
        is_examiner=bool(role == "TEACHER" and _is_examiner(db, cycle.id, profile_id)),
        # 无生效授权即 PRIVATE: PRIVATE 是业务侧的"未公开"取值, 不是 ConsentVisibility 枚举成员
        visibility=consent.visibility if consent else "PRIVATE",
        consent=consent,
    )


# 归档状态中文名唯一真源: 检索/详情/学生自助入口共用, 不允许各接口各写一份
PACKAGE_STATUS_CN = {"PENDING": "待归档", "ARCHIVED": "已归档", "REVOKED": "已撤回"}


def _package_item(db: Session, pkg: ArchivePackage, viewer: CurrentUser | None = None,
                  *, view: ArchiveView | None = None, cycle: GraduationCycle | None = None) -> dict:
    """归档卡片/详情公共构造器.

    D26: 敏感字段(姓名/学号/学院/专业/导师/成绩/答辩结论)**在可见性判定之后**才构造,
    无权者拿到的字典里根本不存在这些键 —— 不是构造完再置空或事后删除。
    """
    cycle = cycle or db.get(GraduationCycle, pkg.cycle_id)
    view = view or _archive_view(db, pkg, cycle, viewer)
    item = {
        "id": pkg.id, "cycle_id": pkg.cycle_id, "academic_year": cycle.academic_year,
        "status": pkg.status,
        "status_cn": PACKAGE_STATUS_CN.get(pkg.status, pkg.status),
        "archived_at": pkg.archived_at.isoformat() if pkg.archived_at else None,
        "topic_title": db.execute(
            select(GraduationTopic.title).where(GraduationTopic.id == cycle.topic_id)
        ).scalar() if cycle.topic_id else None,
        "file_count": db.execute(
            select(func.count(ArchiveFile.id)).where(ArchiveFile.package_id == pkg.id)
        ).scalar(),
        "visibility": view.visibility,
        "visibility_cn": {"METADATA": "公开元数据", "FULL_TEXT": "公开全文", "PRIVATE": "私有"}.get(view.visibility),
    }
    if view.identity:
        stu = db.execute(
            select(SysUser, StudentProfile).join(StudentProfile, StudentProfile.user_id == SysUser.id)
            .where(StudentProfile.id == cycle.student_id)
        ).first()
        item["student_name"] = stu[0].real_name if stu else None
        item["student_no"] = stu[1].student_no if stu else None
        item["college"] = db.execute(
            select(College.name).where(College.id == stu[1].college_id)
        ).scalar() if stu and stu[1].college_id else None
        item["major"] = db.execute(
            select(Major.name).where(Major.id == stu[1].major_id)
        ).scalar() if stu and stu[1].major_id else None
        item["teacher_name"] = db.execute(
            select(SysUser.real_name).join(TeacherProfile, TeacherProfile.user_id == SysUser.id)
            .where(TeacherProfile.id == cycle.teacher_id)
        ).scalar() if cycle.teacher_id else None
    if view.detail:
        result = latest_final_result(db, cycle.id) if pkg.result_id else None
        published = result is not None and result.id == pkg.result_id and result.status == ResultStatus.PUBLISHED.value
        item["result_score"] = result.score if published else None
        item["result_decision"] = result.decision if published else None
        if pkg.status == ArchiveStatus.REVOKED.value:
            item["review_comment"] = db.scalar(
                select(ReviewRecord.comment).where(
                    ReviewRecord.business_type == BusinessType.ARCHIVE_PACKAGE.value,
                    ReviewRecord.business_id == pkg.id, ReviewRecord.action == "REVOKE",
                ).order_by(ReviewRecord.id.desc()).limit(1)
            )
    if view.summary:
        item["title"] = pkg.title
        item["abstract"] = pkg.abstract
        item["keywords"] = pkg.keywords
    return item


# ---------- 归档状态唯一写入口 ----------
# 归档状态的全部规则(源状态 / 目标态 / 角色 / 条件 UPDATE 且 rowcount 必须为 1)、
# archived_at 与 reviewed_at 写入、ReviewRecord(business_type=ARCHIVE_PACKAGE) 留痕
# (含 student_id 由 cycle 反查), 全部由 state_machine.transition(ARCHIVE) 承担;
# 本函数不再持有任何补充逻辑, 只保留签名以免调用点改名。


def archive_transition(db: Session, pkg: ArchivePackage, action: str, actor: CurrentUser, *,
                       comment: str | None = None) -> ArchivePackage:
    """归档状态唯一写入口 = state_machine.transition(ARCHIVE) 的薄封装(D28/§4)."""
    return sm.transition(db, sm.ARCHIVE, pkg, action, actor, comment=comment)


class StudentArchiveFile(BaseModel):
    file_id: int
    file_role: str = Field(default="OTHER", max_length=32)


class ArchiveCreate(BaseModel):
    cycle_id: int
    expected_review: int | None = Field(default=None, ge=0)
    title: str | None = Field(default=None, max_length=255)
    abstract: str | None = None
    keywords: str | None = Field(default=None, max_length=500)
    files: list[StudentArchiveFile] = Field(min_length=1, description='[{"file_id":1,"file_role":"THESIS"}]')


def _validate_archive_eligible(
    db: Session, cycle_id: int, *, lock: bool = False,
) -> tuple[GraduationCycle, DefenseResult]:
    cycle = db.get(GraduationCycle, cycle_id)
    if cycle is None:
        raise ResourceNotFoundException("流程实例不存在")
    # 1. 正式结论已发布且通过
    row = latest_final_result(db, cycle_id, lock=lock)
    material_query = select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle_id)
    if lock:
        material_query = material_query.with_for_update().execution_options(populate_existing=True)
    if row is None or row.status != ResultStatus.PUBLISHED.value:
        raise BusinessException("归档前置条件不满足: 该流程尚无已发布的正式终期答辩结论")
    if row.decision != "PASS":
        raise BusinessException("归档前置条件不满足: 正式答辩结论未通过")
    # 2. 毕业材料审核通过
    material = db.scalar(material_query)
    if material is None or material.status != "APPROVED":
        raise BusinessException("归档前置条件不满足: 毕业材料尚未审核通过")
    return cycle, row


@router.get("/admin/archive-candidates")
def archive_candidates(academic_year: str | None = None, keyword: str | None = None,
                       page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 10,
                       user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    rows, total = candidates(db, academic_year, keyword, page, page_size)
    return ResponseUtil.page(rows, total, page, page_size)


def _notify_student(db: Session, pkg: ArchivePackage, title: str, content: str) -> None:
    notify_workflow(db, student_id=pkg.student_id, title=title, content=content,
                    business_type=BusinessType.ARCHIVE_PACKAGE.value, business_id=pkg.id)


def _notify_archived(db: Session, pkg: ArchivePackage) -> None:
    _notify_student(db, pkg, "毕业成果已归档", "学院已确认归档。可查看成果文件与公开范围，默认保持私有。")


@router.post("/archive-packages")
def create_archive(body: ArchiveCreate, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """提交归档(幂等): 按 cycle_id 取既有记录, 按状态决定复用还是明确报错(D28).

    ArchivePackage 对 cycle_id 唯一, 撤回后再次提交必须复用同一条记录,
    不能再 INSERT(否则 IntegrityError → 500), 也不能悄悄留下两条。
    """
    cycle, result = _validate_archive_eligible(db, body.cycle_id, lock=True)
    pkg = db.execute(
        select(ArchivePackage).where(ArchivePackage.cycle_id == body.cycle_id).with_for_update()
    ).scalars().first()
    verify_package(db, pkg, body.expected_review)
    if pkg is not None:
        if pkg.status == ArchiveStatus.ARCHIVED.value:
            raise BusinessException("该流程已存在有效归档包")
        if pkg.status == ArchiveStatus.PENDING.value:
            raise BusinessException("该流程归档正在处理中, 请勿重复提交")
        if pkg.status != ArchiveStatus.REVOKED.value:  # 未知状态不猜, 交给数据修复
            raise BusinessException(f"归档包状态异常({pkg.status}), 无法重新提交")
    files = _resolve_files(db, cycle, body.files)
    if pkg is not None:
        # REVOKED → 复用同一条记录重新提交(文件快照整体替换)
        db.execute(delete(ArchiveFile).where(ArchiveFile.package_id == pkg.id))
    else:
        pkg = ArchivePackage(cycle_id=body.cycle_id, student_id=cycle.student_id,
                             teacher_id=cycle.teacher_id, status=ArchiveStatus.PENDING.value,
                             created_by=user.id)
        db.add(pkg)
        db.flush()

    pkg.result_id = result.id
    pkg.title = body.title
    pkg.abstract = body.abstract
    pkg.keywords = body.keywords
    pkg.created_by = pkg.created_by or user.id
    # P9-A: 管理端代办路径同样写归属, 否则迁移 0004 的 NOT NULL 会拒绝插入
    pkg.student_id = pkg.student_id or cycle.student_id
    pkg.teacher_id = pkg.teacher_id or cycle.teacher_id
    archive_transition(db, pkg, "submit", user)  # REVOKED → PENDING(新建对象则保持 PENDING)

    for sf, role in files:
        db.add(ArchiveFile(package_id=pkg.id, file_id=sf.id, file_role=role, version=1, sha256=sf.sha256))
    # 归档由管理员一次性提交并批准: 接口本身即 require_admin, 且归档前置条件(结论已发布且通过、
    # 材料已通过)已在 _validate_archive_eligible 中校验, 故同一事务内完成 approve → ARCHIVED。
    archive_transition(db, pkg, "approve", user)
    _recompute_progress(db, cycle.id)
    _notify_archived(db, pkg)
    db.add(OperationLog(user_id=user.id, module="ARCHIVE", action="CREATE_PACKAGE",
                        detail=f"归档流程#{body.cycle_id}, 文件数{len(body.files)}"))
    db.commit()
    return ResponseUtil.success(_package_item(db, pkg, viewer=user), message="归档完成")


# ---------- P9-A 学生自助提交归档 ----------
# 归档不再由管理员一次性 submit+approve 代办: 学生提交 → PENDING, 学院确认 → ARCHIVED。
# 状态写入口仍是 state_machine.transition(ARCHIVE), 本段只负责业务字段、归属与文件校验。

_STUDENT_FILE_LIMIT = 50


class StudentArchiveSubmit(BaseModel):
    expected_cycle_id: int | None = Field(default=None, gt=0)
    expected_review: int | None = Field(default=None, ge=0)
    title: str | None = Field(default=None, max_length=255)
    abstract: str | None = None
    keywords: str | None = Field(default=None, max_length=500)
    files: list[StudentArchiveFile] = Field(min_length=1, description='[{"file_id":1,"file_role":"THESIS"}]')


def _unreferenced_condition():
    """"未被任何业务记录引用"的 SysFile 条件: 逐业务表取反相关 EXISTS。

    用 EXISTS 取反而不是 NOT IN: ai_document.file_id 可空, 子查询一旦出现 NULL,
    NOT IN 会让整条谓词恒为假(文件列表恒空) —— NOT IN 的经典陷阱。
    """
    from app.tasks.file_gc import referenced_exists

    return ~referenced_exists()


def _cycle_archive_file_ids(cycle_id: int):
    materials = (select(GraduationMaterialFile.file_id)
                 .join(GraduationMaterial, GraduationMaterial.id == GraduationMaterialFile.material_id)
                 .where(GraduationMaterial.cycle_id == cycle_id))
    returned = select(ArchiveFile.file_id).join(ArchivePackage).where(
        ArchivePackage.cycle_id == cycle_id, ArchivePackage.status == ArchiveStatus.REVOKED.value)
    return materials.union(returned)


def _eligible_file_condition(cycle_id: int | None):
    free = _unreferenced_condition()
    return free if cycle_id is None else free | SysFile.id.in_(_cycle_archive_file_ids(cycle_id))


def _resolve_files(db: Session, cycle: GraduationCycle, files: list[StudentArchiveFile]) -> list[tuple[SysFile, str]]:
    """学生和管理员代办使用同一文件归属校验。替换旧快照、落库前先验证整组文件。"""
    ids = [item.file_id for item in files]
    if len(set(ids)) != len(ids):
        raise BusinessException("同一文件不能重复归档")
    owner = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == cycle.student_id))
    actual = {f.id: f for f in db.scalars(select(SysFile).where(SysFile.id.in_(ids)).order_by(SysFile.id)
                                          .with_for_update().execution_options(populate_existing=True))}
    eligible = set(db.scalars(select(SysFile.id).where(SysFile.id.in_(ids), _eligible_file_condition(cycle.id))))
    result = []
    for item in files:
        sf = actual.get(item.file_id)
        if sf is None or sf.deleted_at is not None:
            raise ResourceNotFoundException(f"文件#{item.file_id}不存在")
        if not owner or sf.uploader_id != owner:
            raise PermissionDeniedException(f"文件#{item.file_id}不是本人上传，不能用于归档")
        if sf.id not in eligible:
            raise BusinessException(f"文件#{sf.id}已关联其他业务，请选择当前毕业流程的归档文件")
        result.append((sf, item.file_role or "OTHER"))
    return result


@router.get("/student/archive/eligibility")
def student_archive_eligibility(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db),
                               page: Annotated[int, Query(ge=1)] = 1,
                               page_size: Annotated[int, Query(ge=1, le=100)] = _STUDENT_FILE_LIMIT,
                               keyword: str | None = None):
    """学生自助归档入口状态: 能否提交 + 当前归档包 + 可用于归档的本人文件。

    归档前置条件复用 _validate_archive_eligible(不复制判断), 它抛出的中文业务提示直接作为
    reason 回给学生; cycle 口径复用 shared/cycle.get_active_cycle, 不另立"当前学年"判断。
    """
    cycle = get_active_cycle(db, user.profile_id) if user.profile_id is not None else None
    eligible = False
    reason: str | None = None
    pkg: ArchivePackage | None = None
    if cycle is None:
        reason = "当前没有进行中的毕业流程实例"
    else:
        pkg = db.execute(
            select(ArchivePackage).where(ArchivePackage.cycle_id == cycle.id)
        ).scalars().first()
        try:
            _validate_archive_eligible(db, cycle.id)
            eligible = True
        except BusinessException as exc:
            reason = exc.message
    files, file_total = paginate(
        db, select(SysFile).order_by(SysFile.id.desc()), page=page, size=page_size,
        filters=[SysFile.uploader_id == user.id, SysFile.deleted_at.is_(None),
                 _eligible_file_condition(cycle.id if cycle else None)],
        keyword=keyword, keyword_fields=[SysFile.original_name],
    )
    return ResponseUtil.success({
        "eligible": eligible,
        "review_version": package_versions(db, [pkg.id]).get(pkg.id, 0) if pkg else 0,
        "suggested": {
            "title": db.scalar(select(GraduationTopic.title).where(GraduationTopic.id == cycle.topic_id)),
            "files": approved_files(db, [cycle.id]).get(cycle.id, []),
        } if eligible and cycle and not pkg else None,
        "reason": reason,
        "cycle_id": cycle.id if cycle is not None else None,
        "academic_year": cycle.academic_year if cycle is not None else None,
        "package_id": pkg.id if pkg is not None else None,
        "package_status": pkg.status if pkg is not None else None,
        "package_status_cn": PACKAGE_STATUS_CN.get(pkg.status) if pkg is not None else None,
        "file_total": file_total,
        "files": [{
            "file_id": f.id,
            "original_name": f.original_name,
            "size": f.size,
            "extension": f.extension,
            "uploaded_at": f.created_at.isoformat() if f.created_at else None,
        } for f in files],
    })


@router.post("/student/archive/packages")
def submit_archive_package(body: StudentArchiveSubmit, user: CurrentUser = Depends(require_student),
                           db: Session = Depends(get_db)):
    """学生提交归档: 只 submit(→PENDING), 不自动 approve; 学院确认后才是 ARCHIVED。

    幂等口径沿用 create_archive: 按 cycle_id 取既有记录 with_for_update(), 按状态决定
    复用还是明确报错 —— 撤回后重新提交复用同一条(cycle_id 唯一), 不允许留下两条。
    校验顺序: 归属/前置条件/包状态/文件归属全部先过, 最后才迁移状态(先校验后迁移)。
    包状态先于文件归属, 避免对一个已归档流程回显他人文件是否存在。
    """
    if user.profile_id is None:
        raise PermissionDeniedException("当前账号没有学生档案, 无法提交归档")
    cycle = get_active_cycle(db, user.profile_id)
    if cycle is None:
        raise BusinessException("当前没有进行中的毕业流程实例, 无法提交归档")
    if cycle.student_id != user.profile_id:
        raise PermissionDeniedException("只能提交本人的归档")
    if body.expected_cycle_id is not None and cycle.id != body.expected_cycle_id:
        raise ConflictException("毕业流程已切换，请重新核对归档材料")
    cycle, result = _validate_archive_eligible(db, cycle.id, lock=True)

    pkg = db.execute(
        select(ArchivePackage).where(ArchivePackage.cycle_id == cycle.id).with_for_update()
    ).scalars().first()
    verify_package(db, pkg, body.expected_review)
    if pkg is not None:
        if pkg.status == ArchiveStatus.ARCHIVED.value:
            raise BusinessException("该流程已完成归档")
        if pkg.status == ArchiveStatus.PENDING.value:
            raise BusinessException("归档申请审核中, 请勿重复提交")
        if pkg.status != ArchiveStatus.REVOKED.value:  # 未知状态不猜, 交给数据修复
            raise BusinessException(f"归档包状态异常({pkg.status}), 无法重新提交")
    resolved = _resolve_files(db, cycle, body.files)

    if pkg is None:
        # 新建推迟到文件校验之后: 否则校验失败会在 session 里留下一个空 PENDING 包
        pkg = ArchivePackage(cycle_id=cycle.id, student_id=user.profile_id,
                             teacher_id=cycle.teacher_id, status=ArchiveStatus.PENDING.value,
                             created_by=user.id)
        db.add(pkg)
        db.flush()

    else:
        # 旧快照参与归属判定，须在新文件校验全部通过后才替换。
        db.execute(delete(ArchiveFile).where(ArchiveFile.package_id == pkg.id))

    pkg.result_id = result.id
    pkg.title = body.title
    pkg.abstract = body.abstract
    pkg.keywords = body.keywords
    # P9-A: 写归属, 状态机的 STUDENT 归属校验由此生效(此前无列可用)
    pkg.student_id = user.profile_id
    pkg.teacher_id = cycle.teacher_id
    pkg.created_by = pkg.created_by or user.id
    archive_transition(db, pkg, "submit", user)  # 只到 PENDING, 不 approve

    for sf, role in resolved:
        db.add(ArchiveFile(package_id=pkg.id, file_id=sf.id, file_role=role,
                           version=1, sha256=sf.sha256))
    db.add(OperationLog(user_id=user.id, username=user.username, module="ARCHIVE", action="SUBMIT_PACKAGE",
                        detail=f"归档流程#{cycle.id}, 文件数{len(resolved)}"))
    notify_workflow(db, admins=True, title="有新的归档申请", content=f"{cycle.academic_year} 学年有一份毕业成果待确认。",
                    business_type=BusinessType.ARCHIVE_PACKAGE.value, business_id=pkg.id)
    db.commit()
    return ResponseUtil.success(_package_item(db, pkg, viewer=user), message="归档申请已提交, 等待学院确认")


def _keyword_condition(keyword: str, identity_visible):
    """关键字条件(D33): 题目名恒可搜; 姓名/学号只对"能看见作者身份"的行生效(D26 同口径)."""
    pattern = f"%{keyword}%"
    title_hit = ArchivePackage.cycle_id.in_(
        select(GraduationCycle.id).where(GraduationCycle.topic_id.in_(
            select(GraduationTopic.id).where(GraduationTopic.title.ilike(pattern))))
    )
    name_hit = ArchivePackage.cycle_id.in_(
        select(GraduationCycle.id)
        .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(or_(SysUser.real_name.ilike(pattern), SysUser.username.ilike(pattern),
                   StudentProfile.student_no.ilike(pattern)))
    )
    if identity_visible is None:  # 管理员: 不设限
        return or_(title_hit, name_hit)
    return or_(title_hit, and_(identity_visible, name_hit))


@router.get("/archive-packages")
def search_packages(academic_year: str | None = None, college_id: int | None = None, major_id: int | None = None,
                    teacher_id: int | None = None, keyword: str | None = None,
                    status: Literal["PENDING", "ARCHIVED", "REVOKED"] | None = None,
                    mine: bool = False, public_only: bool = False, include_summary: bool = False,
                    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                    user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """检索归档: 权限过滤 + 条件筛选全部在 SQL 层完成, 之后才分页(docs §1.2/§5, D33).

    total 是"过滤之后"的总数, 与 items 口径一致; 不允许先取一页再在内存里过滤关键字
    (那样命中落在后面几页时会返回空列表却写着 total=N)。
    """
    conds = []
    full_text_ids = select(ArchiveConsent.package_id).where(
        ArchiveConsent.revoked_at.is_(None),
        ArchiveConsent.visibility == ConsentVisibility.FULL_TEXT.value,
    )
    identity_visible = None
    if user.role == "ADMIN":
        pass
    elif user.role == "STUDENT":
        # 本人全部 + 已公开(任意明)他人
        public_ids = select(ArchiveConsent.package_id).where(ArchiveConsent.revoked_at.is_(None))
        own_ids = select(GraduationCycle.id).where(GraduationCycle.student_id == user.profile_id)
        own = ArchivePackage.cycle_id.in_(own_ids)
        if mine:
            conds.append(own)
        elif public_only:
            conds.extend([~own, ArchivePackage.id.in_(public_ids), ArchivePackage.status == ArchiveStatus.ARCHIVED.value])
        else:
            conds.append(own | ArchivePackage.id.in_(public_ids))
        identity_visible = ArchivePackage.cycle_id.in_(own_ids) | ArchivePackage.id.in_(full_text_ids)
    else:  # TEACHER: 本人指导学生 + 本人任评委的场次 + 已公开
        public_ids = select(ArchiveConsent.package_id).where(ArchiveConsent.revoked_at.is_(None))
        own_ids = select(GraduationCycle.id).where(GraduationCycle.teacher_id == user.profile_id)
        examiner_ids = select(DefenseAssignment.cycle_id).join(
            DefenseExaminer, DefenseExaminer.session_id == DefenseAssignment.session_id
        ).where(DefenseExaminer.teacher_id == user.profile_id)
        conds.append(ArchivePackage.cycle_id.in_(own_ids)
                     | ArchivePackage.cycle_id.in_(examiner_ids)
                     | ArchivePackage.id.in_(public_ids))
        identity_visible = (ArchivePackage.cycle_id.in_(own_ids)
                            | ArchivePackage.cycle_id.in_(examiner_ids)
                            | ArchivePackage.id.in_(full_text_ids))

    if academic_year:
        conds.append(GraduationCycle.academic_year == academic_year)
    if college_id:
        conds.append(GraduationCycle.id.in_(
            select(GraduationCycle.id)
            .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
            .where(StudentProfile.college_id == college_id)
        ))
    if major_id:
        conds.append(GraduationCycle.id.in_(
            select(GraduationCycle.id)
            .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
            .where(StudentProfile.major_id == major_id)
        ))
    if teacher_id:
        conds.append(GraduationCycle.teacher_id == teacher_id)
    text = (keyword or "").strip()
    if text:
        conds.append(_keyword_condition(text, identity_visible))

    stmt = (select(ArchivePackage.id)
            .join(GraduationCycle, GraduationCycle.id == ArchivePackage.cycle_id)
            .order_by(ArchivePackage.id.desc()))
    filters = [*conds, ArchivePackage.status == status] if status else conds
    ids, total = paginate(db, stmt, page=page, size=page_size, filters=filters)
    # 先取所展示版本，再取快照。两次读取之间如发生重交，写入只能因版本过期而被拒。
    admin = user.role == "ADMIN"
    versions = package_versions(db, ids) if admin else {}
    rows = db.scalars(select(ArchivePackage).where(ArchivePackage.id.in_(ids))
                      .order_by(ArchivePackage.id.desc()).execution_options(populate_existing=True)) if ids else []
    items = []
    for pkg in rows:
        item = _package_item(db, pkg, viewer=user)
        if admin:
            item["review_version"] = versions.get(pkg.id, 0)
        items.append(item)
    data = page_dict(items, total, page, page_size)
    if admin and include_summary:
        data["pending_total"] = total if status == ArchiveStatus.PENDING.value else db.scalar(
            select(func.count()).select_from(ArchivePackage)
            .join(GraduationCycle, GraduationCycle.id == ArchivePackage.cycle_id)
            .where(*conds, ArchivePackage.status == ArchiveStatus.PENDING.value))
    return ResponseUtil.success(data)


@router.get("/archive-packages/{package_id}")
def package_detail(package_id: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    version = package_versions(db, [package_id]).get(package_id, 0) if user and user.role == "ADMIN" else None
    pkg = db.get(ArchivePackage, package_id, populate_existing=True)
    if pkg is None:
        raise ResourceNotFoundException("归档包不存在")
    cycle = db.get(GraduationCycle, pkg.cycle_id)
    view = _archive_view(db, pkg, cycle, user)
    item = _package_item(db, pkg, viewer=user, view=view, cycle=cycle)
    files = db.execute(
        select(ArchiveFile, SysFile).join(SysFile, SysFile.id == ArchiveFile.file_id)
        .where(ArchiveFile.package_id == package_id)
    ).all()
    # 文件清单与敏感字段同一口径: 有权者(本人/导师/评委/管理员)或作者已授权公开全文
    if version is not None:
        item["review_version"] = version
    item["can_download"] = view.can_download(pkg.status)
    item["files"] = [{
        "id": af.id, "file_id": f.id, "file_role": af.file_role, "sha256": af.sha256,
        "original_name": f.original_name, "size": f.size,
        **({"reusable": f.uploader_id == user.id and f.deleted_at is None} if view.is_owner else {}),
        "url": f"/api/v1/archive-files/{af.id}/download",
    } for af, f in files] if (view.detail or view.published) else []
    return ResponseUtil.success(item)


class ConsentRequest(BaseModel):
    visibility: str = Field(pattern="^(METADATA|FULL_TEXT)$")


@router.post("/archive-packages/{package_id}/consent")
def grant_consent(package_id: int, body: ConsentRequest, user: CurrentUser = Depends(require_student),
                  db: Session = Depends(get_db)):
    """学生本人授权公开; 重新授权时旧授权自动失效."""
    pkg = db.get(ArchivePackage, package_id, with_for_update=True)
    if pkg is None:
        raise ResourceNotFoundException("归档包不存在")
    cycle = db.get(GraduationCycle, pkg.cycle_id)
    if cycle.student_id != user.profile_id:
        raise PermissionDeniedException("仅成果作者本人可设置公开范围")
    if pkg.status != ArchiveStatus.ARCHIVED.value:
        raise BusinessException("归档确认后才能设置公开范围")
    old = _active_consent(db, package_id)
    if old is not None:
        old.revoked_at = datetime.now()
    db.add(ArchiveConsent(package_id=package_id, student_user_id=user.id,
                          visibility=body.visibility, consented_at=datetime.now()))
    db.add(OperationLog(user_id=user.id, username=user.username, module="ARCHIVE", action="GRANT_CONSENT",
                        detail=f"归档包#{package_id}公开范围：{body.visibility}"))
    db.commit()
    return ResponseUtil.success({"visibility": body.visibility}, message="公开授权已生效")


@router.delete("/archive-packages/{package_id}/consent")
def revoke_consent(package_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    """与授权使用同一归档包行锁，避免改权限期间撤回到旧授权。"""
    pkg = db.get(ArchivePackage, package_id, with_for_update=True, populate_existing=True)
    if pkg is None:
        raise ResourceNotFoundException("归档包不存在")
    cycle = db.get(GraduationCycle, pkg.cycle_id)
    if cycle.student_id != user.profile_id:
        raise PermissionDeniedException("仅成果作者本人可撤回公开")
    consent = _active_consent(db, package_id)
    if consent is None:
        raise BusinessException("当前没有生效的公开授权")
    consent.revoked_at = datetime.now()
    db.add(OperationLog(user_id=user.id, username=user.username, module="ARCHIVE", action="REVOKE_CONSENT",
                        detail=f"撤回归档包#{package_id}公开授权"))
    db.commit()
    return ResponseUtil.success(message="公开授权已撤回")


@router.get("/archive-files/{archive_file_id}/download")
def download_archive_file(archive_file_id: int, user: CurrentUser = Depends(get_current_user),
                          db: Session = Depends(get_db)):
    af = db.get(ArchiveFile, archive_file_id)
    if af is None:
        raise ResourceNotFoundException("归档文件不存在")
    pkg = db.get(ArchivePackage, af.package_id)
    sf = db.get(SysFile, af.file_id)

    cycle = db.get(GraduationCycle, pkg.cycle_id)
    allowed = (sf is not None and sf.deleted_at is None
               and _archive_view(db, pkg, cycle, user).can_download(pkg.status))

    db.add(ArchiveDownloadLog(package_id=pkg.id, file_id=af.file_id, user_id=user.id, allowed=1 if allowed else 0))
    db.commit()
    if not allowed:
        raise PermissionDeniedException("无权下载该归档文件(需作者或全文明授权)")
    path = storage.abs_path(sf.storage_path)
    if not path.exists():
        raise ResourceNotFoundException("文件已丢失")
    return FileResponse(path, filename=sf.original_name)


@router.get("/archive-files/{archive_file_id}/preview")
def preview_archive_file(archive_file_id: int, user: CurrentUser = Depends(get_current_user),
                         db: Session = Depends(get_db), pdf_page: Annotated[int | None, Query(ge=1)] = None):
    from app.modules.file.router import build_file_preview, pdf_page_response

    af = db.get(ArchiveFile, archive_file_id)
    if af is None:
        raise ResourceNotFoundException("归档文件不存在")
    pkg = db.get(ArchivePackage, af.package_id)
    sf = db.get(SysFile, af.file_id)
    cycle = db.get(GraduationCycle, pkg.cycle_id)
    allowed = (sf is not None and sf.deleted_at is None
               and _archive_view(db, pkg, cycle, user).can_download(pkg.status))
    if not allowed:
        raise PermissionDeniedException("无权预览该归档文件(需作者或全文明授权)")
    if pdf_page is not None:
        return pdf_page_response(sf, pdf_page)
    return ResponseUtil.success(build_file_preview(sf, inline_path=f"/archive-files/{af.id}/inline"))


@router.get("/archive-files/{archive_file_id}/inline")
def inline_archive_file(archive_file_id: int, user: CurrentUser = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    from app.modules.file.router import build_inline_response

    af = db.get(ArchiveFile, archive_file_id)
    if af is None:
        raise ResourceNotFoundException("归档文件不存在")
    pkg = db.get(ArchivePackage, af.package_id)
    sf = db.get(SysFile, af.file_id)
    cycle = db.get(GraduationCycle, pkg.cycle_id)
    allowed = (sf is not None and sf.deleted_at is None
               and _archive_view(db, pkg, cycle, user).can_download(pkg.status))
    if not allowed:
        raise PermissionDeniedException("无权预览该归档文件(需作者或全文明授权)")
    return build_inline_response(sf)


def _safe_zip_name(name: str, fallback: str = "file") -> str:
    clean = re.sub(r"[\\/:*?\"<>|\r\n]+", "_", str(name or "").strip()).strip(".")
    return clean[:120] or fallback


@router.get("/archive-packages/{package_id}/export-zip")
def export_archive_package_zip(
    package_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按归档状态和下载权限打包 ZIP。待归档仅限本人和管理员。

    已归档时本人、导师和管理员可下载，其他登录用户需要作者的全文授权。
    本人、导师和管理员还会打包可用的过程材料。缺失的原文件会被跳过，
    请对照归档文件列表和 SHA256SUMS.txt 核实完整性。
    """
    from app.models.business import FinalDefense, GuidanceRecord, MidtermReport, OpeningReport, TaskBook
    from app.modules.taskbook.router import build_task_book_docx

    pkg = db.get(ArchivePackage, package_id)
    if pkg is None:
        raise ResourceNotFoundException("归档包不存在")
    cycle = db.get(GraduationCycle, pkg.cycle_id)
    view = _archive_view(db, pkg, cycle, user)
    if not view.can_download(pkg.status):
        raise PermissionDeniedException("无权打包下载该归档包")

    meta = _package_item(db, pkg, user, view=view, cycle=cycle)
    buf = io.BytesIO()
    checksums: list[str] = []

    def _add_bytes(zf: zipfile.ZipFile, arcname: str, data: bytes, expected_sha: str | None = None) -> None:
        zf.writestr(arcname, data)
        actual = hashlib.sha256(data).hexdigest()
        note = ""
        if expected_sha:
            note = "  [校验一致]" if actual.lower() == expected_sha.lower() else f"  [快照不匹配 expected={expected_sha}]"
        checksums.append(f"{actual}  {arcname}{note}")

    def _add_report(zf: zipfile.ZipFile, prefix: str, original: SysFile | None) -> None:
        if not original or original.deleted_at:
            return
        path = storage.abs_path(original.storage_path)
        if path.is_file():
            name = _safe_zip_name(original.original_name, f"file_{original.id}")
            _add_bytes(zf, f"02_过程材料/{prefix}_{name}", path.read_bytes(), expected_sha=original.sha256)

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _add_bytes(zf, "01_归档摘要与元数据.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))

        # 公开论文不公开过程记录。仅有评委席位也不能借公开 ZIP 查看私有任务书或周报。
        if (view.is_owner or view.is_admin or view.is_supervisor) and cycle is not None:
            tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id)).scalar_one_or_none()
            if tb and tb.status in ("ISSUED", "ACKNOWLEDGED") and tb.file_id:
                _add_report(zf, "毕业设计任务书", db.get(SysFile, tb.file_id))
            elif tb and tb.status in ("ISSUED", "ACKNOWLEDGED"):
                try:
                    _add_bytes(zf, "02_过程材料/毕业设计任务书.docx", build_task_book_docx(db, cycle, tb))
                except Exception:  # noqa: BLE001
                    pass

            for label, model, fields in (
                ("开题报告", OpeningReport, ("title", "research_background", "research_significance", "research_content", "research_method", "technical_route", "schedule_plan", "references")),
                ("中期报告", MidtermReport, ("progress_description", "completed_content", "remaining_content", "existing_problems", "next_plan")),
                ("终期答辩材料", FinalDefense, ("summary", "innovation", "technical_solution", "test_result")),
            ):
                rep = db.execute(select(model).where(model.cycle_id == cycle.id)).scalar_one_or_none()
                if rep is not None and rep.file_id:
                    if rep.status == "APPROVED" and rep.student_id == cycle.student_id:
                        _add_report(zf, f"{label}_v{rep.current_version}", db.get(SysFile, rep.file_id))
                    continue
                if rep is not None:
                    lines = [f"# {label} (v{rep.current_version} / 状态: {rep.status})", ""]
                    for f in fields:
                        val = getattr(rep, f, None)
                        if val:
                            lines.extend([f"## {f}", str(val), ""])
                    _add_bytes(zf, f"02_过程材料/{label}_v{rep.current_version}.txt", "\n".join(lines).encode("utf-8"))

            guidances = db.execute(
                select(GuidanceRecord).where(GuidanceRecord.cycle_id == cycle.id).order_by(GuidanceRecord.guidance_date.asc(), GuidanceRecord.id.asc())
            ).scalars().all()
            if guidances:
                ids = [g.file_id for g in guidances if g.file_id]
                originals = {f.id: f for f in db.scalars(select(SysFile).where(SysFile.id.in_(ids)))} if ids else {}
                g_lines = [f"共 {len(guidances)} 条过程指导记录", ""]
                for g in guidances:
                    g_lines.append(f"[第{g.week_no}周 | {g.guidance_date} | {g.mode} | {g.status}]")
                    if g.file_id and g.file_id in originals:
                        original = originals[g.file_id]
                        _add_report(zf, f"周报/第{g.week_no}周_{g.id}", original)
                        g_lines.append(f"周报原件：{original.original_name}")
                    else:
                        g_lines.append(f"学生进展：{g.student_summary or '无'}")
                    g_lines.append(f"导师意见：{g.teacher_feedback or '待批阅'}")
                    g_lines.append("-" * 40)
                _add_bytes(zf, "02_过程材料/过程指导记录汇总.txt", "\n".join(g_lines).encode("utf-8"))

        # 归档原文件
        archive_files = db.execute(
            select(ArchiveFile, SysFile).join(SysFile, SysFile.id == ArchiveFile.file_id)
            .where(ArchiveFile.package_id == pkg.id).order_by(ArchiveFile.id.asc())
        ).all()
        for idx, (af, sf) in enumerate(archive_files, 1):
            path = storage.abs_path(sf.storage_path)
            if not path.exists():
                continue
            safe_name = _safe_zip_name(sf.original_name, f"file_{sf.id}")
            _add_bytes(zf, f"03_归档原文件/{idx:02d}_{af.file_role}_{safe_name}", path.read_bytes(), expected_sha=af.sha256)
            db.add(ArchiveDownloadLog(package_id=pkg.id, file_id=af.file_id, user_id=user.id, allowed=1))

        zf.writestr("SHA256SUMS.txt", ("\n".join(checksums) + "\n").encode("utf-8"))

    db.add(OperationLog(
        user_id=user.id, username=user.username, module="ARCHIVE", action="EXPORT_ARCHIVE_ZIP",
        detail=f"打包导出归档包#{pkg.id}",
    ))
    db.commit()

    buf.seek(0)
    zip_name = _safe_zip_name(f"毕业归档包_{meta.get('academic_year') or ''}_{meta.get('student_no') or pkg.id}_{meta.get('student_name') or ''}.zip", f"archive_{pkg.id}.zip")
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(zip_name)}"},
    )


logger = logging.getLogger(__name__)


def _recompute_progress(db: Session, cycle_id: int | None) -> None:
    """归档域状态变化后重算该学生进度(D74); 与 defense/service.py 同一口径."""
    if cycle_id is None:
        return
    cycle = db.get(GraduationCycle, cycle_id)
    if cycle is None:
        logger.warning("D74 重算跳过: cycle#%s 不存在", cycle_id)
        return
    from app.shared.progress import ProgressService

    ProgressService.recompute(db, cycle.student_id, cycle_id=cycle.id)


@router.post("/archive-packages/{package_id}/revoke")
def revoke_package(package_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db),
                   expected_review: int | None = None):
    """管理员撤回归档: 归档记录保留, 撤回公开授权(roadmap P3: 保留下载审计和撤回公开入口)."""
    pkg = _locked_package(db, package_id, expected_review)
    if pkg.status != ArchiveStatus.ARCHIVED.value:
        raise BusinessException("仅已归档状态可撤回")
    archive_transition(db, pkg, "revoke", user, comment="管理员撤回归档")
    consent = _active_consent(db, package_id)
    if consent is not None:
        consent.revoked_at = datetime.now()
    db.add(OperationLog(user_id=user.id, module="ARCHIVE", action="REVOKE_PACKAGE", detail=f"撤回归档包#{package_id}"))
    # D74: 归档是"是否毕业"的第三个判定输入, 撤回后必须重算(否则 completed_at 残留)
    _recompute_progress(db, pkg.cycle_id)
    _notify_student(db, pkg, "毕业成果归档已撤回", "原公开授权已失效，请核对归档材料，并与学院确认重新提交的要求。")
    db.commit()
    return ResponseUtil.success(message="归档已撤回, 公开授权同步失效")


def _locked_package(db: Session, package_id: int, expected_review: int | None) -> ArchivePackage:
    pkg = db.get(ArchivePackage, package_id, with_for_update=True, populate_existing=True)
    if pkg is None:
        raise ResourceNotFoundException("归档包不存在")
    verify_package(db, pkg, expected_review)
    return pkg


class ArchiveReturn(BaseModel):
    expected_review: int | None = Field(default=None, ge=0)
    comment: str = Field(min_length=1, max_length=1000)


@router.post("/archive-packages/{package_id}/return")
def return_package(package_id: int, body: ArchiveReturn, user: CurrentUser = Depends(require_admin),
                   db: Session = Depends(get_db)):
    """待确认申请退回后，学生可在同一归档包上修改并重新提交。"""
    pkg = _locked_package(db, package_id, body.expected_review)
    if not body.comment.strip():
        raise BusinessException("请填写具体的退回意见")
    if pkg.status != ArchiveStatus.PENDING.value:
        raise BusinessException("仅待确认的申请可退回修改")
    archive_transition(db, pkg, "revoke", user, comment=body.comment.strip())
    _notify_student(db, pkg, "归档申请已退回", "请按学院意见修改后重新提交。 " + body.comment.strip()[:200])
    db.commit()
    return ResponseUtil.success(message="归档申请已退回修改")


class ArchiveApprove(BaseModel):
    expected_review: int | None = Field(default=None, ge=0)
    comment: str | None = Field(default=None, max_length=1000, description="确认意见(纯文本)")


class BatchArchiveApprove(BaseModel):
    expected_reviews: dict[int, int] | None = None
    package_ids: list[int] = Field(min_length=1, max_length=100)
    comment: str | None = Field(default=None, max_length=1000)


def _approve(db: Session, package_id: int, user: CurrentUser, comment: str | None,
             expected_review: int | None) -> ArchivePackage:
    cycle_id = db.scalar(select(ArchivePackage.cycle_id).where(ArchivePackage.id == package_id))
    if cycle_id is None:
        raise ResourceNotFoundException("归档包不存在")
    # 与学生重交保持相同加锁顺序，资格和包版本均在锁内复核。
    _, result = _validate_archive_eligible(db, cycle_id, lock=True)
    pkg = _locked_package(db, package_id, expected_review)
    pkg.result_id = result.id
    archive_transition(db, pkg, "approve", user, comment=comment)
    _recompute_progress(db, pkg.cycle_id)
    _notify_archived(db, pkg)
    return pkg


@router.post("/archive-packages/batch-approve")
def batch_approve_packages(
    body: BatchArchiveApprove,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """教务批量确认归档包(逐条复核归档资格、走状态机并重算毕业进度)."""
    def approve(pid: int):
        if body.expected_reviews is not None and pid not in body.expected_reviews:
            raise ConflictException("请重新查看归档申请后再确认")
        expected = body.expected_reviews[pid] if body.expected_reviews is not None else None
        _approve(db, pid, user, body.comment, expected)

    succeeded, errors = review_batch(db, body.package_ids, approve, action="归档确认")
    if succeeded:
        db.add(OperationLog(
            user_id=user.id, username=user.username, module="ARCHIVE", action="BATCH_APPROVE_PACKAGE",
            detail=f"批量确认归档包 {len(succeeded)} 个: {succeeded[:20]}",
        ))
    db.commit()
    return ResponseUtil.success(
        {"succeeded": succeeded, "failed": len(errors), "errors": errors},
        message=f"批量确认完成：成功 {len(succeeded)} 个，失败 {len(errors)} 个",
    )


@router.post("/archive-packages/{package_id}/approve")
def approve_package(package_id: int, body: ArchiveApprove | None = None,
                    user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """学院确认归档: PENDING → ARCHIVED(学生自助提交后的唯一生效动作).

    非法源状态交给状态机抛 40003(不在这里另写 if); 归档是"是否毕业"的判定输入之一,
    确认后必须重算进度, 否则 GraduationProcess.completed_at 不会落值(D74)。
    """
    pkg = _approve(db, package_id, user, body.comment if body else None, body.expected_review if body else None)
    db.add(OperationLog(user_id=user.id, username=user.username, module="ARCHIVE", action="APPROVE_PACKAGE",
                        detail=f"确认归档包#{package_id}"))
    db.commit()
    return ResponseUtil.success(_package_item(db, pkg, viewer=user), message="归档已确认")


@router.get("/archive-packages/export/list")
def export_list(user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    """管理员导出全量归档清单 CSV，含各学年及各状态，不沿用列表页筛选。"""
    rows = db.execute(
        select(ArchivePackage, GraduationCycle).join(GraduationCycle, GraduationCycle.id == ArchivePackage.cycle_id)
        .order_by(ArchivePackage.id.desc())
    ).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["归档ID", "学年", "学号", "姓名", "题目", "导师", "状态", "公开范围", "归档时间"])
    for pkg, cycle in rows:
        item = _package_item(db, pkg, viewer=user)
        writer.writerow([pkg.id, cycle.academic_year, item["student_no"], item["student_name"],
                         item["topic_title"], item["teacher_name"], item["status_cn"],
                         item["visibility_cn"], item["archived_at"]])
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="ARCHIVE", action="EXPORT_ARCHIVE_LIST_CSV",
        detail=f"导出归档清册CSV({len(rows)}条)",
    ))
    db.commit()
    buf.seek(0)
    return StreamingResponse(
        iter(["\ufeff" + buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=archive_list.csv"},
    )
