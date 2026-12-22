"""Guidance 模块: 过程指导记录 / 周报打卡、导师批阅确认及教务统计."""
from __future__ import annotations

import io
from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import (
    CurrentUser,
    get_current_user,
    require_admin,
    require_student,
    require_teacher_or_admin,
)
from app.core.response import ResponseUtil, docx_attachment
from app.db.session import get_db
from app.models.business import GraduationCycle, GraduationTopic, GuidanceRecord
from app.models.enums import BusinessType
from app.models.system import SysFile
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.shared import audit, sysconfig
from app.shared import state_machine as sm
from app.shared.batch_review import review_batch
from app.shared.cycle import get_active_cycle
from app.shared.doc_export import build_guidance_log_docx, build_weekly_template_docx
from app.shared.events import push_notification
from app.shared.query import paginate
from app.shared.report_files import describe, release_draft, store_report, verify_original
from app.shared.report_preview import report_text
from app.shared.review_list import review_page
from app.shared.storage import storage
from app.shared.workflow_notifications import notify_workflow

router = APIRouter(tags=["Guidance"])

MODE_CN = {"ONLINE": "线上指导", "OFFLINE": "线下当面", "WRITTEN": "书面/周报"}
STATUS_CN = {"PENDING_FEEDBACK": "待导师批阅", "CONFIRMED": "导师已确认"}


Feedback = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=4000)]


class StudentGuidanceCreate(BaseModel):
    week_no: int = Field(default=1, ge=1, le=52)
    guidance_date: date
    mode: str = Field(default="WRITTEN", pattern="^(ONLINE|OFFLINE|WRITTEN)$")
    expected_cycle_id: int = Field(gt=0)
    file_id: int = Field(gt=0)


class TeacherGuidanceCreate(BaseModel):
    cycle_id: int
    week_no: int = Field(default=1, ge=1, le=52)
    guidance_date: date
    mode: str = Field(default="OFFLINE", pattern="^(ONLINE|OFFLINE|WRITTEN)$")
    student_summary: str | None = Field(default=None, max_length=4000)
    teacher_feedback: Feedback


class TeacherGuidanceConfirm(BaseModel):
    teacher_feedback: Feedback


def _record_items(db: Session, records: list[GuidanceRecord]) -> list[dict]:
    if not records:
        return []
    teacher = aliased(SysUser)
    rows = db.execute(
        select(GuidanceRecord.id, SysUser.real_name.label("student_name"), StudentProfile.student_no,
               teacher.real_name.label("teacher_name"), GraduationTopic.title.label("topic_title"))
        .select_from(GuidanceRecord)
        .outerjoin(StudentProfile, StudentProfile.id == GuidanceRecord.student_id)
        .outerjoin(SysUser, SysUser.id == StudentProfile.user_id)
        .outerjoin(TeacherProfile, TeacherProfile.id == GuidanceRecord.teacher_id)
        .outerjoin(teacher, teacher.id == TeacherProfile.user_id)
        .outerjoin(GraduationCycle, GraduationCycle.id == GuidanceRecord.cycle_id)
        .outerjoin(GraduationTopic, GraduationTopic.id == GraduationCycle.topic_id)
        .where(GuidanceRecord.id.in_([r.id for r in records]))
    ).mappings()
    info = {row["id"]: dict(row) for row in rows}
    file_ids = [r.file_id for r in records if r.file_id]
    files = {f.id: describe(f) for f in db.scalars(select(SysFile).where(SysFile.id.in_(file_ids)))} if file_ids else {}
    return [{
        **info[rec.id],
        "cycle_id": rec.cycle_id,
        "student_id": rec.student_id,
        "teacher_id": rec.teacher_id,
        "week_no": rec.week_no,
        "guidance_date": rec.guidance_date.isoformat() if rec.guidance_date else None,
        "mode": rec.mode,
        "mode_cn": MODE_CN.get(rec.mode, rec.mode),
        "file": files.get(rec.file_id),
        "student_summary": rec.student_summary,
        "teacher_feedback": rec.teacher_feedback,
        "status": rec.status,
        "status_cn": STATUS_CN.get(rec.status, rec.status),
        "confirmed_at": rec.confirmed_at.isoformat() if rec.confirmed_at else None,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
    } for rec in records]


