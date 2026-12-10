"""TaskBook 模块: 导师下发毕业设计任务书、学生签收与 Word(.docx) 导出."""
from __future__ import annotations

import io
from urllib.parse import quote

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, PermissionDeniedException, ResourceNotFoundException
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
from app.shared.events import push_notification
from app.shared.query import paginate

router = APIRouter(tags=["TaskBook"])

STATUS_CN = {
    "NOT_CREATED": "待起草",
    "DRAFT": "草稿",
    "ISSUED": "已下发待签收",
    "ACKNOWLEDGED": "学生已签收",
}


class TaskBookSaveRequest(BaseModel):
    main_tasks: str | None = Field(default=None, max_length=8000)
    basic_requirements: str | None = Field(default=None, max_length=8000)
    schedule_arrangement: str | None = Field(default=None, max_length=8000)
    reference_materials: str | None = Field(default=None, max_length=8000)


class TaskBookAckRequest(BaseModel):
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


def _task_book_payload(db: Session, cycle: GraduationCycle, tb: TaskBook | None) -> dict:
    ctx = _cycle_context(db, cycle)
    status = tb.status if tb is not None else "NOT_CREATED"
    return {
        **ctx,
        "id": tb.id if tb else None,
        "status": status,
        "status_cn": STATUS_CN.get(status, status),
        "main_tasks": tb.main_tasks if tb else (ctx["topic_description"] or ""),
        "basic_requirements": tb.basic_requirements if tb else (ctx["topic_requirements"] or ""),
        "schedule_arrangement": tb.schedule_arrangement if tb else (
            "第 1-3 周：文献调研与开题报告撰写；\n"
            "第 4-9 周：核心系统设计与实验实现，完成中期检查；\n"
            "第 10-13 周：系统测试、性能调优与毕业论文初稿撰写；\n"
            "第 14-16 周：论文查重修改、终稿定稿与毕业答辩。"
        ),
        "reference_materials": tb.reference_materials if tb else "",
        "issued_at": tb.issued_at.isoformat() if tb and tb.issued_at else None,
        "acknowledged_at": tb.acknowledged_at.isoformat() if tb and tb.acknowledged_at else None,
        "student_ack_note": tb.student_ack_note if tb else None,
        "updated_at": tb.updated_at.isoformat() if tb and tb.updated_at else None,
        "require_ack_gate": sysconfig.get_bool(db, "require_task_book_ack", False),
    }


def _require_cycle_access(db: Session, cycle_id: int, user: CurrentUser, *, allow_student: bool = False) -> GraduationCycle:
    cycle = db.get(GraduationCycle, cycle_id)
    if cycle is None or cycle.topic_id is None:
        raise ResourceNotFoundException("该流程尚未完成选题，无法操作任务书")
    if user.role == "ADMIN":
        return cycle
    if user.role == "TEACHER" and cycle.teacher_id == user.profile_id:
        return cycle
    if allow_student and user.role == "STUDENT" and cycle.student_id == user.profile_id:
        return cycle
    raise PermissionDeniedException("无权访问该学生的毕业设计任务书")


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
    cycle = _require_cycle_access(db, cycle_id, user)
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id).with_for_update()).scalar_one_or_none()
    if tb is None:
        tb = TaskBook(
            cycle_id=cycle.id,
            student_id=cycle.student_id,
            teacher_id=cycle.teacher_id,
            topic_id=cycle.topic_id,
            status="DRAFT",
            main_tasks=body.main_tasks,
            basic_requirements=body.basic_requirements,
            schedule_arrangement=body.schedule_arrangement,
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
        if body.schedule_arrangement is not None:
            tb.schedule_arrangement = body.schedule_arrangement
        if body.reference_materials is not None:
            tb.reference_materials = body.reference_materials
    sm.transition(db, sm.TASK_BOOK, tb, "save", user)
    audit.record(db, user, "TASK_BOOK", "SAVE_TASK_BOOK", commit=False,
                 detail={"task_book_id": tb.id, "cycle_id": cycle.id, "student_id": cycle.student_id})
    db.commit()
    return ResponseUtil.success(_task_book_payload(db, cycle, tb), message="任务书草稿已保存")


@router.post("/teacher/task-books/{cycle_id}/issue")
def issue_task_book(
    cycle_id: int,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    cycle = _require_cycle_access(db, cycle_id, user)
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id).with_for_update()).scalar_one_or_none()
    if tb is None:
        raise BusinessException("请先填写并保存任务书内容后再下发")
    if not (tb.main_tasks or "").strip() or not (tb.basic_requirements or "").strip():
        raise BusinessException("「主要任务与内容」和「基本要求与技术指标」为必填项，请补充后再下发")
    sm.transition(db, sm.TASK_BOOK, tb, "issue", user)
    student_user_id = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == cycle.student_id))
    topic_title = db.scalar(select(GraduationTopic.title).where(GraduationTopic.id == cycle.topic_id))
    if student_user_id:
        push_notification(
            db, user_id=student_user_id, type="STAGE_REMINDER",
            title=f"毕业设计任务书已下发: {topic_title or ''}",
            content="指导教师已下发您的《毕业设计（论文）任务书》，请尽快前往「任务书」页面查阅并签收。",
            business_type=BusinessType.TASK_BOOK.value, business_id=tb.id,
        )
    audit.record(db, user, "TASK_BOOK", "ISSUE_TASK_BOOK", commit=False,
                 detail={"task_book_id": tb.id, "cycle_id": cycle.id, "student_id": cycle.student_id})
    db.commit()
    return ResponseUtil.success(_task_book_payload(db, cycle, tb), message="任务书已下发给学生")


