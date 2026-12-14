"""TaskBook 模块: 导师下发毕业设计任务书、学生签收与 Word(.docx) 导出."""
from __future__ import annotations

import hashlib
import io
import json
from urllib.parse import quote

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import (
    CurrentUser,
    get_current_user,
    require_student,
    require_teacher_or_admin,
)
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.business import GraduationCycle, GraduationTopic, TaskBook
from app.models.enums import BusinessType
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.shared import audit, sysconfig
from app.shared import state_machine as sm
from app.shared.cycle import get_active_cycle
from app.shared.query import paginate
from app.shared.workflow_notifications import notify_workflow

router = APIRouter(tags=["TaskBook"])

STATUS_CN = {
    "NOT_CREATED": "待起草",
    "DRAFT": "草稿",
    "ISSUED": "已下发待签收",
    "ACKNOWLEDGED": "学生已签收",
}


class TaskBookScheduleItem(BaseModel):
    seq: int = Field(ge=1, le=50)
    date_range: str = Field(default="", max_length=100)
    tasks: str = Field(default="", max_length=2000)


class TaskBookSaveRequest(BaseModel):
    expected_version: str | None = Field(default=None, min_length=64, max_length=64)
    issue_now: bool = Field(default=False, strict=True)
    main_tasks: str | None = Field(default=None, max_length=8000)
    basic_requirements: str | None = Field(default=None, max_length=8000)
    schedule_arrangement: str | None = Field(default=None, max_length=8000)
    schedule_items: list[TaskBookScheduleItem] | None = Field(default=None, max_length=20)
    reference_materials: str | None = Field(default=None, max_length=8000)


class TaskBookAckRequest(BaseModel):
    expected_version: str | None = Field(default=None, min_length=64, max_length=64)
    note: str | None = Field(default=None, max_length=500)


def _cycle_context(db: Session, cycle: GraduationCycle) -> dict:
    sp = db.get(StudentProfile, cycle.student_id)
    stu_user = db.get(SysUser, sp.user_id) if sp else None
    tp = db.get(TeacherProfile, cycle.teacher_id) if cycle.teacher_id else None
    tea_user = db.get(SysUser, tp.user_id) if tp else None
    topic = db.get(GraduationTopic, cycle.topic_id) if cycle.topic_id else None
    college_name = db.scalar(select(College.name).where(College.id == sp.college_id)) if sp and sp.college_id else None
    major_name = db.scalar(select(Major.name).where(Major.id == sp.major_id)) if sp and sp.major_id else None
    return {
        "cycle_id": cycle.id,
        "academic_year": cycle.academic_year,
        "student_id": cycle.student_id,
        "student_name": stu_user.real_name if stu_user else None,
        "student_no": sp.student_no if sp else None,
        "college_name": college_name,
        "major_name": major_name,
        "teacher_id": cycle.teacher_id,
        "teacher_name": tea_user.real_name if tea_user else None,
        "teacher_title": tp.title if tp else None,
        "topic_id": cycle.topic_id,
        "topic_title": topic.title if topic else None,
        "topic_description": topic.description if topic else None,
        "topic_requirements": topic.requirements if topic else None,
    }


def _parse_schedule_items(tb: TaskBook | None) -> list[dict]:
    from app.shared.terminology import DEFAULT_TASK_BOOK_SCHEDULE_ITEMS

    if tb is not None and tb.schedule_items_json:
        try:
            parsed = json.loads(tb.schedule_items_json)
            if isinstance(parsed, list) and parsed:
                return [
                    {
                        "seq": int(it.get("seq") or idx),
                        "date_range": str(it.get("date_range") or ""),
                        "tasks": str(it.get("tasks") or ""),
                    }
                    for idx, it in enumerate(parsed, 1)
                    if isinstance(it, dict)
                ]
        except (TypeError, ValueError):
            pass
    if tb is None:
        return [dict(it) for it in DEFAULT_TASK_BOOK_SCHEDULE_ITEMS]
    return []


