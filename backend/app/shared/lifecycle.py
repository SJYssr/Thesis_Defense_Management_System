"""全生命周期 7 阶段引导视图(借鉴 TUM thesis-management Guided Workflow).

所有毕业完成判定、进度百分比与阻塞项严格读取 `ProgressService.compute()` 单一真源,
绝不另立口径; 本模块只做只读聚合, 不写数据库。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.defense import ArchivePackage
from app.models.enums import ProcessStage
from app.shared.cycle import formal_defense_snapshot, get_active_cycle
from app.shared.events import now
from app.shared.progress import ProgressService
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
    elif status == "READY":
        status_cn = "待发布结论"
        note = "评审已完成，等待教务管理员正式发布结论"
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
        note = "成果归档已批准，毕业流程全部完成"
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

    if st in ("REJECTED", "RESUBMIT_REQUIRED"):
        return {
            "step_key": key,
            "title": f"「{active['label']}」需要修改重交",
            "description": active.get("detail_note") or "请根据导师审核意见修改后重新提交。",
            "cta_label": f"立即修改{active['short_label']}",
            "route": active["route"],
            "urgency": "danger",
        }

    if st in ("SUBMITTED", "PENDING"):
        return {
            "step_key": key,
            "title": f"「{active['label']}」已提交，等待审核",
            "description": "如需补充或修正内容，可在审核前撤回为草稿重新提交。",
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
            "urgency": "warning" if st == "SCHEDULED" else "normal",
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
    desc = active.get("detail_note") or f"请按时完成{active['label']}的填写与提交。"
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


def build_full_lifecycle(db: Session, student_id: int) -> dict:
    """构造学生 7 阶段全生命周期视图 + 下一步行动向导 + 毕业阻塞项."""
    cycle = get_active_cycle(db, student_id)
    snapshot = ProgressService.compute(db, student_id, cycle)
    snap = GraduationWorkflowService.get_stage_snapshot(db, student_id)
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
        if done:
            overdue = False
        review_comment = getattr(obj, "review_comment", None) if obj is not None else None
        if done:
            note = "该阶段已通过审核"
        elif locked:
            note = lock_tip or "请先完成上一阶段"
        elif status in ("REJECTED", "RESUBMIT_REQUIRED") and review_comment:
            note = f"导师意见：{review_comment}"
        elif status in ("SUBMITTED", "PENDING"):
            note = "已提交，等待指导教师审核（审核前可撤回修改）"
        elif status == "DRAFT":
            note = "草稿已保存，完善后即可正式提交"
        else:
            note = f"当前可推进{label}"

        # 未选题时，选题步的路由优先指向题目中心
        effective_route = "/student/topics" if (stage_enum == ProcessStage.SELECTION and obj is None) else route

        steps.append({
            "key": stage_enum.value,
            "step_no": step_no,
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

    return {
        "completed": snapshot.completed,
        "percent": snapshot.percent,
        "current_stage": snapshot.stage,
        "blockers": snapshot.blockers,
        "steps": steps,
        "next_action": _next_action_for(steps, snapshot.completed, snapshot.blockers),
    }


def compact_lifecycle_steps(db: Session, student_id: int) -> tuple[list[dict], list[str]]:
    """供教师/管理员列表使用的精简 7 阶段状态点与阻塞项."""
    data = build_full_lifecycle(db, student_id)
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