@router.post("/teacher/task-books/{cycle_id}/revise")
def revise_task_book(
    cycle_id: int,
    user: CurrentUser = Depends(require_teacher_or_admin),
    db: Session = Depends(get_db),
):
    cycle = _require_cycle_access(db, cycle_id, user)
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id).with_for_update()).scalar_one_or_none()
    if tb is None:
        raise ResourceNotFoundException("任务书不存在")
    sm.transition(db, sm.TASK_BOOK, tb, "revise", user)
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
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id).with_for_update()).scalar_one_or_none()
    if tb is None:
        raise ResourceNotFoundException("导师尚未下发任务书")
    tb.student_ack_note = (body.note or "").strip() or None
    sm.transition(db, sm.TASK_BOOK, tb, "acknowledge", user, comment=tb.student_ack_note)
    teacher_user_id = db.scalar(select(TeacherProfile.user_id).where(TeacherProfile.id == cycle.teacher_id))
    if teacher_user_id:
        push_notification(
            db, user_id=teacher_user_id, type="REVIEW_RESULT",
            title=f"学生已签收任务书: {user.real_name}",
            content=f"学生 {user.real_name} 已查阅并签收毕业设计任务书。",
            business_type=BusinessType.TASK_BOOK.value, business_id=tb.id,
        )
    audit.record(db, user, "TASK_BOOK", "ACK_TASK_BOOK", commit=False,
                 detail={"task_book_id": tb.id, "cycle_id": cycle.id})
    db.commit()
    return ResponseUtil.success({"has_topic": True, **_task_book_payload(db, cycle, tb)}, message="任务书签收成功")


# ---------- Word(.docx) 导出 ----------

def build_task_book_docx(db: Session, cycle: GraduationCycle, tb: TaskBook) -> bytes:
    """生成标准排版《毕业设计(论文)任务书》Word 文档字节流(供接口导出及归档 ZIP 复用)."""
    ctx = _cycle_context(db, cycle)
    school = sysconfig.get_all(db).get("school_name", "").strip()
    doc = Document()

    heading = doc.add_heading(f"{school + ' ' if school else ''}本科毕业设计（论文）任务书", level=0)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

    table = doc.add_table(rows=4, cols=4)
    table.style = "Table Grid"
    meta_rows = [
        ("学生姓名", ctx["student_name"] or "—", "学号", ctx["student_no"] or "—"),
        ("学院", ctx["college_name"] or "—", "专业", ctx["major_name"] or "—"),
        ("指导教师", f"{ctx['teacher_name'] or '—'} {ctx['teacher_title'] or ''}".strip(), "学年", ctx["academic_year"] or "—"),
        ("题目名称", ctx["topic_title"] or "—", "任务书状态", STATUS_CN.get(tb.status, tb.status)),
    ]
    for r_idx, row_vals in enumerate(meta_rows):
        cells = table.rows[r_idx].cells
        for c_idx, val in enumerate(row_vals):
            cells[c_idx].text = str(val)

    sections = [
        ("一、主要任务与内容", tb.main_tasks or "（无）"),
        ("二、基本要求与技术指标", tb.basic_requirements or "（无）"),
        ("三、进度安排", tb.schedule_arrangement or "（无）"),
        ("四、主要参考资料", tb.reference_materials or "（无）"),
    ]
    for title, text in sections:
        doc.add_heading(title, level=2)
        for line in (text or "").splitlines() or [""]:
            doc.add_paragraph(line)

    doc.add_heading("五、下发与签收记录", level=2)
    issued = tb.issued_at.strftime("%Y-%m-%d %H:%M:%S") if tb.issued_at else "未下发"
    acked = tb.acknowledged_at.strftime("%Y-%m-%d %H:%M:%S") if tb.acknowledged_at else "待学生签收"
    doc.add_paragraph(f"导师下发时间：{issued}")
    doc.add_paragraph(f"学生签收时间：{acked}")
    if tb.student_ack_note:
        doc.add_paragraph(f"学生签收备注：{tb.student_ack_note}")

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