def _version(cycle: GraduationCycle, tb: TaskBook | None, ctx: dict) -> str:
    # 签收依据包含下发批次。撤回后即使原文重发，也必须由学生重新查看。
    data = [cycle.id, cycle.topic_id, cycle.student_id, cycle.teacher_id, cycle.academic_year,
            ctx["topic_title"], ctx["topic_description"], ctx["topic_requirements"]]
    if tb:
        data.extend([tb.id, tb.status, tb.main_tasks, tb.basic_requirements, tb.schedule_arrangement,
                     tb.schedule_items_json, tb.reference_materials, tb.issued_at, tb.acknowledged_at])
    return hashlib.sha256(json.dumps(data, default=str, ensure_ascii=False).encode()).hexdigest()


def _task_book_payload(db: Session, cycle: GraduationCycle, tb: TaskBook | None) -> dict:
    from app.shared.terminology import DEFAULT_TASK_BOOK_SCHEDULE_ITEMS, schedule_items_to_text

    ctx = _cycle_context(db, cycle)
    status = tb.status if tb is not None else "NOT_CREATED"
    schedule_items = _parse_schedule_items(tb)
    return {
        **ctx,
        "id": tb.id if tb else None,
        "version_key": _version(cycle, tb, ctx),
        "status": status,
        "status_cn": STATUS_CN.get(status, status),
        "main_tasks": tb.main_tasks if tb else (ctx["topic_description"] or ""),
        "basic_requirements": tb.basic_requirements if tb else (ctx["topic_requirements"] or ""),
        "schedule_arrangement": tb.schedule_arrangement if tb else schedule_items_to_text(DEFAULT_TASK_BOOK_SCHEDULE_ITEMS),
        "schedule_items": schedule_items,
        "reference_materials": tb.reference_materials if tb else "",
        "issued_at": tb.issued_at.isoformat() if tb and tb.issued_at else None,
        "acknowledged_at": tb.acknowledged_at.isoformat() if tb and tb.acknowledged_at else None,
        "student_ack_note": tb.student_ack_note if tb else None,
        "updated_at": tb.updated_at.isoformat() if tb and tb.updated_at else None,
        "require_ack_gate": sysconfig.get_bool(db, "require_task_book_ack", False),
    }


def _require_cycle_access(db: Session, cycle_id: int, user: CurrentUser, *, allow_student: bool = False,
                          lock: bool = False) -> GraduationCycle:
    cycle = db.get(GraduationCycle, cycle_id, with_for_update=lock, populate_existing=lock)
    if cycle is None or cycle.topic_id is None:
        raise ResourceNotFoundException("该流程尚未完成选题，无法操作任务书")
    if user.role == "ADMIN":
        return cycle
    if user.role == "TEACHER" and cycle.teacher_id == user.profile_id:
        return cycle
    if allow_student and user.role == "STUDENT" and cycle.student_id == user.profile_id:
        return cycle
    raise PermissionDeniedException("无权访问该学生的毕业设计任务书")


def _locked_book(db: Session, cycle_id: int, user: CurrentUser, expected_version: str | None, *, signing: bool = False):
    # 先锁归属行；首次起草时没有任务书行，单独锁子表无法防止两个窗口同时新建。
    cycle = _require_cycle_access(db, cycle_id, user, allow_student=signing, lock=True)
    if user.role == "STUDENT" and cycle.status != "ACTIVE":
        raise ConflictException("毕业流程已切换，请重新核对任务书")
    tb = db.scalar(select(TaskBook).where(TaskBook.cycle_id == cycle.id)
                   .with_for_update().execution_options(populate_existing=True))
    if expected_version is not None and expected_version != _version(cycle, tb, _cycle_context(db, cycle)):
        raise ConflictException("任务书或课题已更新，请重新核对内容后再操作")
    return cycle, tb


# ---------- 导师 / 管理员 ----------

