"""工作台简报的当年待办，只提供汇总和获授权的站内处理入口。"""
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.orm import Session

from app.core.exceptions import PermissionDeniedException
from app.core.permissions import CurrentUser
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TopicChangeRequest,
    TopicSelection,
)
from app.models.defense import ArchivePackage, DefenseDeferralRequest, ExcellenceNomination
from app.modules.excellence.review import pending_review
from app.shared import sysconfig
from app.shared.cycle import academic_year_for, active_cycle_ids
from app.shared.defense_queue import scheduling_queue, score_queue
from app.shared.task_book_queue import task_book_queue
from app.shared.topic_proposals import pending_proposals
from app.shared.workflow_links import workflow_path

# 与首页共用状态与文案，只有已经进入指导关系的材料和周报出现在学生名单。
_REPORT_REVIEWS = [
    ("开题报告", "OPENING_REPORT", OpeningReport, "SUBMITTED", "核对研究目标、方法和进度计划。"),
    ("中期材料", "MIDTERM_REPORT", MidtermReport, "SUBMITTED", "对照原计划核实已完成内容和遗留问题。"),
    ("终期材料", "FINAL_DEFENSE", FinalDefense, "SUBMITTED", "优先核实技术方案和验证结果。"),
    ("毕业材料", "GRADUATION_MATERIAL", GraduationMaterial, "SUBMITTED", "核对论文、附件和查重信息。"),
]
_WEEKLY_REVIEW = ("指导周报", "GUIDANCE_RECORD", GuidanceRecord, "PENDING_FEEDBACK", "确认本周成果并给出下一步建议。")


def _submitted(model):
    if model is ArchivePackage:
        return func.coalesce(model.updated_at, model.created_at)
    submitted = getattr(model, "submitted_at", None)
    return func.coalesce(submitted, model.created_at) if submitted is not None else model.created_at


def teacher_feedback_queue(teacher_id: int):
    """按流程实例关联，同一个学生可有多份待批阅记录。外层列表按本学年、有效指导关系过滤。"""
    return union_all(*(
        select(model.cycle_id.label("cycle_id"), model.id.label("record_id"),
               literal(label).label("label"), literal(kind).label("kind"), _submitted(model).label("since"))
        .join(GraduationCycle, GraduationCycle.id == model.cycle_id)
        .where(model.teacher_id == teacher_id, model.status == status, GraduationCycle.teacher_id == teacher_id,
               GraduationCycle.student_id == model.student_id)
        for label, kind, model, status, _ in [*_REPORT_REVIEWS, _WEEKLY_REVIEW]
    )).subquery()