def _record_item(db: Session, rec: GuidanceRecord) -> dict:
    return _record_items(db, [rec])[0]


@router.get("/guidance-records/template", response_class=Response,
            dependencies=[Depends(get_current_user)], summary="下载空白周报模板")
def download_weekly_template(db: Session = Depends(get_db)) -> Response:
    school = sysconfig.get_all(db, use_cache=False).get("school_name", "")
    return docx_attachment(build_weekly_template_docx(school), "周报模板.docx")


# ---------- 学生 ----------

@router.get("/student/guidance-records")
def student_list_guidance(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    cycle = get_active_cycle(db, user.profile_id)
    min_required = sysconfig.get_int(db, "min_guidance_records", 0)
    if cycle is None or cycle.topic_id is None:
        return ResponseUtil.success({
            "has_topic": False,
            "min_required": min_required,
            "confirmed_count": 0,
            "pending_count": 0,
            "items": [],
        })
    rows = db.execute(
        select(GuidanceRecord)
        .where(GuidanceRecord.cycle_id == cycle.id)
        .order_by(GuidanceRecord.guidance_date.desc(), GuidanceRecord.id.desc())
    ).scalars().all()
    confirmed = sum(1 for r in rows if r.status == "CONFIRMED")
    pending = sum(1 for r in rows if r.status == "PENDING_FEEDBACK")
    return ResponseUtil.success({
        "has_topic": True,
        "cycle_id": cycle.id,
        "draft_file": describe(db.get(SysFile, cycle.weekly_draft_file_id)) if cycle.weekly_draft_file_id else None,
        "min_required": min_required,
        "confirmed_count": confirmed,
        "pending_count": pending,
        "items": _record_items(db, rows),
    })


def _locked_cycle(db: Session, user: CurrentUser, expected_cycle_id: int, expected_file_id: int) -> GraduationCycle:
    active = get_active_cycle(db, user.profile_id)
    if not active:
        raise BusinessException("尚未完成选题，无法提交过程指导周报")
    cycle = db.get(GraduationCycle, active.id, with_for_update=True, populate_existing=True)
    if (not cycle or cycle.id != expected_cycle_id or cycle.status != "ACTIVE" or cycle.student_id != user.profile_id
            or not cycle.topic_id or not cycle.teacher_id
            or db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == cycle.student_id)) != user.id):
        raise ConflictException("毕业流程已切换，请重新核对周报")
    if (cycle.weekly_draft_file_id or 0) != expected_file_id:
        raise ConflictException("周报已提交或原件已更换，请刷新后核对")
    return cycle


@router.post("/student/guidance-records/file")
def upload_weekly_report(
    file: UploadFile,
    expected_cycle_id: int = Form(gt=0),
    expected_file_id: int = Form(ge=0),
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
):
    """每个流程保留一份未提交原件。预览和换件不会生成批阅任务或增加指导次数。"""
    cycle = _locked_cycle(db, user, expected_cycle_id, expected_file_id)
    with store_report(db, file, user.id, "STAGE_WEEKLY_DRAFT") as (record, _):
        record.business_id = cycle.id
        if cycle.weekly_draft_file_id:
            release_draft(db, cycle.weekly_draft_file_id, "STAGE_WEEKLY_DRAFT", cycle.id)
        cycle.weekly_draft_file_id = record.id
        result = describe(record)
        db.commit()
    return ResponseUtil.success(result, message="已上传周报，请核对后提交")


