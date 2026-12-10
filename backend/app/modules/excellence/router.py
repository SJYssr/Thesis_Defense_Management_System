"""优秀毕业论文(设计)推优评选与全校优秀展馆 API (G5).

关键不变量:
- 状态流转全部经 state_machine.transition(EXCELLENCE, ...);
- 推优成绩只读 DefenseResult.score(FINAL + PUBLISHED + PASS);
- 展馆全文下载严格遵循 ArchivePackage(ARCHIVED) + ArchiveConsent(FULL_TEXT, 未撤回),
  并写入 ArchiveDownloadLog 审计。
"""
from __future__ import annotations

import io
from datetime import datetime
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
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.business import GraduationCycle, GraduationMaterial, GraduationTopic
from app.models.defense import (
    ArchiveConsent,
    ArchiveDownloadLog,
    ArchiveFile,
    ArchivePackage,
    DefenseResult,
    ExcellenceNomination,
)
from app.models.enums import ArchiveStatus, ResultStatus
from app.models.system import OperationLog, SysFile
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.shared import state_machine as sm
from app.shared import sysconfig
from app.shared.cycle import academic_year_for
from app.shared.events import push_notification
from app.shared.storage import storage

router = APIRouter(tags=["优秀毕业论文评选与展馆"])

AWARD_LEVEL_CN = {"COLLEGE": "院级优秀", "UNIVERSITY": "校级优秀"}
NOM_STATUS_CN = {"NOMINATED": "待教务终审", "APPROVED": "已评为优秀", "REJECTED": "未通过"}


class NominateRequest(BaseModel):
    cycle_id: int
    award_level: str = Field(default="COLLEGE", pattern="^(COLLEGE|UNIVERSITY)$")
    nomination_reason: str = Field(min_length=5, max_length=2000)


class ExcellenceReviewRequest(BaseModel):
    award_level: str | None = Field(default=None, pattern="^(COLLEGE|UNIVERSITY)$")
    comment: str | None = Field(default=None, max_length=500)


def _thresholds(db: Session) -> tuple[int, float]:
    cfg = sysconfig.get_all(db, use_cache=False)
    min_score = int(cfg.get("excellence_min_score") or 90)
    max_plag = float(cfg.get("excellence_max_plagiarism") or 15)
    return min_score, max_plag


def _latest_final_result(db: Session, cycle_id: int) -> DefenseResult | None:
    return db.scalar(
        select(DefenseResult)
        .where(
            DefenseResult.cycle_id == cycle_id,
            DefenseResult.stage == "FINAL",
            DefenseResult.status == ResultStatus.PUBLISHED.value,
        )
        .order_by(DefenseResult.id.desc())
        .limit(1)
    )


def _nomination_dict(db: Session, nom: ExcellenceNomination, *, include_showcase_meta: bool = False) -> dict:
    sp = db.get(StudentProfile, nom.student_id)
    stu_u = db.get(SysUser, sp.user_id) if sp else None
    tp = db.get(TeacherProfile, nom.teacher_id)
    tea_u = db.get(SysUser, tp.user_id) if tp else None
    cycle = db.get(GraduationCycle, nom.cycle_id)
    topic = db.get(GraduationTopic, cycle.topic_id) if (cycle and cycle.topic_id) else None
    college = db.get(College, sp.college_id) if (sp and sp.college_id) else None
    major = db.get(Major, sp.major_id) if (sp and sp.major_id) else None

    out = {
        "id": nom.id,
        "cycle_id": nom.cycle_id,
        "academic_year": nom.academic_year,
        "student_id": nom.student_id,
        "student_name": stu_u.real_name if stu_u else "—",
        "student_no": sp.student_no if sp else "—",
        "college_name": college.name if college else "—",
        "major_name": major.name if major else "—",
        "teacher_id": nom.teacher_id,
        "teacher_name": tea_u.real_name if tea_u else "—",
        "topic_title": topic.title if topic else "—",
        "award_level": nom.award_level,
        "award_level_cn": AWARD_LEVEL_CN.get(nom.award_level, nom.award_level),
        "final_score": nom.final_score,
        "plagiarism_rate": nom.plagiarism_rate,
        "nomination_reason": nom.nomination_reason,
        "status": nom.status,
        "status_cn": NOM_STATUS_CN.get(nom.status, nom.status),
        "review_comment": nom.review_comment,
        "reviewed_at": nom.reviewed_at.isoformat() if nom.reviewed_at else None,
        "created_at": nom.created_at.isoformat() if nom.created_at else None,
    }
    if include_showcase_meta:
        pkg = db.scalar(
            select(ArchivePackage).where(
                ArchivePackage.cycle_id == nom.cycle_id,
                ArchivePackage.status == ArchiveStatus.ARCHIVED.value,
            )
        )
        consent = None
        if pkg is not None:
            consent = db.scalar(
                select(ArchiveConsent)
                .where(ArchiveConsent.package_id == pkg.id, ArchiveConsent.revoked_at.is_(None))
                .order_by(ArchiveConsent.id.desc())
                .limit(1)
            )
        can_full_text = consent is not None and consent.visibility == "FULL_TEXT"
        can_metadata = consent is not None and consent.visibility in ("METADATA", "FULL_TEXT")
        thesis_file = None
        if can_full_text and pkg is not None:
            af = db.scalar(
                select(ArchiveFile)
                .where(ArchiveFile.package_id == pkg.id)
                .order_by((ArchiveFile.file_role == "THESIS").desc(), ArchiveFile.id.asc())
                .limit(1)
            )
            if af is not None:
                thesis_file = db.get(SysFile, af.file_id)
        out["archive_title"] = (pkg.title if (pkg and pkg.title) else out["topic_title"])
        out["abstract"] = pkg.abstract if (pkg and can_metadata) else None
        out["keywords"] = pkg.keywords if (pkg and can_metadata) else None
        out["consent_visibility"] = consent.visibility if consent else None
        out["full_text_allowed"] = bool(can_full_text and thesis_file is not None)
        out["public_file_name"] = thesis_file.original_name if (can_full_text and thesis_file) else None
    return out