def feedback_targets(db: Session, pending, cycle_ids: list[int]) -> dict:
    if not cycle_ids:
        return {}
    ranked = select(
        pending, func.count().over(partition_by=pending.c.cycle_id).label("jobs"),
        func.row_number().over(partition_by=pending.c.cycle_id,
                               order_by=(pending.c.since, pending.c.kind, pending.c.record_id)).label("seq"),
    ).where(pending.c.cycle_id.in_(cycle_ids)).subquery()
    return {
        row.cycle_id: {"label": row.label, "route": workflow_path("TEACHER", row.kind, row.record_id),
                       "count": row.jobs, "since": row.since.isoformat() if row.since else None}
        for row in db.execute(select(ranked).where(ranked.c.seq == 1))
    }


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
        *_REPORT_REVIEWS,
        ("换题申请", "TOPIC_CHANGE", TopicChangeRequest, stage, "核对换题原因和已完成工作的衔接。"),
        ("缓答辩申请", "DEFENSE_DEFERRAL", DefenseDeferralRequest, stage, "核实延期原因和场次安排。"),
    ]
    if teacher:
        items.append(_WEEKLY_REVIEW)
    else:
        items.extend([
            ("归档申请", "ARCHIVE_PACKAGE", ArchivePackage, "PENDING", "核对答辩结果和成果授权范围。"),
            ("推优提名", "EXCELLENCE", ExcellenceNomination, "NOMINATED", "核对推荐依据与最新正式结论，处理资格变化的已评奖项。"),
        ])
    counts = {}
    queue = []
    for label, kind, model, status, tip in items:
        condition = pending_review() if model is ExcellenceNomination else model.status == status
        filters = [condition, model.cycle_id.in_(cycles if model is TopicSelection else assigned)]
        if teacher:
            filters.append(model.teacher_id == user.profile_id)
        if model is TopicSelection:
            filters.append(TopicSelection.active_flag == 1)
        since = _submitted(model)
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

    # 自拟申报在立项前还没有流程编号，待办按意向导师归属过滤。
    if teacher:
        first = db.execute(pending_proposals().where(GraduationTopic.teacher_id == user.profile_id)
                           .with_only_columns(GraduationTopic.id, GraduationTopic.created_at,
                                              func.count().over().label("total"))
                           .order_by(GraduationTopic.created_at, GraduationTopic.id).limit(1)).first()
        if first:
            counts["自拟题目审批"] = first.total
            queue.append((first.created_at.isoformat() if first.created_at else "", {
                "title": f"自拟题目待审批 · {first.total} 项", "detail": "核对研究范围和预期成果，通过后将自动立项。",
                "route": workflow_path("TEACHER", "TOPIC_PROPOSAL", first.id),
                "cta": "审核自拟题目", "level": "high",
            }))

    if teacher and sysconfig.get_bool(db, "require_task_book_ack", False):
        first = db.execute(task_book_queue(user.profile_id).where(GraduationCycle.academic_year == year)
                           .add_columns(func.count().over().label("total"))
                           .order_by(TopicSelection.review_time, GraduationCycle.id).limit(1)).first()
        if first:
            counts["任务书下发"] = first.total
            queue.append((first.since.isoformat() if first.since else "", {
                "title": f"任务书待下发 · {first.total} 项", "detail": "学生签收后才能上传开题报告，请先核对并下发任务书原件。",
                "route": workflow_path("TEACHER", "TASK_BOOK_CYCLE", first.cycle_id),
                "cta": "上传任务书", "level": "high",
            }))

    # 评委授权来自场次分配，有可能与指导关系完全不同。只把类别和数量交给模型。
    grades = score_queue(examiner_id=user.profile_id if teacher else None).subquery()
    grade = db.execute(select(grades.c.record_id, grades.c.since, func.count().over().label("total"))
                       .where(grades.c.cycle_id.in_(cycles))
                       .order_by(grades.c.since, grades.c.record_id).limit(1)).first()
    if grade:
        label = "答辩评分" if teacher else "成绩核对"
        counts[label] = grade.total
        queue.append((grade.since.isoformat() if grade.since else "", {
            "title": f"{label}待处理 · {grade.total} 项",
            "detail": "已有学生到场，请按评分表核对并提交个人意见。" if teacher
                      else "评委评分已齐，请检查发布条件、复核记录和汇总预览。",
            "route": workflow_path(user.role, "DEFENSE_ASSIGNMENT", grade.record_id),
            "cta": "进入评分" if teacher else "核对成绩", "level": "high",
        }))

    if not teacher:
        waiting = scheduling_queue().subquery()
        first = db.execute(select(waiting.c.record_id, waiting.c.since, func.count().over().label("total"))
                           .where(waiting.c.academic_year == year)
                           .order_by(waiting.c.since, waiting.c.record_id).limit(1)).first()
        if first:
            counts["排期核对"] = first.total
            queue.append((first.since.isoformat() if first.since else "", {
                "title": f"终期排期待核对 · {first.total} 项", "detail": "毕业材料已通过，可核对资格并选择可用草稿。",
                "route": workflow_path("ADMIN", "DEFENSE_ELIGIBILITY", first.record_id),
                "cta": "核对答辩资格", "level": "high",
            }))

    high = db.scalar(select(func.count()).select_from(GraduationProcess).where(
        GraduationProcess.cycle_id.in_(assigned), GraduationProcess.risk_level == "HIGH",
    )) or 0
    actions = [entry for _, entry in sorted(queue, key=lambda item: item[0])]
    if high or not actions:
        actions.append({
            "title": f"关注 {high} 名高风险学生" if high else "查看学年进度",
            "detail": "逐人核对当前进度和阻塞原因，确认后再发送提醒。" if high else "暂无待处理的审核，可查看各阶段进展。",
            "route": ("/teacher/students?risk_level=HIGH" if high else "/teacher/students") if teacher else "/admin/progress",
            "cta": "查看进度", "level": "normal" if high else "info",
        })
    total = sum(counts.values())
    summary = f"{year} 学年有 {total} 项待处理记录，{high} 名学生被标记为高风险。"
    if total:
        summary += "各类待办按最早提交时间排列。"
    return {"学年": year, "待办": counts, "高风险人数": high}, actions[:3], summary