@router.get("/teacher/task-books")
def list_teacher_task_books(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = None,
    keyword: str | None = None,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    """列出导师名下(或管理员全局)已确定题目的学生任务书状态."""
    conds = [GraduationCycle.topic_id.is_not(None), GraduationCycle.status == "ACTIVE"]
    if user.role == "TEACHER":
        conds.append(GraduationCycle.teacher_id == user.profile_id)
    if status == "NOT_CREATED":
        conds.append(TaskBook.id.is_(None))
    elif status:
        conds.append(TaskBook.status == status)

    stmt = (
        select(GraduationCycle)
        .outerjoin(TaskBook, TaskBook.cycle_id == GraduationCycle.id)
        .outerjoin(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
        .outerjoin(SysUser, SysUser.id == StudentProfile.user_id)
        .outerjoin(GraduationTopic, GraduationTopic.id == GraduationCycle.topic_id)
        .order_by(GraduationCycle.id.desc())
    )
    cycles, total = paginate(
        db, stmt, page=page, size=page_size, filters=conds,
        keyword=keyword, keyword_fields=(SysUser.real_name, StudentProfile.student_no, GraduationTopic.title),
    )
    cycle_ids = [c.id for c in cycles]
    tb_map = {
        tb.cycle_id: tb
        for tb in db.execute(select(TaskBook).where(TaskBook.cycle_id.in_(cycle_ids))).scalars().all()
    } if cycle_ids else {}
    return ResponseUtil.page([_task_book_payload(db, c, tb_map.get(c.id)) for c in cycles], total, page, page_size)


@router.get("/teacher/task-books/{cycle_id}")
def get_teacher_task_book(
    cycle_id: int,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    cycle = _require_cycle_access(db, cycle_id, user)
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id)).scalar_one_or_none()
    return ResponseUtil.success(_task_book_payload(db, cycle, tb))


@router.put("/teacher/task-books/{cycle_id}")
def save_task_book(
    cycle_id: int,
    body: TaskBookSaveRequest,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    from app.shared.terminology import schedule_items_to_text

    cycle, tb = _locked_book(db, cycle_id, user, body.expected_version)
    items_dicts = [it.model_dump() for it in body.schedule_items] if body.schedule_items is not None else None
    derived_schedule = (
        schedule_items_to_text(items_dicts)
        if items_dicts is not None and not (body.schedule_arrangement or "").strip()
        else body.schedule_arrangement
    )
    if tb is None:
        tb = TaskBook(
            cycle_id=cycle.id,
            student_id=cycle.student_id,
            teacher_id=cycle.teacher_id,
            topic_id=cycle.topic_id,
            status="DRAFT",
            main_tasks=body.main_tasks,
            basic_requirements=body.basic_requirements,
            schedule_arrangement=derived_schedule,
            schedule_items_json=json.dumps(items_dicts, ensure_ascii=False) if items_dicts is not None else None,
            reference_materials=body.reference_materials,
        )
        db.add(tb)
        db.flush()
    else:
        if tb.status != "DRAFT":
            raise BusinessException("当前状态不允许直接编辑，若已下发且学生未签收请先撤回修改")
        if body.main_tasks is not None:
            tb.main_tasks = body.main_tasks
        if body.basic_requirements is not None:
            tb.basic_requirements = body.basic_requirements
        if items_dicts is not None:
            tb.schedule_items_json = json.dumps(items_dicts, ensure_ascii=False)
            tb.schedule_arrangement = derived_schedule or schedule_items_to_text(items_dicts)
        elif body.schedule_arrangement is not None:
            tb.schedule_arrangement = body.schedule_arrangement
        if body.reference_materials is not None:
            tb.reference_materials = body.reference_materials
    sm.transition(db, sm.TASK_BOOK, tb, "save", user)
    audit.record(db, user, "TASK_BOOK", "SAVE_TASK_BOOK", commit=False,
                 detail={"task_book_id": tb.id, "cycle_id": cycle.id, "student_id": cycle.student_id})
    if body.issue_now:
        _issue(db, cycle, tb, user)
    db.commit()
    return ResponseUtil.success(_task_book_payload(db, cycle, tb),
                                message="任务书已下发给学生" if body.issue_now else "任务书草稿已保存")


@router.post("/teacher/task-books/{cycle_id}/issue")
def issue_task_book(
    cycle_id: int,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
    expected_version: str | None = None,
):
    cycle, tb = _locked_book(db, cycle_id, user, expected_version)
    _issue(db, cycle, tb, user)
    db.commit()
    return ResponseUtil.success(_task_book_payload(db, cycle, tb), message="任务书已下发给学生")


def _issue(db: Session, cycle: GraduationCycle, tb: TaskBook | None, user: CurrentUser) -> None:
    if tb is None:
        raise BusinessException("请先填写并保存任务书内容后再下发")
    if not (tb.main_tasks or "").strip() or not (tb.basic_requirements or "").strip():
        raise BusinessException("「主要任务与内容」和「基本要求与技术指标」为必填项，请补充后再下发")
    sm.transition(db, sm.TASK_BOOK, tb, "issue", user)
    topic_title = db.scalar(select(GraduationTopic.title).where(GraduationTopic.id == cycle.topic_id))
    notify_workflow(db, student_id=cycle.student_id, category="STAGE_REMINDER",
                    title=f"毕业设计任务书已下发: {topic_title or ''}"[:180],
                    content="指导教师已下发您的《毕业设计（论文）任务书》，请查阅最新内容并签收。",
                    business_type=BusinessType.TASK_BOOK.value, business_id=tb.id)
    audit.record(db, user, "TASK_BOOK", "ISSUE_TASK_BOOK", commit=False,
                 detail={"task_book_id": tb.id, "cycle_id": cycle.id, "student_id": cycle.student_id})


@router.post("/teacher/task-books/{cycle_id}/revise")
def revise_task_book(
    cycle_id: int,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
    expected_version: str | None = None,
):
    cycle, tb = _locked_book(db, cycle_id, user, expected_version)
    if tb is None:
        raise ResourceNotFoundException("任务书不存在")
    sm.transition(db, sm.TASK_BOOK, tb, "revise", user)
    notify_workflow(db, student_id=cycle.student_id, category="STAGE_REMINDER",
                    title="导师已撤回任务书修改", content="请等待导师重新下发，签收前请核对新版本。",
                    business_type=BusinessType.TASK_BOOK.value, business_id=tb.id)
    audit.record(db, user, "TASK_BOOK", "REVISE_TASK_BOOK", commit=False,
                 detail={"task_book_id": tb.id, "cycle_id": cycle.id})
    db.commit()
    return ResponseUtil.success(_task_book_payload(db, cycle, tb), message="已撤回任务书为草稿，可修改后重新下发")


# ---------- 学生 ----------

@router.get("/student/task-book")
def student_get_task_book(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    cycle = get_active_cycle(db, user.profile_id)
    if cycle is None or cycle.topic_id is None:
        return ResponseUtil.success({
            "has_topic": False,
            "status": "NO_TOPIC",
            "status_cn": "尚未完成选题",
            "require_ack_gate": sysconfig.get_bool(db, "require_task_book_ack", False),
        })
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id)).scalar_one_or_none()
    # 学生端在导师未下发(NOT_CREATED / DRAFT)时仅展示等待提示，不泄露草稿中间内容
    if tb is None or tb.status == "DRAFT":
        ctx = _cycle_context(db, cycle)
        return ResponseUtil.success({
            **ctx,
            "has_topic": True,
            "id": None,
            "status": "WAITING_ISSUE",
            "status_cn": "等待导师下发",
            "require_ack_gate": sysconfig.get_bool(db, "require_task_book_ack", False),
        })
    return ResponseUtil.success({"has_topic": True, **_task_book_payload(db, cycle, tb)})


@router.post("/student/task-book/acknowledge")
def student_acknowledge_task_book(
    body: TaskBookAckRequest,
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
):
    cycle = get_active_cycle(db, user.profile_id)
    if cycle is None or cycle.topic_id is None:
        raise BusinessException("尚未完成选题，无法签收任务书")
    cycle, tb = _locked_book(db, cycle.id, user, body.expected_version, signing=True)
    if tb is None:
        raise ResourceNotFoundException("导师尚未下发任务书")
    tb.student_ack_note = (body.note or "").strip() or None
    sm.transition(db, sm.TASK_BOOK, tb, "acknowledge", user, comment=tb.student_ack_note)
    notify_workflow(db, teacher_id=cycle.teacher_id, category="REVIEW_RESULT",
                    title=f"学生已签收任务书: {user.real_name}", content=f"学生 {user.real_name} 已查阅并签收毕业设计任务书。",
                    business_type=BusinessType.TASK_BOOK.value, business_id=tb.id)
    audit.record(db, user, "TASK_BOOK", "ACK_TASK_BOOK", commit=False,
                 detail={"task_book_id": tb.id, "cycle_id": cycle.id})
    db.commit()
    return ResponseUtil.success({"has_topic": True, **_task_book_payload(db, cycle, tb)}, message="任务书签收成功")


# ---------- Word(.docx) 导出 ----------

def _tb_cell(cell, text: str, *, bold: bool = False, align=None) -> None:
    cell.text = ""
    p = cell.paragraphs[0]
    if align is not None:
        p.alignment = align
    run = p.add_run(str(text or ""))
    run.bold = bold
    run.font.size = Pt(10.5)


def build_task_book_docx(db: Session, cycle: GraduationCycle, tb: TaskBook) -> bytes:
    """按学校正式《毕业论文（设计）任务书》模板生成高保真 Word 文档字节流(含竖排进度安排9阶段表)."""
    ctx = _cycle_context(db, cycle)
    school = (sysconfig.get_all(db).get("school_name") or "").strip()
    doc = Document()

    title_text = f"{school}毕业论文（设计）任务书" if school else "毕业论文（设计）任务书"
    heading = doc.add_heading(title_text, level=0)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # 1. 表头 + 目的与任务 + 基本要求 (6列网格表)
    top_tbl = doc.add_table(rows=4, cols=6)
    top_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    top_tbl.style = "Table Grid"
    _tb_cell(top_tbl.cell(0, 0), "姓名", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _tb_cell(top_tbl.cell(0, 1), ctx["student_name"] or "—", align=WD_ALIGN_PARAGRAPH.CENTER)
    _tb_cell(top_tbl.cell(0, 2), "学号", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _tb_cell(top_tbl.cell(0, 3), ctx["student_no"] or "—", align=WD_ALIGN_PARAGRAPH.CENTER)
    _tb_cell(top_tbl.cell(0, 4), "专业", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _tb_cell(top_tbl.cell(0, 5), ctx["major_name"] or "—", align=WD_ALIGN_PARAGRAPH.CENTER)

    title_row = top_tbl.cell(1, 0).merge(top_tbl.cell(1, 5))
    _tb_cell(title_row, f"题目：{ctx['topic_title'] or '—'}", bold=True)

    # 研究（设计）目的与任务
    task_cell = top_tbl.cell(2, 0).merge(top_tbl.cell(2, 5))
    task_cell.text = ""
    tp0 = task_cell.paragraphs[0]
    tr0 = tp0.add_run("研究（设计）目的与任务：")
    tr0.bold = True
    tr0.font.size = Pt(11)
    for line in (tb.main_tasks or "（未填写）").splitlines():
        lp = task_cell.add_paragraph(line)
        lp.paragraph_format.space_after = Pt(2)
        for run in lp.runs:
            run.font.size = Pt(10.5)

    # 基本要求（合并参考资料）
    req_cell = top_tbl.cell(3, 0).merge(top_tbl.cell(3, 5))
    req_cell.text = ""
    rp0 = req_cell.paragraphs[0]
    rr0 = rp0.add_run("基本要求：")
    rr0.bold = True
    rr0.font.size = Pt(11)
    req_body = (tb.basic_requirements or "").strip()
    ref_body = (tb.reference_materials or "").strip()
    full_req = f"{req_body}\n\n主要参考资料：\n{ref_body}" if (req_body and ref_body) else (req_body or ref_body or "（未填写）")
    for line in full_req.splitlines():
        lp = req_cell.add_paragraph(line)
        lp.paragraph_format.space_after = Pt(2)
        for run in lp.runs:
            run.font.size = Pt(10.5)

    # 2. 进度安排结构化表格(左侧竖排合并「进 度 安 排」 + 序号 | 起止日期 | 主要任务 + 底部双栏签字)
    schedule_items = _parse_schedule_items(tb)
    if not schedule_items and (tb.schedule_arrangement or "").strip():
        schedule_items = [
            {"seq": idx, "date_range": "", "tasks": line}
            for idx, line in enumerate((tb.schedule_arrangement or "").splitlines(), 1)
            if line.strip()
        ]
    if not schedule_items:
        schedule_items = [{"seq": 1, "date_range": "—", "tasks": "（未填写进度安排）"}]

    sched_tbl = doc.add_table(rows=1 + len(schedule_items) + 1, cols=4)
    sched_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    sched_tbl.style = "Table Grid"

    # 左侧竖排合并单元格: 0..len(schedule_items)
    side_cell = sched_tbl.cell(0, 0).merge(sched_tbl.cell(len(schedule_items), 0))
    _tb_cell(side_cell, "进\n\n度\n\n安\n\n排", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)

    # 表头
    _tb_cell(sched_tbl.cell(0, 1), "序号", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _tb_cell(sched_tbl.cell(0, 2), "起止日期", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _tb_cell(sched_tbl.cell(0, 3), "主要任务", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)

    for idx, it in enumerate(schedule_items, 1):
        _tb_cell(sched_tbl.cell(idx, 1), str(it.get("seq") or idx), align=WD_ALIGN_PARAGRAPH.CENTER)
        _tb_cell(sched_tbl.cell(idx, 2), str(it.get("date_range") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)
        _tb_cell(sched_tbl.cell(idx, 3), str(it.get("tasks") or "—"))

    # 底部双栏落款(指导教师 / 学生签收)
    foot_row = len(schedule_items) + 1
    issued = tb.issued_at.strftime("%Y-%m-%d") if tb.issued_at else "______年____月____日"
    acked = tb.acknowledged_at.strftime("%Y-%m-%d") if tb.acknowledged_at else "______年____月____日"
    left_sig = sched_tbl.cell(foot_row, 0).merge(sched_tbl.cell(foot_row, 2))
    _tb_cell(left_sig, f"指导教师：{ctx['teacher_name'] or '________'}\n下发日期：{issued}")
    right_sig = sched_tbl.cell(foot_row, 3)
    _tb_cell(right_sig, f"学生签收：{ctx['student_name'] or '________'}\n签收日期：{acked}")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@router.get("/task-books/{cycle_id}/export-docx")
def export_task_book_docx(
    cycle_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cycle = _require_cycle_access(db, cycle_id, user, allow_student=True)
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id)).scalar_one_or_none()
    if tb is None or (user.role == "STUDENT" and tb.status == "DRAFT"):
        raise ResourceNotFoundException("任务书尚未下发，暂不支持导出")
    content = build_task_book_docx(db, cycle, tb)
    ctx = _cycle_context(db, cycle)
    raw_name = f"毕业设计任务书_{ctx['student_no'] or cycle.student_id}_{ctx['student_name'] or ''}.docx"
    encoded = quote(raw_name)
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )
