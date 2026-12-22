"""全生命周期 7 阶段引导视图(借鉴 TUM thesis-management Guided Workflow).

所有毕业完成判定、进度百分比与阻塞项严格读取 `ProgressService.compute()` 单一真源,
绝不另立口径; 本模块只做只读聚合, 不写数据库。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException
from app.models.business import GraduationMaterial, GraduationTopic, TaskBook
from app.models.defense import ArchivePackage
from app.models.enums import ProcessStage
from app.shared import sysconfig
from app.shared.cycle import academic_year_for, formal_defense_snapshot, get_active_cycle
from app.shared.events import now
from app.shared.progress import ProgressService
from app.shared.task_policy import submission_block
from app.shared.workflow import GraduationWorkflowService

_MATERIAL_STATUS_CN = {
    "NOT_SUBMITTED": "未开始",
    "DRAFT": "草稿中",
    "SUBMITTED": "待审核",
    "PENDING": "待审核",
    "APPROVED": "已通过",
    "REJECTED": "已驳回",
    "RESUBMIT_REQUIRED": "需修改重交",
    "CANCELLED": "已取消",
}

_ARCHIVE_STATUS_CN = {
    "NOT_SUBMITTED": "待归档",
    "PENDING": "审核中",
    "ARCHIVED": "已归档",
    "REVOKED": "已撤回",
}


def _deadline_meta(deadline) -> tuple[str | None, int | None, bool]:
    if deadline is None:
        return None, None, False
    days_left = (deadline - now()).days
    return deadline.isoformat(), days_left, days_left < 0


def _defense_step(defense: dict, material_approved: bool) -> dict:
    status = defense.get("status") or "NOT_SCHEDULED"
    decision = defense.get("decision")
    score = defense.get("score")
    done = status == "PUBLISHED" and decision == "PASS"

    if done:
        status_cn = f"已通过 ({score}分)" if score is not None else "已通过"
        note = "正式答辩已通过，可继续办理成果归档"
    elif status == "PUBLISHED" and decision == "FAIL":
        status_cn = f"未通过 ({score}分)" if score is not None else "未通过"
        note = "正式答辩未通过，请关注后续补答辩或学院安排"
    elif status == "PUBLISHED" and decision == "POSTPONED":
        status_cn = "延期答辩"
        note = "答辩已延期，请留意最新答辩场次通知"
    elif status in ("WITHDRAWN", "UNDER_REVIEW"):
        status_cn = "成绩复核中"
        note = "评委评分或结论正在复核，发布后自动更新"
    elif status in ("READY", "PENDING", "SCORES_SUBMITTED"):
        status_cn = "待学院核对"
        note = "评委评分已齐备，等待学院核对和发布正式结论" if status == "SCORES_SUBMITTED" else "学院正在核对评分，正式结论发布后自动更新"
    elif status == "SCORING":
        status_cn = "评委评分中"
        note = "已登记到场，评分完成后将由学院核对并发布正式结论"
    elif status in ("CHECK_IN", "AWAITING_ATTENDANCE"):
        status_cn = "待登记到场" if status == "CHECK_IN" else "待核对出席记录"
        note = "答辩已开始，请按场次安排参加答辩" if status == "CHECK_IN" else "场次已结束，如已出席请联系学院核对记录"
    elif status in ("ABSENT", "POSTPONED", "RETAKE"):
        status_cn = {"ABSENT": "缺席待处理", "POSTPONED": "答辩已延期", "RETAKE": "待补答辩"}[status]
        note = "请在「我的答辩」查看席位状态，联系学院确认下一次安排"
    elif status == "SCHEDULED" and defense.get("acknowledged_at"):
        status_cn = "已确认安排"
        note = "已确认答辩时间与地点，请按时参加。若学院改期，系统会重新提醒"
    elif status == "SCHEDULED":
        status_cn = "已排期"
        note = "已安排正式答辩，请在「我的答辩」确认时间与地点"
    else:
        status_cn = "待排期" if material_approved else "未解锁"
        note = "毕业材料已通过，等待学院安排正式答辩场次" if material_approved else "需先完成前置毕业材料提交与审核"

    return {
        "key": "DEFENSE",
        "step_no": 6,
        "label": "正式答辩与评分",
        "short_label": "答辩",
        "status": "APPROVED" if done else status,
        "status_cn": status_cn,
        "done": done,
        "locked": not material_approved and status == "NOT_SCHEDULED",
        "block_reason": None if (material_approved or status != "NOT_SCHEDULED") else "请先完成前置毕业材料审核",
        "route": "/student/my-defense",
        "teacher_route": "/teacher/review-workbench",
        "acknowledged_at": defense.get("acknowledged_at"),
        "deadline": None,
        "days_left": None,
        "overdue": False,
        "submitted_at": None,
        "reviewed_at": defense.get("published_at"),
        "detail_note": note,
    }


def _archive_step(archive: ArchivePackage | None, defense_passed: bool, material_approved: bool) -> dict:
    raw_status = archive.status if archive is not None else "NOT_SUBMITTED"
    done = raw_status == "ARCHIVED"
    unlocked = defense_passed and material_approved

    if done:
        status_cn = "已归档"
        note = "成果归档已批准" if unlocked else "成果已归档，请核对最新答辩结论和材料审核状态"
    elif raw_status == "PENDING":
        status_cn = "归档审核中"
        note = "归档包已提交，等待管理员审核确认"
    elif raw_status == "REVOKED":
        status_cn = "归档已撤回"
        note = "归档曾被撤回，请核对材料并重新申请归档"
    else:
        status_cn = "待归档" if unlocked else "未解锁"
        note = "正式答辩已通过，请前往「成果归档」确认归档与公开授权" if unlocked else "正式答辩通过后解锁归档"

    return {
        "key": "ARCHIVE",
        "step_no": 7,
        "label": "成果归档与毕业判定",
        "short_label": "归档",
        "status": "APPROVED" if done else raw_status,
        "status_cn": status_cn,
        "done": done,
        "locked": not unlocked and not done and raw_status == "NOT_SUBMITTED",
        "block_reason": None if (unlocked or done or raw_status != "NOT_SUBMITTED") else "正式答辩通过且毕业材料审核通过后开放归档",
        "route": "/student/my-archive",
        "teacher_route": "/teacher/students",
        "deadline": None,
        "days_left": None,
        "overdue": False,
        "submitted_at": archive.created_at.isoformat() if archive and getattr(archive, "created_at", None) else None,
        "reviewed_at": archive.archived_at.isoformat() if archive and archive.archived_at else None,
        "detail_note": note,
    }


def _next_action_for(steps: list[dict], completed: bool, blockers: list[str]) -> dict:
    if completed:
        return {
            "step_key": "ARCHIVE",
            "title": "毕业设计全流程已完成",
            "description": "全部阶段材料、正式答辩与成果归档均已通过，可在「成果归档」查看授权与下载记录。",
            "cta_label": "查看毕业成果",
            "route": "/student/my-archive",
            "urgency": "done",
        }

    active = next((s for s in steps if not s["done"]), steps[-1])
    key = active["key"]
    st = active["status"]
    overdue = bool(active.get("overdue"))

    if st in ("REJECTED", "RESUBMIT_REQUIRED") or active.get("revising"):
        return {
            "step_key": key,
            "title": f"「{active['label']}」需要修改重交",
            "description": active.get("detail_note") or "请根据导师审核意见修改后重新提交。",
            "cta_label": (f"重新上传{active['short_label']}" if key in ("OPENING", "MIDTERM", "FINAL")
                          else f"查看{active['short_label']}"),
            "route": active["route"],
            "urgency": "danger",
        }

    if st in ("SUBMITTED", "PENDING") and key not in ("ARCHIVE", "DEFENSE"):
        return {
            "step_key": key,
            "title": f"「{active['label']}」已提交，等待审核",
            "description": active["detail_note"],
            "cta_label": f"查看{active['short_label']}状态",
            "route": active["route"],
            "urgency": "normal",
        }

    if key == "SELECTION":
        return {
            "step_key": "SELECTION",
            "title": "第 1 步：完成毕业设计选题",
            "description": "前往题目中心浏览可选课题并提交选题申请，待导师审核通过后自动开启后续阶段。",
            "cta_label": "前往题目中心",
            "route": "/student/topics",
            "urgency": "danger" if overdue else "warning",
        }

    if key == "DEFENSE":
        return {
            "step_key": "DEFENSE",
            "title": f"第 6 步：{active['status_cn']}",
            "description": active["detail_note"],
            "cta_label": "查看我的答辩",
            "route": "/student/my-defense",
            "urgency": "warning" if ((st == "SCHEDULED" and not active.get("acknowledged_at"))
                                     or st in ("CHECK_IN", "ABSENT", "AWAITING_ATTENDANCE")) else "normal",
        }

    if key == "ARCHIVE":
        return {
            "step_key": "ARCHIVE",
            "title": f"第 7 步：{active['status_cn']}",
            "description": active["detail_note"],
            "cta_label": "前往成果归档",
            "route": "/student/my-archive",
            "urgency": "normal",
        }

    urgency = "danger" if overdue else ("warning" if active.get("days_left") is not None and active["days_left"] <= 7 else "normal")
    desc = active.get("detail_note") or f"请按时上传{active['label']}，预览核对后提交审核。"
    if blockers and len(blockers) > 1:
        desc = f"{desc}（距离毕业还需完成 {len(blockers)} 项）"
    return {
        "step_key": key,
        "title": f"第 {active['step_no']} 步：推进「{active['label']}」",
        "description": desc,
        "cta_label": f"前往{active['short_label']}",
        "route": active["route"],
        "urgency": urgency,
    }


def _student_action(db: Session, student_id: int, steps: list[dict], completed: bool, blockers: list[str]) -> dict:
    """先看流程状态，再核验实际写入口；待审、已完成的节点不再催学生重复提交。"""
    default = _next_action_for(steps, completed, blockers)
    active = next((s for s in steps if s["current"]), None)
    if completed or not active:
        return default
    key = active["key"]
    if key in ("DEFENSE", "ARCHIVE") or active["status"] in ("SUBMITTED", "PENDING"):
        return default

    def action(title: str, description: str, route: str, cta: str, urgency: str = "normal") -> dict:
        return {"step_key": key, "title": title, "description": description,
                "cta_label": cta, "route": route, "urgency": urgency}

    if key == "SELECTION":
        proposal_id = db.scalar(select(GraduationTopic.id).where(
            GraduationTopic.proposer_student_id == student_id, GraduationTopic.status == "PROPOSED",
            GraduationTopic.deleted_at.is_(None),
        ).limit(1))
        if proposal_id:
            active.update(status="PENDING", status_cn="自拟题目待审核", route="/student/topics", overdue=False,
                          detail_note="导师审核通过后会自动完成选题，无需重复申请。")
            return action("自拟题目待审核", active["detail_note"], "/student/topics", "查看申报进度")
        try:
            ProgressService.ensure_selection_window_open(db)
        except BusinessException as exc:
            if exc.code != 40003:
                raise
            block = {"kind": "SELECTION_WINDOW", "message": exc.message}
        else:
            block = submission_block(db, student_id, key, academic_year_for(db))
    else:
        access = GraduationWorkflowService.stage_access(db, student_id, ProcessStage(key))
        if reason := access["edit_block_reason"]:
            active.update(locked=True, status_cn="待解锁", block_reason=reason, detail_note=reason)
            return action(f"{active['label']}尚未解锁", reason, access["edit_block_route"],
                          access["edit_block_cta"], "warning")
        block = access["submission_block"]
    if block:
        active["submission_block"] = block
        active["detail_note"] = block["message"]
        if key == "SELECTION":
            return action("选题暂不能提交", block["message"], "/student/topics", "浏览题目")
        return action(f"{active['label']}暂不能提交", block["message"] + "。仍可继续准备材料。",
                      active["route"], "继续准备材料", "normal" if block["kind"] == "NOT_OPEN" else "warning")
    if key == "MATERIAL":
        cycle = get_active_cycle(db, student_id)
        material = db.scalar(select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id)) if cycle else None
        missing = GraduationWorkflowService.material_requirements(db, material)
        if missing:
            active["missing_requirements"] = missing
            if active["status"] not in ("REJECTED", "RESUBMIT_REQUIRED") and not active["revising"]:
                return action("毕业材料还需补齐", "。".join(missing), active["route"], "补齐毕业材料", "warning")
    return default


def build_full_lifecycle(db: Session, student_id: int, *, with_action: bool = True,
                         stage_snapshot: dict | None = None) -> dict:
    """构造学生 7 阶段全生命周期视图 + 下一步行动向导 + 毕业阻塞项."""
    cycle = get_active_cycle(db, student_id)
    snapshot = ProgressService.compute(db, student_id, cycle)
    snap = stage_snapshot if stage_snapshot is not None else GraduationWorkflowService.get_stage_snapshot(db, student_id)
    schedule = ProgressService.get_active_schedule(db)
    defense = formal_defense_snapshot(db, student_id)
    archive = (
        db.execute(
            select(ArchivePackage).where(ArchivePackage.cycle_id == cycle.id).order_by(ArchivePackage.id.desc())
        ).scalars().first()
        if cycle is not None
        else None
    )

    stage_specs = [
        (1, ProcessStage.SELECTION, "双向选题", "选题", snap["selection"], "/student/selection", "/teacher/selections",
         schedule.selection_end if schedule else None, None),
        (2, ProcessStage.OPENING, "开题报告", "开题", snap["opening"], "/student/opening", "/teacher/opening",
         schedule.opening_end if schedule else None, "选题通过后解锁开题报告"),
        (3, ProcessStage.MIDTERM, "中期检查", "中期", snap["midterm"], "/student/midterm", "/teacher/midterm",
         schedule.midterm_end if schedule else None, "开题报告通过后解锁中期检查"),
        (4, ProcessStage.FINAL, "终期答辩材料", "终期", snap["final"], "/student/final", "/teacher/final",
         schedule.final_end if schedule else None, "中期检查通过后解锁终期材料"),
        (5, ProcessStage.MATERIAL, "毕业论文与材料", "毕业材料", snap["material"], "/student/material", "/teacher/materials",
         schedule.material_end if schedule else None, "终期材料通过后解锁毕业材料提交"),
    ]

    steps: list[dict] = []
    prev_done = True
    for step_no, stage_enum, label, short_label, obj, route, teacher_route, deadline, lock_tip in stage_specs:
        status = obj.status if obj is not None else "NOT_SUBMITTED"
        done = status == "APPROVED"
        locked = (not prev_done) and (not done) and status == "NOT_SUBMITTED"
        dl_iso, days_left, overdue = _deadline_meta(deadline)
        if done or status in ("SUBMITTED", "PENDING"):
            overdue = False
        review_comment = getattr(obj, "review_comment", None) if obj is not None else None
        if done:
            note = "该阶段已通过审核"
        elif locked:
            note = lock_tip or "请先完成上一阶段"
        elif status in ("REJECTED", "RESUBMIT_REQUIRED") and review_comment:
            note = f"导师意见：{review_comment}"
        elif status in ("SUBMITTED", "PENDING"):
            note = "导师正在审核选题，无需重复申请。" if stage_enum == ProcessStage.SELECTION else "已提交，等待指导教师审核，无需重复提交。"
        elif status == "DRAFT" and review_comment:
            note = f"请继续对照上次审核意见修改。{review_comment}"
        elif status == "DRAFT" and getattr(obj, "file_id", None):
            note = "文件已上传，核对原件后即可提交审核"
        elif status == "DRAFT":
            note = "草稿已保存，完成准备后即可正式提交"
        else:
            note = f"当前可推进{label}"

        # 未选题时，选题步的路由优先指向题目中心
        effective_route = "/student/topics" if (stage_enum == ProcessStage.SELECTION and obj is None) else route

        steps.append({
            "key": stage_enum.value,
            "step_no": step_no,
            "record_id": obj.id if obj else None,
            "revising": status == "DRAFT" and bool(review_comment),
            "version": getattr(obj, "current_version", None),
            "label": label,
            "short_label": short_label,
            "status": status,
            "status_cn": "未解锁" if locked else _MATERIAL_STATUS_CN.get(status, status),
            "done": done,
            "locked": locked,
            "block_reason": lock_tip if locked else None,
            "route": effective_route,
            "teacher_route": teacher_route,
            "deadline": dl_iso,
            "days_left": days_left,
            "overdue": overdue,
            "submitted_at": obj.submitted_at.isoformat() if obj and getattr(obj, "submitted_at", None) else None,
            "reviewed_at": obj.reviewed_at.isoformat() if obj and getattr(obj, "reviewed_at", None) else None,
            "detail_note": note,
        })
        prev_done = done

    material_approved = steps[4]["done"]
    defense_step = _defense_step(defense, material_approved)
    archive_step = _archive_step(archive, defense_step["done"], material_approved)
    steps.extend([defense_step, archive_step])

    # 标记唯一 current 节点
    current_marked = False
    for s in steps:
        if not s["done"] and not current_marked:
            s["current"] = True
            current_marked = True
        else:
            s["current"] = False

    action = _student_action(db, student_id, steps, snapshot.completed, snapshot.blockers) if with_action else None
    summary = {}
    if with_action:
        active = next((s for s in steps if s["current"]), None)
        due = active if active and active["status"] not in ("PENDING", "SUBMITTED") and not snapshot.completed else None
        risk, reason = ProgressService.compute_risk(db, student_id, cycle, snapshot=snapshot)
        if active and active["status"] == "PENDING" and active["key"] == "SELECTION":
            risk, reason = "NORMAL", None
        summary = {
            "progress_percent": snapshot.percent,
            "current_stage_cn": active["label"] if active and not snapshot.completed else "已完成",
            "deadline_info": {"has_schedule": schedule is not None, "deadline": due and due["deadline"],
                              "days_left": due and due["days_left"]},
            "risk_level": risk, "risk_reason": reason,
        }
    return {
        **summary,
        "completed": snapshot.completed,
        "percent": snapshot.percent,
        "current_stage": snapshot.stage,
        "blockers": snapshot.blockers,
        "steps": steps,
        "next_action": action,
    }


def student_workbench(db: Session, student_id: int) -> dict:
    """首页和 AI 简报共享当前学生可行动的待办。等待审核的进度只放在下一步卡片。"""
    lifecycle = build_full_lifecycle(db, student_id)
    cycle = get_active_cycle(db, student_id)
    tb = db.scalar(select(TaskBook.status).where(TaskBook.cycle_id == cycle.id)) if cycle else None
    tb = tb or "NOT_CREATED"
    tb_cn = {"NOT_CREATED": "待导师下发", "DRAFT": "导师起草中", "ISSUED": "待签收", "ACKNOWLEDGED": "已签收"}
    confirmed, pending = GraduationWorkflowService.guidance_counts(db, cycle.id) if cycle else (0, 0)
    minimum = sysconfig.get_int(db, "min_guidance_records", 0)
    limit = sysconfig.get_int(db, "max_plagiarism_rate", 30)
    material = db.scalar(select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id)) if cycle else None
    rate = float(material.plagiarism_rate) if material and material.plagiarism_rate is not None else None
    next_action = lifecycle["next_action"]
    items = []

    def add(text: str, path: str, *, warn: bool = False) -> None:
        if not any(item["path"] == path for item in items):
            items.append({"text": text, "path": path, "level": "warn" if warn else "info"})

    active = next((step for step in lifecycle["steps"] if step["current"]), None)
    if active and not lifecycle["completed"]:
        if tb == "ISSUED":
            add("导师已下发毕业设计任务书，请查阅并签收", "/student/task-book", warn=True)
        if lifecycle["steps"][0]["done"] and not lifecycle["steps"][3]["done"] and minimum > confirmed:
            remaining = minimum - confirmed - pending
            if remaining > 0:
                add(f"周报已确认 {confirmed}/{minimum} 次，{pending} 次待批阅，还需提交 {remaining} 次",
                    "/student/guidance", warn=True)
        if rate is not None and rate > limit and material.status not in ("APPROVED", "SUBMITTED"):
            add(f"毕业材料查重率 {rate:g}% 超过上限 {limit}%，请修改后更新", "/student/material", warn=True)
        if (not active["locked"] and active["status"] not in ("SUBMITTED", "PENDING")
                and not active.get("submission_block") and active["key"] != "DEFENSE"):
            add(next_action["title"], next_action["route"], warn=next_action["urgency"] == "danger")
        if lifecycle["risk_reason"]:
            add(lifecycle["risk_reason"], "/student/progress", warn=True)

    return {
        "cards": {
            **{k: lifecycle[k] for k in ("progress_percent", "current_stage", "current_stage_cn", "risk_level")},
            "task_book_status": tb, "task_book_status_cn": tb_cn.get(tb, tb),
            "guidance_confirmed": confirmed, "guidance_pending": pending, "guidance_min_required": minimum,
            "plagiarism_rate": rate, "plagiarism_passed": rate <= limit if rate is not None else None,
        },
        "deadline_info": lifecycle["deadline_info"],
        "next_action": next_action,
        "action_context": {
            "completed": lifecycle["completed"],
            "cycle_id": cycle.id if cycle else None, "academic_year": cycle.academic_year if cycle else academic_year_for(db),
            "status": active["status_cn"] if active else "已完成",
            "version": active.get("version") if active else None,
            "waiting": bool(active and (active["status"] in ("SUBMITTED", "PENDING") or active["locked"]
                                        or active.get("submission_block") or active["key"] == "DEFENSE")),
        },
        "todos": [item["text"] for item in items],
        "todo_items": items,
    }


def compact_lifecycle_steps(db: Session, student_id: int) -> tuple[list[dict], list[str]]:
    """供教师/管理员列表使用的精简 7 阶段状态点与阻塞项."""
    data = build_full_lifecycle(db, student_id, with_action=False)
    compact = [
        {
            "key": s["key"],
            "short_label": s["short_label"],
            "status": s["status"],
            "status_cn": s["status_cn"],
            "done": s["done"],
            "current": s["current"],
            "overdue": s["overdue"],
        }
        for s in data["steps"]
    ]
    return compact, data["blockers"]