@router.post("/student/guidance-records")
def student_create_guidance(
    body: StudentGuidanceCreate,
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
):
    cycle = _locked_cycle(db, user, body.expected_cycle_id, body.file_id)
    file = verify_original(db, body.file_id, "STAGE_WEEKLY_DRAFT", cycle.id, uploader_id=user.id)
    summary = report_text(storage.abs_path(file.storage_path).read_bytes(), file.extension)
    rec = GuidanceRecord(
        cycle_id=cycle.id,
        student_id=cycle.student_id,
        teacher_id=cycle.teacher_id,
        week_no=body.week_no,
        guidance_date=body.guidance_date,
        mode=body.mode,
        file_id=file.id,
        student_summary=summary[:4000] or None,
        status="PENDING_FEEDBACK",
    )
    db.add(rec)
    db.flush()
    file.business_type, file.business_id = "STAGE_WEEKLY", rec.id
    cycle.weekly_draft_file_id = None
    teacher_user_id = db.scalar(select(TeacherProfile.user_id).where(TeacherProfile.id == cycle.teacher_id))
    if teacher_user_id:
        push_notification(
            db, user_id=teacher_user_id, type="REVIEW_RESULT",
            title=f"新过程周报待批阅: {user.real_name}（第{body.week_no}周）",
            content=f"学生 {user.real_name} 提交了第 {body.week_no} 周毕业设计进展周报，请及时批阅确认。",
            business_type=BusinessType.GUIDANCE_RECORD.value, business_id=rec.id,
        )
    audit.record(db, user, "GUIDANCE", "SUBMIT_GUIDANCE", commit=False,
                 detail={"guidance_id": rec.id, "week_no": body.week_no, "file_id": file.id})
    db.commit()
    return ResponseUtil.success(_record_item(db, rec), message="过程周报已提交，请等待导师批阅")


# ---------- 导师 / 管理员 ----------

@router.get("/teacher/guidance-records")
def teacher_list_guidance(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = None,
    keyword: str | None = None,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
    record_id: int | None = None,
    include_summary: bool = False,
    pending_first: bool = False,
):
    conds = []
    if user.role == "TEACHER":
        conds.append(GuidanceRecord.teacher_id == user.profile_id)
    if record_id is not None:
        conds.append(GuidanceRecord.id == record_id)
    stmt = (
        select(GuidanceRecord)
        .outerjoin(SysFile, SysFile.id == GuidanceRecord.file_id)
        .outerjoin(StudentProfile, StudentProfile.id == GuidanceRecord.student_id)
        .outerjoin(SysUser, SysUser.id == StudentProfile.user_id)
        .order_by(GuidanceRecord.status.desc(), GuidanceRecord.guidance_date.desc(), GuidanceRecord.id.desc())
    )
    return ResponseUtil.success(review_page(
        db, stmt, GuidanceRecord, _record_items, filters=conds,
        page=page, page_size=page_size, status=status, keyword=keyword,
        keyword_fields=(SysUser.real_name, StudentProfile.student_no, GuidanceRecord.student_summary, SysFile.original_name),
        timestamp=GuidanceRecord.created_at, date_from=None, date_to=None,
        include_summary=include_summary, pending_first=pending_first, pending="PENDING_FEEDBACK",
    ))


@router.get("/teacher/guidance-records/students")
def teacher_guided_students_for_guidance(
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    """返回导师名下可登记指导记录的已选题学生列表."""
    conds = [GraduationCycle.topic_id.is_not(None), GraduationCycle.status == "ACTIVE"]
    if user.role == "TEACHER":
        conds.append(GraduationCycle.teacher_id == user.profile_id)
    rows = db.execute(
        select(GraduationCycle, StudentProfile, SysUser, GraduationTopic)
        .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .join(GraduationTopic, GraduationTopic.id == GraduationCycle.topic_id)
        .where(*conds)
        .order_by(GraduationCycle.id.desc())
    ).all()
    return ResponseUtil.success([
        {
            "cycle_id": c.id,
            "student_id": sp.id,
            "student_name": u.real_name,
            "student_no": sp.student_no,
            "topic_title": t.title,
        }
        for c, sp, u, t in rows
    ])


@router.post("/teacher/guidance-records")
def teacher_create_guidance(
    body: TeacherGuidanceCreate,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    """导师主动登记一次过程指导记录(直接确认生效)."""
    cycle = db.get(GraduationCycle, body.cycle_id)
    if cycle is None or cycle.topic_id is None:
        raise ResourceNotFoundException("该学生尚未完成选题")
    if user.role == "TEACHER" and cycle.teacher_id != user.profile_id:
        raise PermissionDeniedException("只能为本人指导的学生登记指导记录")
    rec = GuidanceRecord(
        cycle_id=cycle.id,
        student_id=cycle.student_id,
        teacher_id=cycle.teacher_id,
        week_no=body.week_no,
        guidance_date=body.guidance_date,
        mode=body.mode,
        student_summary=(body.student_summary or "").strip() or "（导师主动登记的过程指导）",
        teacher_feedback=body.teacher_feedback.strip(),
        status="PENDING_FEEDBACK",
    )
    db.add(rec)
    db.flush()
    sm.transition(db, sm.GUIDANCE, rec, "confirm", user, comment=body.teacher_feedback.strip())
    student_user_id = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == cycle.student_id))
    if student_user_id:
        push_notification(
            db, user_id=student_user_id, type="REVIEW_RESULT",
            title=f"导师已登记过程指导记录（第{body.week_no}周）",
            content=f"指导意见：{body.teacher_feedback.strip()[:120]}",
            business_type=BusinessType.GUIDANCE_RECORD.value, business_id=rec.id,
        )
    audit.record(db, user, "GUIDANCE", "CREATE_GUIDANCE", commit=False,
                 detail={"guidance_id": rec.id, "student_id": cycle.student_id, "week_no": body.week_no})
    db.commit()
    return ResponseUtil.success(_record_item(db, rec), message="过程指导记录已登记")


