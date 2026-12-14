"""优秀毕业论文(设计)推优评选与全校优秀展馆 API (G5).

关键不变量:
- 状态流转全部经 state_machine.transition(EXCELLENCE, ...);
- 推优成绩只读 DefenseResult.score(FINAL + PUBLISHED + PASS);
- 展馆全文下载严格遵循 ArchivePackage(ARCHIVED) + ArchiveConsent(FULL_TEXT, 未撤回),
  并写入 ArchiveDownloadLog 审计。
"""
from __future__ import annotations

import hashlib
import io
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessException,
    ConflictException,
    PermissionDeniedException,
    ResourceNotFoundException,
)
from app.core.permissions import CurrentUser, get_current_user, require_admin
from app.core.response import ResponseUtil, page_dict
from app.db.session import get_db
from app.models.business import GraduationCycle
from app.models.defense import (
    ArchiveDownloadLog,
    DefenseResult,
    ExcellenceNomination,
)
from app.models.system import OperationLog, SysFile
from app.modules.excellence.review import (
    blocker,
    candidate_rows,
    describe,
    record_for,
    review_rows,
    thresholds,
    verify_version,
)
from app.modules.excellence.showcase import AWARD_LEVEL_CN, public_item, showcase_rows, verified_awards
from app.shared import state_machine as sm
from app.shared.cycle import academic_year_for
from app.shared.query import filtered, paginate
from app.shared.storage import storage
from app.shared.workflow_notifications import notify_workflow

router = APIRouter(tags=["优秀毕业论文评选与展馆"])


class NominateRequest(BaseModel):
    cycle_id: int
    award_level: str = Field(default="COLLEGE", pattern="^(COLLEGE|UNIVERSITY)$")
    nomination_reason: str = Field(min_length=5, max_length=2000)
    expected_version: str | None = Field(default=None, min_length=64, max_length=64)


class ExcellenceReviewRequest(BaseModel):
    award_level: str | None = Field(default=None, pattern="^(COLLEGE|UNIVERSITY)$")
    comment: str | None = Field(default=None, max_length=500)
    expected_version: str | None = Field(default=None, min_length=64, max_length=64)
    action: Literal["reject", "revoke"] = "reject"


def _nomination_dict(db: Session, nom: ExcellenceNomination) -> dict:
    return describe(record_for(db, nom.cycle_id), thresholds(db))