@router.get("/excellence/eligible")
def list_eligible_students(
    academic_year: str | None = None,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """教师/教务查询符合优秀论文推优门槛(终期已发布通过且成绩达标)的候选学生."""
    if user.role not in ("TEACHER", "ADMIN"):
        raise PermissionDeniedException("仅指导教师或教务管理员可查看推优候选名单")
    year = academic_year or academic_year_for(db)
    min_score, max_plag = _thresholds(db)

    stmt = select(GraduationCycle).where(
        GraduationCycle.academic_year == year,
        GraduationCycle.topic_id.is_not(None),
    )
    if user.role == "TEACHER":
        stmt = stmt.where(GraduationCycle.teacher_id == user.profile_id)
    cycles = db.scalars(stmt.order_by(GraduationCycle.id.asc())).all()
    if not cycles:
        return ResponseUtil.success({
            "academic_year": year,
            "thresholds": {"min_score": min_score, "max_plagiarism": max_plag},
            "items": [],
        })

    c_ids = [c.id for c in cycles]
    noms_by_cycle = {
        n.cycle_id: n
        for n in db.scalars(select(ExcellenceNomination).where(ExcellenceNomination.cycle_id.in_(c_ids))).all()
    }
    mat_by_cycle = {
        m.cycle_id: m
        for m in db.scalars(select(GraduationMaterial).where(GraduationMaterial.cycle_id.in_(c_ids))).all()
    }

    items = []
    for c in cycles:
        res = _latest_final_result(db, c.id)
        if res is None or res.decision != "PASS" or res.score is None or res.score < min_score:
            continue
        mat = mat_by_cycle.get(c.id)
        plag = float(mat.plagiarism_rate) if (mat and mat.plagiarism_rate is not None) else None
        plag_ok = plag is None or plag <= max_plag
        sp = db.get(StudentProfile, c.student_id)
        stu_u = db.get(SysUser, sp.user_id) if sp else None
        tp = db.get(TeacherProfile, c.teacher_id) if c.teacher_id else None
        tea_u = db.get(SysUser, tp.user_id) if tp else None
        topic = db.get(GraduationTopic, c.topic_id) if c.topic_id else None
        nom = noms_by_cycle.get(c.id)
        items.append({
            "cycle_id": c.id,
            "student_id": c.student_id,
            "student_name": stu_u.real_name if stu_u else "—",
            "student_no": sp.student_no if sp else "—",
            "teacher_name": tea_u.real_name if tea_u else "—",
            "topic_title": topic.title if topic else "—",
            "final_score": res.score,
            "plagiarism_rate": plag,
            "plagiarism_ok": plag_ok,
            "nomination_id": nom.id if nom else None,
            "nomination_status": nom.status if nom else None,
            "nomination_status_cn": NOM_STATUS_CN.get(nom.status, nom.status) if nom else "未提名",
            "award_level": nom.award_level if nom else None,
            "award_level_cn": AWARD_LEVEL_CN.get(nom.award_level, nom.award_level) if nom else None,
        })
    items.sort(key=lambda x: (x["final_score"] or 0), reverse=True)
    return ResponseUtil.success({
        "academic_year": year,
        "thresholds": {"min_score": min_score, "max_plagiarism": max_plag},
        "items": items,
    })


@router.post("/excellence/nominate")
def nominate_excellence(
    body: NominateRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """指导教师或教务管理员提名优秀毕业论文(设计)."""
    if user.role not in ("TEACHER", "ADMIN"):
        raise PermissionDeniedException("仅指导教师或教务管理员可提名优秀论文")
    cycle = db.get(GraduationCycle, body.cycle_id)
    if cycle is None or cycle.teacher_id is None:
        raise ResourceNotFoundException("学生毕业流程记录不存在")
    if user.role == "TEACHER" and cycle.teacher_id != user.profile_id:
        raise PermissionDeniedException("指导教师仅可提名本人指导的学生")

    min_score, max_plag = _thresholds(db)
    res = _latest_final_result(db, cycle.id)
    if res is None or res.decision != "PASS" or res.score is None:
        raise BusinessException("该生终期答辩正式成绩尚未发布通过，暂不符合推优条件")
    if res.score < min_score:
        raise BusinessException(f"该生终期成绩 {res.score} 分低于推优门槛（{min_score} 分）")

    mat = db.scalar(select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id))
    plag = float(mat.plagiarism_rate) if (mat and mat.plagiarism_rate is not None) else None
    if plag is not None and plag > max_plag:
        raise BusinessException(f"该生查重率 {plag:.1f}% 超过推优上限（{max_plag:g}%）")

    existing = db.scalar(select(ExcellenceNomination).where(ExcellenceNomination.cycle_id == cycle.id))
    if existing is not None:
        if existing.status in ("NOMINATED", "APPROVED"):
            raise ConflictException("该生已提交优秀论文提名，请勿重复操作")
        sm.transition(db, sm.EXCELLENCE, existing, "resubmit", user)
        existing.award_level = body.award_level
        existing.final_score = res.score
        existing.plagiarism_rate = plag
        existing.nomination_reason = body.nomination_reason.strip()
        existing.nominated_by = user.id
        existing.review_comment = None
        nom = existing
    else:
        nom = ExcellenceNomination(
            cycle_id=cycle.id,
            student_id=cycle.student_id,
            teacher_id=cycle.teacher_id,
            academic_year=cycle.academic_year,
            award_level=body.award_level,
            final_score=res.score,
            plagiarism_rate=plag,
            nomination_reason=body.nomination_reason.strip(),
            nominated_by=user.id,
            status="NOMINATED",
        )
        db.add(nom)
        db.flush()

    for admin_uid in db.scalars(select(SysUser.id).where(SysUser.role == "ADMIN", SysUser.status == 1)).all():
        push_notification(
            db, user_id=admin_uid, type="SYSTEM",
            title="新增优秀论文推优提名",
            content=f"已收到{AWARD_LEVEL_CN.get(body.award_level, body.award_level)}毕业论文推优提名#{nom.id}（成绩 {res.score} 分），请教务评审。",
            business_type="EXCELLENCE", business_id=nom.id,
        )
    db.add(OperationLog(
        user_id=user.id, username=user.username, module="EXCELLENCE", action="NOMINATE_EXCELLENCE",
        detail=f"提名 cycle#{cycle.id} 为{AWARD_LEVEL_CN.get(body.award_level, body.award_level)}({res.score}分)",
    ))
    db.commit()
    return ResponseUtil.success(_nomination_dict(db, nom), message="已提交优秀论文推优提名")


@router.get("/admin/excellence")
def admin_list_nominations(
    academic_year: str | None = None,
    status: str | None = None,
    award_level: str | None = None,
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = select(ExcellenceNomination)
    if academic_year:
        stmt = stmt.where(ExcellenceNomination.academic_year == academic_year)
    if status:
        stmt = stmt.where(ExcellenceNomination.status == status)
    if award_level:
        stmt = stmt.where(ExcellenceNomination.award_level == award_level)
    rows = db.scalars(stmt.order_by(ExcellenceNomination.final_score.desc(), ExcellenceNomination.id.desc())).all()
    return ResponseUtil.success([_nomination_dict(db, n) for n in rows])


@router.post("/admin/excellence/{nom_id}/approve")
def admin_approve_nomination(
    nom_id: int,
    body: ExcellenceReviewRequest = ExcellenceReviewRequest(),
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    nom = db.get(ExcellenceNomination, nom_id, with_for_update=True)
    if nom is None:
        raise ResourceNotFoundException("优秀论文提名记录不存在")
    comment = (body.comment or "").strip() or None
    sm.transition(db, sm.EXCELLENCE, nom, "approve", user, comment=comment)
    if body.award_level:
        nom.award_level = body.award_level
    nom.review_comment = comment
    nom.reviewed_by = user.id
    nom.reviewed_at = datetime.now()

    level_cn = AWARD_LEVEL_CN.get(nom.award_level, nom.award_level)
    sp = db.get(StudentProfile, nom.student_id)
    if sp:
        push_notification(
            db, user_id=sp.user_id, type="REVIEW_RESULT",
            title=f"恭喜荣获{level_cn}毕业论文（设计）",
            content=f"您的毕业论文已通过教务终审，获评「{level_cn}毕业论文（设计）」并已收录至全校优秀毕设展馆。",
            business_type="EXCELLENCE", business_id=nom.id,
        )
    tp = db.get(TeacherProfile, nom.teacher_id)
    if tp:
        push_notification(
            db, user_id=tp.user_id, type="SYSTEM",
            title=f"指导学生获评{level_cn}毕业论文",
            content=f"您推荐的优秀论文提名#{nom.id}已获教务终审通过（{level_cn}）。",
            business_type="EXCELLENCE", business_id=nom.id,
        )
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
    nom = db.get(ExcellenceNomination, nom_id, with_for_update=True)
    if nom is None:
        raise ResourceNotFoundException("优秀论文提名记录不存在")
    reason = (body.comment or "").strip()
    if not reason:
        raise BusinessException("驳回或撤销优秀论文评选必须填写原因")
    action = "revoke" if nom.status == "APPROVED" else "reject"
    sm.transition(db, sm.EXCELLENCE, nom, action, user, comment=reason)
    nom.review_comment = reason
    nom.reviewed_by = user.id
    nom.reviewed_at = datetime.now()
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
    rows = db.scalars(
        select(ExcellenceNomination)
        .where(ExcellenceNomination.academic_year == year, ExcellenceNomination.status == "APPROVED")
        .order_by(ExcellenceNomination.award_level.desc(), ExcellenceNomination.final_score.desc())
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
        d = _nomination_dict(db, n)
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
    keyword: str | None = Query(default=None, max_length=100),
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """全校历届优秀毕业论文(设计)展馆: 所有登录师生可浏览, 全文下载严格受 ArchiveConsent 约束."""
    stmt = select(ExcellenceNomination).where(ExcellenceNomination.status == "APPROVED")
    if academic_year:
        stmt = stmt.where(ExcellenceNomination.academic_year == academic_year)
    if award_level:
        stmt = stmt.where(ExcellenceNomination.award_level == award_level)
    rows = db.scalars(
        stmt.order_by(ExcellenceNomination.academic_year.desc(), ExcellenceNomination.final_score.desc(), ExcellenceNomination.id.desc())
    ).all()
    items = [_nomination_dict(db, n, include_showcase_meta=True) for n in rows]
    kw = (keyword or "").strip().lower()
    if kw:
        items = [
            it for it in items
            if kw in (it["topic_title"] or "").lower()
            or kw in (it["student_name"] or "").lower()
            or kw in (it["teacher_name"] or "").lower()
            or kw in (it.get("keywords") or "").lower()
        ]
    return ResponseUtil.success(items)


@router.get("/excellence/showcase/{nom_id}/file")
def download_showcase_thesis(
    nom_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """下载优秀展馆论文全文: 仅当已获评优秀 + 已归档 + 学生存在未撤回 FULL_TEXT 授权时放行."""
    nom = db.get(ExcellenceNomination, nom_id)
    if nom is None or nom.status != "APPROVED":
        raise ResourceNotFoundException("该优秀论文展品不存在或尚未公开")
    pkg = db.scalar(
        select(ArchivePackage).where(
            ArchivePackage.cycle_id == nom.cycle_id,
            ArchivePackage.status == ArchiveStatus.ARCHIVED.value,
        )
    )
    if pkg is None:
        raise BusinessException("该作品尚未完成正式归档，暂不可下载全文")
    consent = db.scalar(
        select(ArchiveConsent)
        .where(ArchiveConsent.package_id == pkg.id, ArchiveConsent.revoked_at.is_(None))
        .order_by(ArchiveConsent.id.desc())
        .limit(1)
    )
    af = db.scalar(
        select(ArchiveFile)
        .where(ArchiveFile.package_id == pkg.id)
        .order_by((ArchiveFile.file_role == "THESIS").desc(), ArchiveFile.id.asc())
        .limit(1)
    )
    if consent is None or consent.visibility != "FULL_TEXT" or af is None:
        db.add(ArchiveDownloadLog(package_id=pkg.id, file_id=af.file_id if af else None, user_id=user.id, allowed=0))
        db.commit()
        raise PermissionDeniedException("作者未授权公开论文全文，仅支持浏览题目与获奖简介")

    sf = db.get(SysFile, af.file_id)
    if sf is None:
        raise ResourceNotFoundException("归档文件记录不存在")
    path = storage.abs_path(sf.storage_path)
    if not path.is_file():
        raise ResourceNotFoundException("归档文件在磁盘上不存在")
    content = path.read_bytes()
    db.add(ArchiveDownloadLog(package_id=pkg.id, file_id=sf.id, user_id=user.id, allowed=1))
    db.commit()
    return StreamingResponse(
        io.BytesIO(content),
        media_type=sf.mime_type or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(sf.original_name)}"},
    )
