"""把正在等待谁处理、导师可执行的动作与提醒草稿绑定到同一份流程快照。"""
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.business import GuidanceRecord, TaskBook
from app.models.system import Reminder
from app.shared.cycle import get_active_cycle
from app.shared.workflow_links import workflow_path

_STAGE_TYPES = {
    "SELECTION": "TOPIC_SELECTION", "OPENING": "OPENING_REPORT", "MIDTERM": "MIDTERM_REPORT",
    "FINAL": "FINAL_DEFENSE", "MATERIAL": "GRADUATION_MATERIAL", "DEFENSE": "DEFENSE_SESSION",
    "ARCHIVE": "ARCHIVE_PACKAGE",
}


def teacher_action(db: Session, student_id: int, sender_id: int, lifecycle: dict) -> dict:
    """仅在校验指导关系后调用。路由、责任方和能否生成催办都由业务状态决定。"""
    cycle = get_active_cycle(db, student_id)
    step = next((s for s in lifecycle["steps"] if s["current"]), None)
    student = lifecycle["next_action"]
    key = step["key"] if step else None
    kind = _STAGE_TYPES.get(key)
    record_id = step.get("record_id") if step else None
    route = cta = None
    reminder = ""
    detail = student["description"]
    if not cycle or lifecycle["completed"] or not step:
        title = "流程已完成" if lifecycle["completed"] else "当前没有可推进的阶段"
        kind = record_id = None
    elif key in ("DEFENSE", "ARCHIVE"):
        title = f'{step["label"]} · {step["status_cn"]}'
        if key == "ARCHIVE" and not step["locked"] and step["status"] in ("NOT_SUBMITTED", "REVOKED"):
            reminder = "请在「成果归档」核对授权信息和归档材料，确认无误后提交。"
    elif step["status"] in ("SUBMITTED", "PENDING"):
        title = f'{step["label"]}待审核'
        detail = "学生已提交，请先核对当前版本并反馈意见，无需重复催交。"
        if record_id:
            route = workflow_path("TEACHER", kind, record_id)
            cta = "审核" + step["short_label"]
    elif step.get("submission_block"):
        title = f'{step["label"]}暂不能提交'
        detail = step["submission_block"]["message"]
    elif step["locked"] and student["route"] == "/student/task-book":
        book = db.scalar(select(TaskBook).where(TaskBook.cycle_id == cycle.id))
        kind, record_id = "TASK_BOOK", book.id if book else None
        if book and book.status == "ISSUED":
            title = "等待学生签收任务书"
            detail = "任务书已下发，学生签收后才能填写开题报告。"
            reminder = "请先在「毕业设计任务书」中查看并签收任务书，签收后即可填写开题报告。"
        else:
            title = "请先下发任务书"
            detail = "学生正在等待任务书，下发并签收后才能填写开题报告。"
        route, cta = f"/teacher/task-books?review={cycle.id}", "查看任务书" if reminder else "填写任务书"
    elif step["locked"] and student["route"] == "/student/guidance":
        pending = db.scalar(select(GuidanceRecord).where(
            GuidanceRecord.cycle_id == cycle.id, GuidanceRecord.student_id == student_id,
            GuidanceRecord.teacher_id == cycle.teacher_id, GuidanceRecord.status == "PENDING_FEEDBACK",
        ).order_by(GuidanceRecord.guidance_date, GuidanceRecord.id).limit(1))
        kind, record_id = "GUIDANCE_RECORD", pending.id if pending else None
        if pending:
            title, cta = f"第 {pending.week_no} 周周报待批阅", "批阅周报"
            route = workflow_path("TEACHER", kind, pending.id)
        else:
            title = "过程指导记录尚未补齐"
            reminder = detail
    elif step["locked"]:
        title = f'{step["label"]}尚未解锁'
    else:
        revising = step["revising"] or step["status"] in ("REJECTED", "RESUBMIT_REQUIRED")
        title = f'等待学生{"修改" if revising else "完成"}{step["label"]}'
        if revising:
            reminder = f'请对照上次审核意见修改{step["label"]}，核对后重新提交。'
        elif step.get("missing_requirements"):
            reminder = f'请在「{step["label"]}」中完成以下事项。' + "。".join(step["missing_requirements"])
        else:
            due = (step["deadline"] or "")[:10]
            when = f"在 {due} 前" if due and not step["overdue"] else "尽快" if step["overdue"] else "按计划"
            reminder = f'请{when}完成「{step["label"]}」的准备与提交，如有困难请及时联系我。'

    # 同一收件人只有当前导师自己的最近提醒参与校验，避免跨窗口重复发送。
    last = db.scalar(select(Reminder).where(
        Reminder.sender_id == sender_id, Reminder.student_id == student_id,
    ).order_by(Reminder.id.desc()).limit(1))
    # AI 建议引用近期周报。新交或批阅后，即使当前阶段没变，也不能复用原提醒。
    guidance = db.execute(select(GuidanceRecord.id, GuidanceRecord.status, GuidanceRecord.updated_at).where(
        GuidanceRecord.cycle_id == cycle.id, GuidanceRecord.student_id == student_id,
        GuidanceRecord.status.in_(("PENDING_FEEDBACK", "CONFIRMED")),
    ).order_by(GuidanceRecord.guidance_date.desc(), GuidanceRecord.id.desc()).limit(2)).all() if cycle else []
    context = [sender_id, student_id, cycle.id if cycle else None, kind, record_id, key,
               [(gid, state, updated.isoformat() if updated else None) for gid, state, updated in guidance],
               lifecycle["progress_percent"], lifecycle["risk_level"], lifecycle["risk_reason"],
               step and step["status"], step and step.get("version"), step and step.get("submitted_at"),
               lifecycle["deadline_info"],
               title, detail, reminder, last.id if last else None]
    return {
        "title": title, "detail": detail, "route": route, "cta": cta,
        "can_remind": bool(reminder), "reminder": reminder,
        "business_type": kind, "business_id": record_id,
        "context": hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest(),
        "last_reminder": {"content": last.content, "created_at": last.created_at.isoformat()} if last else None,
    }