@router.get("/excellence/eligible")
def list_eligible_students(
    academic_year: str | None = None,
    cycle_id: int | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查重超标者仍展示原因，允许提名与否由写入端复核。"""
    if user.role not in ("TEACHER", "ADMIN"):
        raise PermissionDeniedException("仅指导教师或教务管理员可查看推优候选名单")
    year = academic_year
    if cycle_id is not None:
        cycle = db.get(GraduationCycle, cycle_id)
        if not cycle or (user.role == "TEACHER" and cycle.teacher_id != user.profile_id):
            raise ResourceNotFoundException("候选记录不存在")
        year = cycle.academic_year
    year = year or academic_year_for(db)
    limits = thresholds(db)
    rows, total = paginate(db, candidate_rows(year, limits), page=page, size=page_size, filters=[
        GraduationCycle.teacher_id == user.profile_id if user.role == "TEACHER" else None,
        GraduationCycle.id == cycle_id if cycle_id is not None else None,
    ])
    return ResponseUtil.success({"academic_year": year, "thresholds": limits, **page_dict(
        [describe(row, limits, candidate=True) for row in rows], total, page, page_size)})


@router.post("/excellence/nominate")
def nominate_excellence(
    body: NominateRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """指导教师或教务管理员提名优秀毕业论文(设计)."""
    if user.role not in ("TEACHER", "ADMIN"):
        raise PermissionDeniedException("仅指导教师或教务管理员可提名优秀论文")
    row = record_for(db, body.cycle_id, lock=True)
    if not row or not row.teacher_id:
        raise ResourceNotFoundException("学生毕业流程记录不存在")
    if user.role == "TEACHER" and row.teacher_id != user.profile_id:
        raise PermissionDeniedException("指导教师仅可提名本人指导的学生")
    if len(body.nomination_reason.strip()) < 5:
        raise BusinessException("请填写至少 5 个字的推荐理由")
    limits = thresholds(db)
    verify_version(row, limits, body.expected_version)
    why = blocker(row, limits)
    if why:
        raise BusinessException(why)
    existing = db.get(ExcellenceNomination, row.id, populate_existing=True) if row.id else None
    if existing is not None:
        if existing.status in ("NOMINATED", "APPROVED"):
            raise ConflictException("该生已提交优秀论文提名，请勿重复操作")
        sm.transition(db, sm.EXCELLENCE, existing, "resubmit", user)
        existing.award_level = body.award_level
        existing.final_score = row.score
        existing.plagiarism_rate = row.plagiarism_rate
        existing.teacher_id = row.teacher_id
        existing.reviewed_by = None
        existing.reviewed_at = None
        existing.nomination_reason = body.nomination_reason.strip()
        existing.nominated_by = user.id
        existing.review_comment = None
        nom = existing
    else:
        nom = ExcellenceNomination(
            cycle_id=row.cycle_id,
            student_id=row.student_id,
            teacher_id=row.teacher_id,
            academic_year=row.academic_year,
            award_level=body.award_level,
            final_score=row.score,
            plagiarism_rate=row.plagiarism_rate,
            nomination_reason=body.nomination_reason.strip(),
            nominated_by=user.id,
            status="NOMINATED",
        )
        db.add(nom)
        db.flush()

    notify_workflow(db, admins=True, title="优秀论文提名待终审",
                    content=f"已收到{AWARD_LEVEL_CN[body.award_level]}毕业论文提名，请核对推荐理由和推优资格。",
                    business_type="EXCELLENCE", business_id=nom.id)
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="EXCELLENCE", action="NOMINATE_EXCELLENCE",
        detail=f"提名 cycle#{row.cycle_id} 为{AWARD_LEVEL_CN[body.award_level]}({row.score}分)",
    ))
    db.commit()
    return ResponseUtil.success(_nomination_dict(db, nom), message="已提交优秀论文推优提名")


@router.get("/admin/excellence")
def admin_list_nominations(
    academic_year: str | None = None,
    status: str | None = None,
    award_level: str | None = None,
    record_id: int | None = None,
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    nom = ExcellenceNomination
    limits = thresholds(db)
    stmt = review_rows().where(nom.id.is_not(None)).order_by(nom.updated_at.desc(), nom.id.desc())
    conditions = [
        GraduationCycle.academic_year == academic_year if academic_year else None,
        nom.status == status if status else None,
        nom.award_level == award_level if award_level else None,
        nom.id == record_id if record_id is not None else None,
    ]
    if page is None:
        return ResponseUtil.success([describe(row, limits) for row in db.scalars(filtered(stmt, filters=conditions))])
    rows, total = paginate(db, stmt, page=page, size=page_size, filters=conditions)
    return ResponseUtil.success(page_dict([describe(row, limits) for row in rows], total, page, page_size))


def _review_locked(db: Session, nom_id: int, expected_version: str | None):
    cid = db.scalar(select(ExcellenceNomination.cycle_id).where(ExcellenceNomination.id == nom_id))
    row = record_for(db, cid, lock=True) if cid else None
    if not row or row.id != nom_id:
        raise ResourceNotFoundException("优秀论文提名记录不存在")
    limits = thresholds(db)
    verify_version(row, limits, expected_version)
    return db.get(ExcellenceNomination, nom_id, populate_existing=True), row, limits


@router.post("/admin/excellence/{nom_id}/approve")
def admin_approve_nomination(
    nom_id: int,
    body: ExcellenceReviewRequest = ExcellenceReviewRequest(),
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    nom, row, limits = _review_locked(db, nom_id, body.expected_version)
    if nom.status != "NOMINATED":
        raise ConflictException("该提名已处理，不能重复评定")
    why = blocker(row, limits, review=True)
    if why:
        raise ConflictException(why)
    comment = (body.comment or "").strip() or None
    sm.transition(db, sm.EXCELLENCE, nom, "approve", user, comment=comment)
    if body.award_level:
        nom.award_level = body.award_level
    nom.review_comment = comment
    nom.reviewed_by = user.id

    level_cn = AWARD_LEVEL_CN.get(nom.award_level, nom.award_level)
    notify_workflow(db, student_id=nom.student_id, category="REVIEW_RESULT", title=f"荣获{level_cn}毕业论文（设计）",
                    content="作品题名与奖项已收录至校内展馆，更多信息的公开范围由您在我的归档中选择。",
                    business_type="EXCELLENCE", business_id=nom.id)
    notify_workflow(db, teacher_id=nom.teacher_id, title=f"指导学生获评{level_cn}毕业论文",
                    content=f"您指导的毕业论文已获教务终审通过（{level_cn}），可前往校内展馆查看。",
                    business_type="EXCELLENCE", business_id=nom.id)
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="EXCELLENCE", action="APPROVE_EXCELLENCE",
        detail=f"终审通过优秀论文#{nom.id} ({level_cn})",
    ))
    db.commit()
    return ResponseUtil.success(_nomination_dict(db, nom), message=f"已批准为{level_cn}毕业论文")


@router.post("/admin/excellence/{nom_id}/reject")
def admin_reject_nomination(
    nom_id: int,
    body: ExcellenceReviewRequest,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    nom, _, _ = _review_locked(db, nom_id, body.expected_version)
    action = body.action
    if nom.status != ("APPROVED" if action == "revoke" else "NOMINATED"):
        raise ConflictException("评选状态已变化，请重新核对后选择驳回或撤销")
    reason = (body.comment or "").strip()
    if not reason:
        raise BusinessException("驳回或撤销优秀论文评选必须填写原因")
    sm.transition(db, sm.EXCELLENCE, nom, action, user, comment=reason)
    nom.review_comment = reason
    nom.reviewed_by = user.id
    notify_workflow(db, teacher_id=nom.teacher_id, category="REVIEW_RESULT",
                    title="优秀论文评选已撤销" if action == "revoke" else "推优提名已退回",
                    content=f"教务意见：{reason}", business_type="EXCELLENCE_CANDIDATE", business_id=nom.cycle_id)
    if action == "revoke":
        notify_workflow(db, student_id=nom.student_id, category="REVIEW_RESULT", title="优秀论文评选已撤销",
                        content="作品已从展馆移除，归档授权未变。如需了解详情，请联系教务。",
                        business_type="EXCELLENCE_REVOKED", business_id=nom.id)
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="EXCELLENCE", action="REJECT_EXCELLENCE",
        detail=f"{'撤销' if action == 'revoke' else '驳回'}优秀论文#{nom.id}: {reason}",
    ))
    db.commit()
    return ResponseUtil.success(_nomination_dict(db, nom), message="已更新评选状态")


@router.get("/admin/excellence/export-xlsx")
def export_excellence_xlsx(
    academic_year: str | None = None,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """导出优秀毕业论文(设计)获奖汇总表 Excel(.xlsx)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    year = academic_year or academic_year_for(db)
    limits = thresholds(db)
    verified = verified_awards().with_only_columns(ExcellenceNomination.id).correlate(None)
    rows = db.scalars(
        review_rows().where(GraduationCycle.academic_year == year, ExcellenceNomination.id.in_(verified))
        .order_by(ExcellenceNomination.award_level.desc(), DefenseResult.score.desc())
    ).all()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "优秀毕业论文汇总"
    headers = ["序号", "学年", "获奖级别", "学号", "姓名", "学院", "专业", "课题名称", "指导教师", "终期成绩", "查重率(%)", "推荐理由"]
    ws.append(headers)
    header_fill = PatternFill("solid", fgColor="1B5E4A")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for idx, n in enumerate(rows, 1):
        d = describe(n, limits)
        ws.append([
            idx, d["academic_year"], d["award_level_cn"], d["student_no"], d["student_name"],
            d["college_name"], d["major_name"], d["topic_title"], d["teacher_name"],
            d["final_score"], d["plagiarism_rate"] if d["plagiarism_rate"] is not None else "—",
            d["nomination_reason"],
        ])
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 16
    ws.column_dimensions["H"].width = 34
    ws.column_dimensions["L"].width = 36

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="EXCELLENCE", action="EXPORT_EXCELLENCE_XLSX",
        detail=f"导出{year}学年优秀毕业论文汇总表({len(rows)}篇)",
    ))
    db.commit()
    fname = f"优秀毕业论文汇总表_{year}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@router.get("/excellence/showcase")