def _confirm(db: Session, record_id: int, feedback: str, user: CurrentUser) -> GuidanceRecord:
    rec = db.get(GuidanceRecord, record_id, with_for_update=True, populate_existing=True)
    if rec is None:
        raise ResourceNotFoundException("指导记录不存在")
    if user.role == "TEACHER" and rec.teacher_id != user.profile_id:
        raise PermissionDeniedException("只能批阅本人指导学生的周报")
    if rec.status != "PENDING_FEEDBACK":
        raise ConflictException("周报已批阅，已保留原指导意见")
    if rec.file_id:
        verify_original(db, rec.file_id, "STAGE_WEEKLY", rec.id)
    sm.transition(db, sm.GUIDANCE, rec, "confirm", user, comment=feedback)
    rec.teacher_feedback = feedback
    notify_workflow(db, student_id=rec.student_id, category="REVIEW_RESULT",
                    title=f"第{rec.week_no}周过程周报已获导师批阅确认", content=f"导师意见：{feedback[:120]}",
                    business_type=BusinessType.GUIDANCE_RECORD.value, business_id=rec.id)
    return rec


class BatchGuidanceConfirm(BaseModel):
    record_ids: list[int] = Field(min_length=1, max_length=100)
    teacher_feedback: Feedback


@router.post("/teacher/guidance-records/batch-confirm")
def teacher_batch_confirm_guidance(
    body: BatchGuidanceConfirm,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    """导师批量批阅确认过程指导周报(逐条经状态机与归属校验)."""
    succeeded, errors = review_batch(db, body.record_ids, lambda rid: _confirm(db, rid, body.teacher_feedback, user),
                                     action="周报批阅")
    if succeeded:
        audit.record(db, user, "GUIDANCE", "BATCH_CONFIRM_GUIDANCE", commit=False,
                     detail={"record_ids": succeeded[:30], "count": len(succeeded)})
    db.commit()
    return ResponseUtil.success(
        {"succeeded": succeeded, "failed": len(errors), "errors": errors},
        message=f"批量确认完成：成功 {len(succeeded)} 条，失败 {len(errors)} 条",
    )


@router.post("/teacher/guidance-records/{record_id}/confirm")
def teacher_confirm_guidance(
    record_id: int,
    body: TeacherGuidanceConfirm,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    rec = _confirm(db, record_id, body.teacher_feedback, user)
    audit.record(db, user, "GUIDANCE", "CONFIRM_GUIDANCE", commit=False,
                 detail={"guidance_id": rec.id, "student_id": rec.student_id})
    db.commit()
    return ResponseUtil.success(_record_item(db, rec), message="已批阅确认")


def _export_guidance_docx(db: Session, cycle: GraduationCycle) -> StreamingResponse:
    from app.models.user import College, Major

    sp = db.get(StudentProfile, cycle.student_id)
    stu_u = db.get(SysUser, sp.user_id) if sp else None
    tp = db.get(TeacherProfile, cycle.teacher_id) if cycle.teacher_id else None
    tea_u = db.get(SysUser, tp.user_id) if tp else None
    topic = db.get(GraduationTopic, cycle.topic_id) if cycle.topic_id else None
    college_name = db.scalar(select(College.name).where(College.id == sp.college_id)) if sp and sp.college_id else None
    major_name = db.scalar(select(Major.name).where(Major.id == sp.major_id)) if sp and sp.major_id else None
    recs = db.execute(
        select(GuidanceRecord)
        .where(GuidanceRecord.cycle_id == cycle.id)
        .order_by(GuidanceRecord.week_no.asc(), GuidanceRecord.guidance_date.asc(), GuidanceRecord.id.asc())
    ).scalars().all()
    school_name = (sysconfig.get_all(db).get("school_name") or "").strip()
    ctx = {
        "school_name": school_name,
        "academic_year": cycle.academic_year,
        "student_name": stu_u.real_name if stu_u else "",
        "student_no": sp.student_no if sp else "",
        "college_name": college_name,
        "major_name": major_name,
        "teacher_name": tea_u.real_name if tea_u else "",
        "topic_title": topic.title if topic else "",
    }
    data = build_guidance_log_docx(ctx, _record_items(db, recs))
    fname = f"过程指导记录表_{ctx['student_no'] or cycle.id}_{ctx['student_name'] or ''}.docx"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@router.get("/student/guidance-records/export-docx")
def student_export_guidance_docx(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    cycle = get_active_cycle(db, user.profile_id)
    if cycle is None or cycle.topic_id is None:
        raise ResourceNotFoundException("尚未确认选题，暂无可导出的过程指导记录")
    return _export_guidance_docx(db, cycle)


@router.get("/teacher/guidance-records/{cycle_id}/export-docx")
def teacher_export_guidance_docx(
    cycle_id: int,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    cycle = db.get(GraduationCycle, cycle_id)
    if cycle is None or cycle.topic_id is None:
        raise ResourceNotFoundException("该学生尚未完成选题")
    if user.role == "TEACHER" and cycle.teacher_id != user.profile_id:
        raise PermissionDeniedException("仅可导出本人指导学生的过程指导记录")
    return _export_guidance_docx(db, cycle)


@router.get("/admin/guidance-records/stats")
def admin_guidance_stats(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: str | None = None,
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """教务查看当前学年各学生已确认指导次数统计."""
    min_required = sysconfig.get_int(db, "min_guidance_records", 0)
    stmt = (
        select(GraduationCycle)
        .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(GraduationCycle.topic_id.is_not(None), GraduationCycle.status == "ACTIVE")
        .order_by(GraduationCycle.id.desc())
    )
    cycles, total = paginate(
        db, stmt, page=page, size=page_size,
        keyword=keyword, keyword_fields=(SysUser.real_name, StudentProfile.student_no),
    )
    items = []
    for c in cycles:
        sp = db.get(StudentProfile, c.student_id)
        stu_u = db.get(SysUser, sp.user_id) if sp else None
        tp = db.get(TeacherProfile, c.teacher_id) if c.teacher_id else None
        tea_u = db.get(SysUser, tp.user_id) if tp else None
        confirmed = db.scalar(
            select(func.count(GuidanceRecord.id)).where(
                GuidanceRecord.cycle_id == c.id, GuidanceRecord.status == "CONFIRMED"
            )
        ) or 0
        pending = db.scalar(
            select(func.count(GuidanceRecord.id)).where(
                GuidanceRecord.cycle_id == c.id, GuidanceRecord.status == "PENDING_FEEDBACK"
            )
        ) or 0
        last_date = db.scalar(
            select(func.max(GuidanceRecord.guidance_date)).where(GuidanceRecord.cycle_id == c.id)
        )
        items.append({
            "cycle_id": c.id,
            "student_id": c.student_id,
            "student_name": stu_u.real_name if stu_u else None,
            "student_no": sp.student_no if sp else None,
            "teacher_name": tea_u.real_name if tea_u else None,
            "confirmed_count": confirmed,
            "pending_count": pending,
            "min_required": min_required,
            "last_guidance_date": last_date.isoformat() if last_date else None,
        })
    return ResponseUtil.page(items, total, page, page_size)
