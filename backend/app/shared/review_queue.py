"""工作台简报的当年待办，只提供汇总和获授权的站内处理入口。"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import PermissionDeniedException
from app.core.permissions import CurrentUser
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TopicChangeRequest,
    TopicSelection,
)
from app.models.defense import ArchivePackage, DefenseDeferralRequest, ExcellenceNomination
from app.shared.cycle import academic_year_for, active_cycle_ids
from app.shared.workflow_links import workflow_path


def review_queue(db: Session, user: CurrentUser) -> tuple[dict, list[dict], str]:
    teacher = user.role == "TEACHER"
    if (teacher and not user.profile_id) or user.role not in ("ADMIN", "TEACHER"):
        raise PermissionDeniedException()
    year = academic_year_for(db)
    cycles = select(GraduationCycle.id).where(
        GraduationCycle.academic_year == year, GraduationCycle.id.in_(active_cycle_ids()),
    )
    # 选题待审时 cycle 尚未绑定导师，以本人收到的申请为准。其余记录同时匹配当前指导关系。
    assigned = cycles.where(GraduationCycle.teacher_id == user.profile_id) if teacher else cycles
    stage = "PENDING_TEACHER" if teacher else "PENDING_ADMIN"
    items = [
        ("选题申请", "TOPIC_SELECTION", TopicSelection, "PENDING", "先核对题目名额和学生申请理由。"),
        ("开题报告", "OPENING_REPORT", OpeningReport, "SUBMITTED", "核对研究目标、方法和进度计划。"),
        ("中期材料", "MIDTERM_REPORT", MidtermReport, "SUBMITTED", "对照原计划核实已完成内容和遗留问题。"),
        ("终期材料", "FINAL_DEFENSE", FinalDefense, "SUBMITTED", "优先核实技术方案和验证结果。"),
        ("毕业材料", "GRADUATION_MATERIAL", GraduationMaterial, "SUBMITTED", "核对论文、附件和查重信息。"),
        ("换题申请", "TOPIC_CHANGE", TopicChangeRequest, stage, "核对换题原因和已完成工作的衔接。"),
        ("缓答辩申请", "DEFENSE_DEFERRAL", DefenseDeferralRequest, stage, "核实延期原因和场次安排。"),
    ]
    if teacher:
        items.append(("指导周报", "GUIDANCE_RECORD", GuidanceRecord, "PENDING_FEEDBACK", "确认本周成果并给出下一步建议。"))
    else:
        items.extend([
            ("归档申请", "ARCHIVE_PACKAGE", ArchivePackage, "PENDING", "核对答辩结果和成果授权范围。"),
            ("推优提名", "EXCELLENCE", ExcellenceNomination, "NOMINATED", "核对推荐依据和公开授权。"),
        ])
    counts = {}
    queue = []
    for label, kind, model, status, tip in items:
        filters = [model.status == status, model.cycle_id.in_(cycles if model is TopicSelection else assigned)]
        if teacher:
            filters.append(model.teacher_id == user.profile_id)
        if model is TopicSelection:
            filters.append(TopicSelection.active_flag == 1)
        submitted = getattr(model, "submitted_at", None)
        since = func.coalesce(submitted, model.created_at) if submitted is not None else model.created_at
        # 计数与最早一条来自同一个窗口，不向模型发送姓名、题目、ID 或审核意见。
        row = db.execute(select(model.id, since, func.count().over()).where(*filters)
                         .order_by(since, model.id).limit(1)).first()
        if not row:
            continue
        record_id, created, count = row
        counts[label] = count
        when = created.isoformat() if created else ""
        queue.append((when, {
            "title": f"{label}待处理 · {count} 项", "detail": tip,
            "route": workflow_path(user.role, kind, record_id),
            "cta": "查看最早一项" if kind in ("TOPIC_SELECTION", "OPENING_REPORT", "MIDTERM_REPORT",
                                             "FINAL_DEFENSE", "GRADUATION_MATERIAL", "GUIDANCE_RECORD") else "查看申请",
            "level": "high",
        }))

    high = db.scalar(select(func.count()).select_from(GraduationProcess).where(
        GraduationProcess.cycle_id.in_(assigned), GraduationProcess.risk_level == "HIGH",
    )) or 0
    actions = [entry for _, entry in sorted(queue, key=lambda item: item[0])]
    if high or not actions:
        actions.append({
            "title": f"关注 {high} 名高风险学生" if high else "查看学年进度",
            "detail": "逐人核对当前进度和阻塞原因，确认后再发送提醒。" if high else "暂无待处理的审核，可查看各阶段进展。",
            "route": "/teacher/students" if teacher else "/admin/progress",
            "cta": "查看进度", "level": "normal" if high else "info",
        })
    total = sum(counts.values())
    summary = f"{year} 学年有 {total} 项待处理记录，{high} 名学生被标记为高风险。"
    if total:
        summary += "各类待办按最早提交时间排列。"
    return {"学年": year, "待办": counts, "高风险人数": high}, actions[:3], summary