def list_showcase(
    academic_year: str | None = None,
    award_level: str | None = None,
    record_id: int | None = None,
    keyword: str | None = Query(default=None, max_length=100),
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=12, ge=1, le=100),
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """全校历届优秀毕业论文(设计)展馆: 所有登录师生可浏览, 全文下载严格受 ArchiveConsent 约束."""
    stmt, c = showcase_rows()
    stmt = stmt.order_by(c.academic_year.desc(), c.id.desc())
    options = dict(
        filters=[c.id == record_id if record_id is not None else None,
                 c.academic_year == academic_year if academic_year else None,
                 c.award_level == award_level if award_level else None],
        keyword=keyword, keyword_fields=[c.topic_title, c.archive_title, c.student_name, c.teacher_name, c.keywords],
    )
    if page is None:
        # 旧客户端不传页码，保留原数组响应，仍由数据库执行相同过滤。
        return ResponseUtil.success([public_item(row) for row in db.scalars(filtered(stmt, **options))])
    rows, total = paginate(db, stmt, page=page, size=page_size, **options)
    return ResponseUtil.success(page_dict([public_item(row) for row in rows], total, page, page_size))


@router.get("/excellence/showcase/{nom_id}/file")
def download_showcase_thesis(
    nom_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """下载优秀展馆论文全文: 仅当已获评优秀 + 已归档 + 学生存在未撤回 FULL_TEXT 授权时放行."""
    stmt, c = showcase_rows()
    work = db.scalar(stmt.where(c.id == nom_id))
    if work is None:
        raise ResourceNotFoundException("该优秀论文展品不存在或尚未公开")
    if not work.package_id:
        raise BusinessException("该作品尚未完成正式归档，暂不可下载全文")

    def denied():
        db.add(ArchiveDownloadLog(package_id=work.package_id, file_id=work.file_id, user_id=user.id, allowed=0))
        db.commit()

    if not work.file_id:
        denied()
        raise PermissionDeniedException("暂无已授权的归档论文全文")
    sf = db.get(SysFile, work.file_id)
    if sf is None:
        denied()
        raise ResourceNotFoundException("归档文件记录不存在")
    path = storage.abs_path(sf.storage_path)
    if not path.is_file():
        denied()
        raise ResourceNotFoundException("归档文件在磁盘上不存在")
    content = path.read_bytes()
    if work.expected_hash and hashlib.sha256(content).hexdigest() != work.expected_hash:
        denied()
        raise ConflictException("文件与归档版本不一致，请联系教务核对")
    db.add(ArchiveDownloadLog(package_id=work.package_id, file_id=sf.id, user_id=user.id, allowed=1))
    db.commit()
    return StreamingResponse(
        io.BytesIO(content),
        media_type=sf.mime_type or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(sf.original_name)}"},
    )
