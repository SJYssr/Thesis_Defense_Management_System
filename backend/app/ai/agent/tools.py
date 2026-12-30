"""Agent 只读工具注册表(P10-C).

设计要点:
1. **身份只能由系统注入**: 每个工具从 AgentContext.student_id 取归属, 调用方(LLM)
   传 student_id/studentId/sid 一律拒绝(AgentToolError), 而不是"静默忽略后返回空" ——
   静默忽略会让越权尝试看起来成功, 排查时无从判断是被过滤还是没数据。
2. **只读**: 全部工具只做 select / 计算, 不写库、不调外部副作用接口。
3. **失败不炸循环**: 工具异常由 AgentToolbox.execute 转成 {"error": ...} 观察结果,
   交给决策循环继续推理(见 loop.py)。
4. 工具清单要能被 LLM 以 JSON 选择, 因此提供 tools_prompt() 渲染成一段紧凑文本。
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.rag.retriever import HybridRetriever
from app.models.enums import AIDocumentType

# 检索类工具: 计入 agent_max_retrieval_rounds 预算
RETRIEVAL_TOOLS = frozenset({"search_knowledge", "search_regulations"})

# 全局知识库文档类型(答辩规范 / 参考资料), 与 AIDocumentType 枚举保持一致
GLOBAL_DOCUMENT_TYPES = (AIDocumentType.DEFENSE_RULE.value, AIDocumentType.REFERENCE.value)

# 归属身份参数名: 任何工具都不接受调用方指定
IDENTITY_ARG_NAMES = frozenset({
    "student_id", "studentId", "student", "sid", "owner_id", "profile_id", "user_id",
    "teacher_id", "teacherId", "tid",
})

_MAX_TOP_K = 10


class AgentToolError(RuntimeError):
    """工具参数非法/越权/执行失败. 由注册表捕获成 observation, 不向上抛。"""


@dataclass(frozen=True)
class AgentContext:
    """一次 Super-Agent / Agent-RAG 会话的身份上下文(不可由 LLM 改写)."""

    student_id: int | None = None
    user_id: int | None = None
    scene: str = "QA"
    history: list[dict] | None = field(default=None, compare=False)
    role: str = "STUDENT"
    teacher_id: int | None = None

    def __post_init__(self) -> None:
        role = str(self.role or "STUDENT").upper()
        if role == "STUDENT":
            if not isinstance(self.student_id, int) or self.student_id <= 0:
                raise AgentToolError("AgentContext.student_id 必须是正整数(身份由系统注入)")
        elif role == "TEACHER":
            if not isinstance(self.teacher_id, int) or self.teacher_id <= 0:
                raise AgentToolError("AgentContext.teacher_id 必须是正整数(身份由系统注入)")
        elif role != "ADMIN":
            raise AgentToolError(f"不支持的角色上下文: {role}")


def _reject_identity_args(args: dict) -> None:
    for key in args:
        if str(key) in IDENTITY_ARG_NAMES:
            raise AgentToolError(
                f"参数 {key} 不允许由调用方指定: 学生身份只能由系统注入, 拒绝跨学生访问")


def _require_query(value: Any, tool: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise AgentToolError(f"{tool} 缺少必填参数 query")
    return text[:500]


def _clean_document_types(values: Any) -> list[str] | None:
    """枚举白名单: 未知类型直接拒绝(不静默丢弃, 否则检索面被悄悄放大/缩小)."""
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set)):
        raise AgentToolError("document_types 必须是字符串数组")
    allowed = {t.value for t in AIDocumentType}
    out: list[str] = []
    for value in values:
        text = str(value)
        if text not in allowed:
            raise AgentToolError(f"未知文档类型 {text!r}; 只能取 {sorted(allowed)}")
        if text not in out:
            out.append(text)
    return out or None


def _clean_top_k(value: Any, default: int = 6) -> int:
    if value is None:
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise AgentToolError(f"top_k 必须是整数, 收到 {value!r}") from None
    if number < 1 or number > _MAX_TOP_K:
        raise AgentToolError(f"top_k 必须在 1..{_MAX_TOP_K} 之间, 收到 {number}")
    return number


def _result_refs(chunks: list) -> list[dict]:
    items = []
    for index, chunk in enumerate(chunks, 1):
        items.append({
            "ref": index,
            "chunk_id": chunk.chunk_id, "document_id": chunk.document_id,
            "document_version": chunk.extra.get("document_version"),
            "chunk_index": chunk.extra.get("chunk_index"), "document_name": chunk.extra.get("document_name"),
            "document_type": chunk.document_type, "channels": chunk.extra.get("channels", []),
            "vector_kind": chunk.extra.get("vector_kind"),
            "section": chunk.section_title,
            "score": chunk.score,
            "content": chunk.content or "",  # 由 append_sources 按完整句子控制预算，不能截断金额、单位或限制条件。
        })
    return items


# ---------- 工具实现 ----------

def _search_knowledge(db: Session, ctx: AgentContext, query: Any = None,
                      document_types: Any = None, top_k: Any = None) -> list[dict]:
    """本人私有库 + 全局库混合检索."""
    text = _require_query(query, "search_knowledge")
    types = _clean_document_types(document_types)
    chunks = HybridRetriever(db, current_only=True).retrieve(text, ctx.student_id, types,
                                          top_k=_clean_top_k(top_k))
    return _result_refs(chunks)


def _search_regulations(db: Session, ctx: AgentContext, query: Any = None,
                        top_k: Any = None) -> list[dict]:
    """只检索全局知识库(答辩规范 / 参考资料)."""
    text = _require_query(query, "search_regulations")
    # 校级规范必须明确来源于全局库，任何角色的个人文档都不能冒充校规。
    chunks = HybridRetriever(db, current_only=True).retrieve(text, None,
                                          list(GLOBAL_DOCUMENT_TYPES),
                                          top_k=_clean_top_k(top_k, default=5))
    return _result_refs(chunks)


def _get_my_progress(db: Session, ctx: AgentContext) -> dict:
    from app.ai.rag.evidence import pending_requirements
    from app.shared.progress import STAGE_LABELS, ProgressService

    snapshot = ProgressService.compute(db, ctx.student_id)
    return {
        "percent": snapshot.percent,
        "stage": snapshot.stage,
        "stage_cn": STAGE_LABELS.get(snapshot.stage, snapshot.stage),
        "completed": snapshot.completed,
        "blockers": pending_requirements(snapshot.blockers),
    }


def _get_my_topic(db: Session, ctx: AgentContext) -> dict:
    from app.models.business import GraduationTopic, TopicSelection
    from app.shared.cycle import get_active_cycle

    cycle = get_active_cycle(db, ctx.student_id)
    if cycle is None:
        return {"topic": None, "note": "当前没有进行中的毕设流程"}
    stmt = select(TopicSelection).where(TopicSelection.student_id == ctx.student_id, TopicSelection.active_flag == 1,
                                        TopicSelection.cycle_id == cycle.id)
    selection = db.execute(stmt.order_by(TopicSelection.id.desc()).limit(1)).scalars().first()
    if selection is None:
        return {"topic": None, "note": "该学生当前没有有效选题记录"}
    topic = db.get(GraduationTopic, selection.topic_id)
    return {
        "title": topic.title if topic else None,
        "selection_status": selection.status,
        "cycle_id": selection.cycle_id,
        "topic_type": topic.topic_type if topic else None,
        "difficulty": topic.difficulty if topic else None,
        "source": (f"出题教师 #{topic.teacher_id}" if topic else "题目已删除"),
        "publish_time": (topic.publish_time.isoformat(timespec="minutes")
                         if topic and topic.publish_time else None),
        "reason": (selection.student_reason or "")[:200],
    }


def _get_my_stage_status(db: Session, ctx: AgentContext) -> list[dict]:
    """四个阶段材料的当前状态(按当前学年流程实例取)."""
    from app.models.business import (
        FinalDefense,
        GraduationMaterial,
        MidtermReport,
        OpeningReport,
        TopicSelection,
    )
    from app.shared.cycle import get_active_cycle

    cycle = get_active_cycle(db, ctx.student_id)
    if cycle is None:
        return []

    def _latest(model) -> str | None:
        stmt = select(model).where(model.student_id == ctx.student_id, model.cycle_id == cycle.id)
        row = db.execute(stmt.order_by(model.id.desc()).limit(1)).scalars().first()
        return row.status if row else None

    sel_stmt = select(TopicSelection).where(TopicSelection.student_id == ctx.student_id,
                                            TopicSelection.active_flag == 1, TopicSelection.cycle_id == cycle.id)
    selection = db.execute(sel_stmt.order_by(TopicSelection.id.desc()).limit(1)).scalars().first()

    stages = [("SELECTION", selection.status if selection else None)]
    stages.append(("OPENING", _latest(OpeningReport)))
    stages.append(("MIDTERM", _latest(MidtermReport)))
    stages.append(("FINAL", _latest(FinalDefense)))
    stages.append(("MATERIAL", _latest(GraduationMaterial)))
    return [{"stage": stage, "status": status or "NOT_SUBMITTED"} for stage, status in stages]


def _get_rubric(db: Session, ctx: AgentContext) -> dict:
    """评分维度与权重快照(只读). 优先匹配学生当前学年与学院, 无启用配置时返回空数组."""
    from app.models.defense import ReviewRubric
    from app.models.user import StudentProfile
    from app.shared.cycle import academic_year_for, get_active_cycle

    cycle = get_active_cycle(db, ctx.student_id)
    year = cycle.academic_year if cycle is not None else academic_year_for(db)
    student = db.get(StudentProfile, ctx.student_id)
    college_id = student.college_id if student is not None else None

    rubric = None
    if college_id is not None:
        rubric = db.execute(
            select(ReviewRubric).where(
                ReviewRubric.enabled == 1, ReviewRubric.academic_year == year, ReviewRubric.college_id == college_id
            ).order_by(ReviewRubric.id.desc()).limit(1)
        ).scalars().first()
    if rubric is None:
        rubric = db.execute(
            select(ReviewRubric).where(
                ReviewRubric.enabled == 1, ReviewRubric.academic_year == year, ReviewRubric.college_id.is_(None)
            ).order_by(ReviewRubric.id.desc()).limit(1)
        ).scalars().first()
    if rubric is None:
        rubric = db.execute(
            select(ReviewRubric).where(ReviewRubric.enabled == 1).order_by(ReviewRubric.id.desc()).limit(1)
        ).scalars().first()
    if rubric is None:
        return {"items": [], "note": "系统当前没有启用中的评分细则(review_rubric), 无法给出权重"}
    try:
        items = json.loads(rubric.weights_json or "[]")
    except (TypeError, ValueError):
        items = []
    return {
        "academic_year": rubric.academic_year,
        "stage": rubric.stage,
        "version": rubric.version,
        "pass_line": rubric.pass_line,
        "min_examiners": rubric.min_examiners,
        "items": items,
    }


def _get_my_tasks(db: Session, ctx: AgentContext) -> dict:
    """读取本人当前学年的阶段任务、截止时间及服务端提交/逾期状态."""
    from datetime import datetime

    from app.shared.task_policy import tasks_for_student
    from app.shared.workflow import GraduationWorkflowService

    year, rows = tasks_for_student(db, ctx.student_id)
    snap = GraduationWorkflowService.get_stage_snapshot(db, ctx.student_id)
    stage_key = {"SELECTION": "selection", "OPENING": "opening", "MIDTERM": "midterm",
                 "FINAL": "final", "MATERIAL": "material"}
    now_dt = datetime.now()
    items = []
    for t in rows[:12]:
        mat = snap.get(stage_key.get(t.stage, ""))
        st = mat.status if mat is not None else "NOT_SUBMITTED"
        overdue = bool(t.due_at and now_dt > t.due_at and st not in ("APPROVED", "SUBMITTED", "PENDING"))
        items.append({
            "title": t.title,
            "stage": t.stage,
            "status": st,
            "due_at": t.due_at.isoformat(timespec="minutes") if t.due_at else None,
            "late_policy": t.late_policy,
            "overdue": overdue,
        })
    return {"academic_year": year, "total": len(rows), "tasks": items}


def _get_my_defense(db: Session, ctx: AgentContext) -> dict:
    """读取本人正式答辩场次安排、席位状态与已发布正式结论(不含未发布草稿)."""
    from app.models.defense import DefenseAssignment, DefenseResult, DefenseSession
    from app.shared.cycle import formal_defense_snapshot, get_active_cycle, latest_final_result

    cycle = get_active_cycle(db, ctx.student_id)
    if cycle is None:
        return {"sessions": [], "note": "尚未建立当前学年毕设流程, 暂无正式答辩排期"}
    rows = db.execute(
        select(DefenseAssignment, DefenseSession)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .where(DefenseAssignment.cycle_id == cycle.id,
               DefenseSession.status.in_(("PUBLISHED", "IN_PROGRESS", "FINISHED")))
        .order_by(DefenseSession.starts_at.desc(), DefenseAssignment.id.desc())
        .limit(5)
    ).all()
    final = latest_final_result(db, cycle.id)
    if final is not None and formal_defense_snapshot(db, ctx.student_id)["status"] != "PUBLISHED":
        final = None
    # 场次只绑定自己的公开结论。补答辩或撤回后，旧席位不再展示正式分数。
    other = {row.assignment_id: row for row in db.scalars(
        select(DefenseResult).where(DefenseResult.cycle_id == cycle.id, DefenseResult.stage != "FINAL",
                                    DefenseResult.status == "PUBLISHED",
                                    DefenseResult.assignment_id.in_([a.id for a, _ in rows]))
    )}
    out = []
    for assign, sess in rows:
        res = final if sess.stage == "FINAL" else other.get(assign.id)
        if res and (res.status != "PUBLISHED" or res.assignment_id != assign.id or res.stage != sess.stage):
            res = None
        out.append({
            "session_title": sess.title,
            "stage": sess.stage,
            "session_status": sess.status,
            "starts_at": sess.starts_at.isoformat(timespec="minutes") if sess.starts_at else None,
            "ends_at": sess.ends_at.isoformat(timespec="minutes") if sess.ends_at else None,
            "location": sess.location,
            "seat_status": assign.seat_status,
            "acknowledged": bool(assign.acknowledged_at),
            "published_result": (
                {"score": float(res.score) if res.score is not None else None,
                 "decision": res.decision}
                if res is not None else None
            ),
        })
    return {"academic_year": cycle.academic_year, "sessions": out}


def _get_my_archive(db: Session, ctx: AgentContext) -> dict:
    """读取本人毕业成果归档包状态与归档前置条件(答辩通过 + 毕业材料通过)."""
    from app.models.business import GraduationMaterial
    from app.models.defense import ArchivePackage
    from app.shared.cycle import get_active_cycle, latest_final_result

    cycle = get_active_cycle(db, ctx.student_id)
    if cycle is None:
        return {"eligible": False, "packages": [], "note": "尚未建立毕设流程"}
    mat = db.execute(
        select(GraduationMaterial).where(GraduationMaterial.cycle_id == cycle.id)
    ).scalar_one_or_none()
    res = latest_final_result(db, cycle.id)
    passed = bool(res and res.status == "PUBLISHED" and res.decision == "PASS")
    pkgs = db.execute(
        select(ArchivePackage).where(ArchivePackage.cycle_id == cycle.id)
        .order_by(ArchivePackage.id.desc()).limit(5)
    ).scalars().all()
    return {
        "academic_year": cycle.academic_year,
        "material_approved": bool(mat and mat.status == "APPROVED"),
        "defense_passed": passed,
        "eligible": bool(mat and mat.status == "APPROVED" and passed),
        "packages": [
            {"id": p.id, "status": p.status,
             "archived_at": p.archived_at.isoformat(timespec="minutes") if p.archived_at else None}
            for p in pkgs
        ],
    }


def _get_my_practice_summary(db: Session, ctx: AgentContext) -> dict:
    """读取本人近期 AI 模拟答辩练习记录与弱项建议(仅供备考, 非正式成绩)."""
    from app.models.ai import AIDefenseSession

    sessions = db.execute(
        select(AIDefenseSession).where(AIDefenseSession.student_id == ctx.student_id)
        .order_by(AIDefenseSession.id.desc()).limit(5)
    ).scalars().all()
    if not sessions:
        return {"total_recent": 0, "sessions": [], "note": "尚未进行过 AI 模拟答辩练习"}
    items = []
    for s in sessions:
        report = None
        if s.summary:
            try:
                raw = json.loads(s.summary)
                if isinstance(raw, dict) and raw.get("score_source") == "practice_turns":
                    report = {
                        "overall_score": s.overall_score,
                        "weaknesses": (raw.get("weaknesses") or [])[:3],
                        "suggestions": (raw.get("suggestions") or [])[:3],
                    }
            except (TypeError, ValueError):
                report = None
        items.append({
            "session_id": s.id,
            "status": s.status,
            "question_count": s.question_count,
            "answered_count": s.answered_count,
            "overall_score": float(s.overall_score) if s.overall_score is not None else None,
            "report": report,
        })
    return {"total_recent": len(items), "sessions": items}


def _get_guidance_records(db: Session, ctx: AgentContext, keyword: str | None = None, limit: int = 8) -> dict:
    """按当前身份读取过程指导记录 / 周报打卡情况(严格隔离角色边界)."""
    from sqlalchemy import func

    from app.models.business import GraduationCycle, GuidanceRecord
    from app.models.user import StudentProfile, SysUser
    from app.shared import sysconfig
    from app.shared.cycle import get_active_cycle

    cap = _clean_top_k(limit, default=8)
    min_required = sysconfig.get_int(db, "min_guidance_records", 0)
    role = str(ctx.role or "STUDENT").upper()

    if role == "STUDENT":
        cycle = get_active_cycle(db, ctx.student_id)
        if cycle is None:
            return {"confirmed_count": 0, "pending_count": 0, "min_required": min_required, "records": [], "note": "尚未建立毕设流程"}
        rows = db.execute(
            select(GuidanceRecord)
            .where(GuidanceRecord.cycle_id == cycle.id)
            .order_by(GuidanceRecord.guidance_date.desc(), GuidanceRecord.id.desc())
            .limit(cap)
        ).scalars().all()
        confirmed = db.scalar(
            select(func.count(GuidanceRecord.id)).where(GuidanceRecord.cycle_id == cycle.id, GuidanceRecord.status == "CONFIRMED")
        ) or 0
        pending = db.scalar(
            select(func.count(GuidanceRecord.id)).where(GuidanceRecord.cycle_id == cycle.id, GuidanceRecord.status == "PENDING_FEEDBACK")
        ) or 0
        return {
            "confirmed_count": confirmed,
            "pending_count": pending,
            "min_required": min_required,
            "records": [
                {
                    "week_no": r.week_no,
                    "guidance_date": r.guidance_date.isoformat() if r.guidance_date else None,
                    "mode": r.mode,
                    "status": r.status,
                    "student_summary": (r.student_summary or "")[:200],
                    "teacher_feedback": (r.teacher_feedback or "")[:200],
                }
                for r in rows
            ],
        }

    if role == "TEACHER":
        stmt = (
            select(GuidanceRecord, StudentProfile, SysUser)
            .join(StudentProfile, StudentProfile.id == GuidanceRecord.student_id)
            .join(SysUser, SysUser.id == StudentProfile.user_id)
            .where(GuidanceRecord.teacher_id == ctx.teacher_id)
            .order_by(GuidanceRecord.status.desc(), GuidanceRecord.guidance_date.desc(), GuidanceRecord.id.desc())
        )
        kw = str(keyword or "").strip()
        if kw:
            stmt = stmt.where((SysUser.real_name.icontains(kw)) | (StudentProfile.student_no.icontains(kw)))
        rows = db.execute(stmt.limit(cap)).all()
        pending_total = db.scalar(
            select(func.count(GuidanceRecord.id)).where(
                GuidanceRecord.teacher_id == ctx.teacher_id, GuidanceRecord.status == "PENDING_FEEDBACK"
            )
        ) or 0
        return {
            "pending_feedback_total": pending_total,
            "min_required": min_required,
            "records": [
                {
                    "student_name": u.real_name,
                    "student_no": sp.student_no,
                    "week_no": r.week_no,
                    "guidance_date": r.guidance_date.isoformat() if r.guidance_date else None,
                    "mode": r.mode,
                    "status": r.status,
                    "student_summary": (r.student_summary or "")[:180],
                    "teacher_feedback": (r.teacher_feedback or "")[:180],
                }
                for r, sp, u in rows
            ],
        }

    total_confirmed = db.scalar(select(func.count(GuidanceRecord.id)).where(GuidanceRecord.status == "CONFIRMED")) or 0
    total_pending = db.scalar(select(func.count(GuidanceRecord.id)).where(GuidanceRecord.status == "PENDING_FEEDBACK")) or 0
    active_cycles = db.execute(
        select(GraduationCycle, StudentProfile, SysUser)
        .join(StudentProfile, StudentProfile.id == GraduationCycle.student_id)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(GraduationCycle.topic_id.is_not(None), GraduationCycle.status == "ACTIVE")
        .limit(cap)
    ).all()
    summary = []
    for c, sp, u in active_cycles:
        cnt = db.scalar(
            select(func.count(GuidanceRecord.id)).where(GuidanceRecord.cycle_id == c.id, GuidanceRecord.status == "CONFIRMED")
        ) or 0
        summary.append({"student_name": u.real_name, "student_no": sp.student_no, "confirmed_count": cnt})
    return {
        "total_confirmed": total_confirmed,
        "total_pending": total_pending,
        "min_required": min_required,
        "sample_students": summary,
    }


def _get_announcements(db: Session, ctx: AgentContext) -> list[dict]:
    """读取最新已发布且未过期的全校系统公告(最多 5 条)."""
    from app.shared.announcements import visible_announcements

    rows = db.scalars(visible_announcements().limit(5)).all()
    return [
        {
            "title": a.title,
            "priority": a.priority,
            "publish_time": a.publish_time.isoformat(timespec="minutes") if a.publish_time else None,
            "summary": (a.content or "")[:240],
        }
        for a in rows
    ]


# ---------- 教师专属只读工具(严格限定本人指导学生与评委场次) ----------

def _get_guided_students_overview(db: Session, ctx: AgentContext) -> dict:
    """读取本教师名下已通过选题学生的阶段与风险分布."""
    from app.models.business import GraduationProcess, TopicSelection
    from app.models.user import StudentProfile, SysUser

    sids = list(db.execute(
        select(TopicSelection.student_id).where(
            TopicSelection.teacher_id == ctx.teacher_id,
            TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1,
        )
    ).scalars().all())
    if not sids:
        return {"student_count": 0, "stage_counts": {}, "risk_counts": {}, "at_risk": []}
    procs = db.execute(
        select(GraduationProcess).where(GraduationProcess.student_id.in_(sids))
    ).scalars().all()
    stage_counts: dict[str, int] = {}
    risk_counts: dict[str, int] = {"NORMAL": 0, "WARNING": 0, "HIGH": 0}
    risk_rows = []
    for p in procs:
        stage_counts[p.current_stage] = stage_counts.get(p.current_stage, 0) + 1
        risk_counts[p.risk_level] = risk_counts.get(p.risk_level, 0) + 1
        if p.risk_level in ("HIGH", "WARNING"):
            risk_rows.append(p)
    risk_rows.sort(key=lambda x: (0 if x.risk_level == "HIGH" else 1, x.progress_percent or 0))
    top_ids = [p.student_id for p in risk_rows[:8]]
    names = dict(db.execute(
        select(StudentProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(StudentProfile.id.in_(top_ids))
    ).all()) if top_ids else {}
    return {
        "student_count": len(sids),
        "stage_counts": stage_counts,
        "risk_counts": risk_counts,
        "at_risk": [
            {"student_name": names.get(p.student_id, f"学生#{p.student_id}"),
             "stage": p.current_stage, "progress_percent": p.progress_percent,
             "risk_level": p.risk_level, "risk_reason": p.risk_reason}
            for p in risk_rows[:8]
        ],
    }


def _get_teacher_pending_reviews(db: Session, ctx: AgentContext) -> dict:
    """读取本教师待审核的选题/开题/中期/终期/毕业材料及待提交答辩评分数量."""
    from sqlalchemy import func

    from app.models.business import (
        FinalDefense,
        GraduationMaterial,
        MidtermReport,
        OpeningReport,
        TopicSelection,
    )
    from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseSession, ExaminerScore

    tid = ctx.teacher_id
    pending_sel = db.execute(select(func.count(TopicSelection.id)).where(
        TopicSelection.teacher_id == tid, TopicSelection.status == "PENDING", TopicSelection.active_flag == 1
    )).scalar() or 0
    pending_opening = db.execute(select(func.count(OpeningReport.id)).where(
        OpeningReport.teacher_id == tid, OpeningReport.status == "SUBMITTED"
    )).scalar() or 0
    pending_midterm = db.execute(select(func.count(MidtermReport.id)).where(
        MidtermReport.teacher_id == tid, MidtermReport.status == "SUBMITTED"
    )).scalar() or 0
    pending_final = db.execute(select(func.count(FinalDefense.id)).where(
        FinalDefense.teacher_id == tid, FinalDefense.status == "SUBMITTED"
    )).scalar() or 0
    pending_material = db.execute(select(func.count(GraduationMaterial.id)).where(
        GraduationMaterial.teacher_id == tid, GraduationMaterial.status == "SUBMITTED"
    )).scalar() or 0

    scored_sub = select(ExaminerScore.id).where(
        ExaminerScore.assignment_id == DefenseAssignment.id,
        ExaminerScore.examiner_id == tid,
        ExaminerScore.status == "SUBMITTED",
    ).exists()
    pending_scores = db.execute(
        select(func.count(DefenseAssignment.id))
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .join(DefenseExaminer, DefenseExaminer.session_id == DefenseSession.id)
        .where(
            DefenseExaminer.teacher_id == tid,
            DefenseSession.status.in_(("PUBLISHED", "IN_PROGRESS")),
            ~scored_sub,
        )
    ).scalar() or 0
    return {
        "pending_selections": pending_sel,
        "pending_opening": pending_opening,
        "pending_midterm": pending_midterm,
        "pending_final": pending_final,
        "pending_materials": pending_material,
        "pending_defense_scores": pending_scores,
        "total_pending": pending_sel + pending_opening + pending_midterm + pending_final + pending_material + pending_scores,
    }


def _get_student_brief(db: Session, ctx: AgentContext, keyword: Any = None) -> dict:
    """按姓名或学号查询本教师名下某位指导学生的进度与风险详情(严格校验归属)."""
    from sqlalchemy import or_

    from app.models.business import GraduationProcess, GraduationTopic, TopicSelection
    from app.models.user import StudentProfile, SysUser

    kw = str(keyword or "").strip()[:64]
    if not kw:
        raise AgentToolError("get_student_brief 缺少参数 keyword(学生姓名或学号)")
    own_sids = select(TopicSelection.student_id).where(
        TopicSelection.teacher_id == ctx.teacher_id,
        TopicSelection.status == "APPROVED",
        TopicSelection.active_flag == 1,
    )
    rows = db.execute(
        select(StudentProfile, SysUser)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(
            StudentProfile.id.in_(own_sids),
            or_(SysUser.real_name.icontains(kw), StudentProfile.student_no.icontains(kw)),
        ).limit(5)
    ).all()
    if not rows:
        return {"matches": [], "note": f"在您指导的学生中未找到匹配「{kw}」的记录"}
    out = []
    for sp, u in rows:
        proc = db.execute(
            select(GraduationProcess).where(GraduationProcess.student_id == sp.id)
            .order_by(GraduationProcess.id.desc()).limit(1)
        ).scalars().first()
        topic = db.get(GraduationTopic, proc.topic_id) if (proc and proc.topic_id) else None
        out.append({
            "student_name": u.real_name,
            "student_no": sp.student_no,
            "topic_title": topic.title if topic else None,
            "stage": proc.current_stage if proc else "SELECTION",
            "progress_percent": proc.progress_percent if proc else 0,
            "risk_level": proc.risk_level if proc else "NORMAL",
            "risk_reason": proc.risk_reason if proc else None,
        })
    return {"matches": out}


def _get_teacher_defense_sessions(db: Session, ctx: AgentContext) -> dict:
    """读取本教师作为评委参与的正式答辩场次."""
    from sqlalchemy import func

    from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseSession

    rows = db.execute(
        select(DefenseSession, DefenseExaminer.examiner_role)
        .join(DefenseExaminer, DefenseExaminer.session_id == DefenseSession.id)
        .where(DefenseExaminer.teacher_id == ctx.teacher_id)
        .order_by(DefenseSession.starts_at.desc())
        .limit(8)
    ).all()
    out = []
    for s, erole in rows:
        seat_cnt = db.execute(
            select(func.count(DefenseAssignment.id)).where(DefenseAssignment.session_id == s.id)
        ).scalar() or 0
        out.append({
            "title": s.title,
            "stage": s.stage,
            "status": s.status,
            "my_role": erole,
            "starts_at": s.starts_at.isoformat(timespec="minutes") if s.starts_at else None,
            "location": s.location,
            "student_count": seat_cnt,
        })
    return {"sessions": out}


# ---------- 管理员专属只读工具(全校治理 + RediSearch 诊断) ----------

def _get_cohort_overview(db: Session, ctx: AgentContext) -> dict:
    """读取当前学年全校毕设人数、选题率、各阶段分布与风险统计."""
    from sqlalchemy import func

    from app.models.business import GraduationCycle, GraduationProcess, TopicSelection
    from app.models.user import StudentProfile, SysUser
    from app.shared.cycle import academic_year_for

    year = academic_year_for(db)
    total_students = db.execute(
        select(func.count(StudentProfile.id))
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(SysUser.deleted_at.is_(None), StudentProfile.deleted_at.is_(None))
    ).scalar() or 0
    year_cycles = select(GraduationCycle.id).where(GraduationCycle.academic_year == year)
    selected = db.execute(
        select(func.count(func.distinct(TopicSelection.student_id)))
        .where(TopicSelection.cycle_id.in_(year_cycles), TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1)
    ).scalar() or 0
    stage_rows = db.execute(
        select(GraduationProcess.current_stage, func.count(GraduationProcess.id))
        .where(GraduationProcess.cycle_id.in_(year_cycles))
        .group_by(GraduationProcess.current_stage)
    ).all()
    risk_rows = db.execute(
        select(GraduationProcess.risk_level, func.count(GraduationProcess.id))
        .where(GraduationProcess.cycle_id.in_(year_cycles), GraduationProcess.completed_at.is_(None))
        .group_by(GraduationProcess.risk_level)
    ).all()
    completed = db.execute(
        select(func.count(GraduationProcess.id))
        .where(GraduationProcess.cycle_id.in_(year_cycles), GraduationProcess.completed_at.is_not(None))
    ).scalar() or 0
    return {
        "academic_year": year,
        "total_students": total_students,
        "selected_students": selected,
        "selection_rate_pct": round(selected / total_students * 100, 1) if total_students else 0.0,
        "completed_students": completed,
        "stage_counts": dict(stage_rows),
        "active_risk_counts": dict(risk_rows),
    }


def _get_overdue_risk_students(db: Session, ctx: AgentContext, limit: Any = None) -> dict:
    """读取当前学年严重滞后(HIGH)与进度滞后(WARNING)学生前 N 名."""
    from sqlalchemy import case

    from app.models.business import GraduationCycle, GraduationProcess
    from app.models.user import StudentProfile, SysUser, TeacherProfile
    from app.shared.cycle import academic_year_for

    top_n = _clean_top_k(limit, default=10)
    year = academic_year_for(db)
    year_cycles = select(GraduationCycle.id).where(GraduationCycle.academic_year == year)
    risk_order = case((GraduationProcess.risk_level == "HIGH", 0), else_=1)
    procs = db.execute(
        select(GraduationProcess)
        .where(
            GraduationProcess.cycle_id.in_(year_cycles),
            GraduationProcess.completed_at.is_(None),
            GraduationProcess.risk_level.in_(("HIGH", "WARNING")),
        )
        .order_by(risk_order, GraduationProcess.progress_percent, GraduationProcess.id)
        .limit(top_n)
    ).scalars().all()
    sids = [p.student_id for p in procs]
    tids = [p.teacher_id for p in procs if p.teacher_id]
    stu_map = {
        sp_id: (name, sno)
        for sp_id, name, sno in db.execute(
            select(StudentProfile.id, SysUser.real_name, StudentProfile.student_no)
            .join(SysUser, SysUser.id == StudentProfile.user_id)
            .where(StudentProfile.id.in_(sids))
        ).all()
    } if sids else {}
    tea_map = dict(db.execute(
        select(TeacherProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(TeacherProfile.id.in_(tids))
    ).all()) if tids else {}
    return {
        "academic_year": year,
        "items": [
            {
                "student_name": stu_map.get(p.student_id, ("学生", ""))[0],
                "student_no": stu_map.get(p.student_id, ("", ""))[1],
                "teacher_name": tea_map.get(p.teacher_id) if p.teacher_id else None,
                "stage": p.current_stage,
                "progress_percent": p.progress_percent,
                "risk_level": p.risk_level,
                "risk_reason": p.risk_reason,
            }
            for p in procs
        ],
    }


def _get_defense_archive_overview(db: Session, ctx: AgentContext) -> dict:
    """读取正式答辩排期、评委缺口、待评阅席位与归档完成情况."""
    from sqlalchemy import func

    from app.models.defense import (
        ArchivePackage,
        DefenseAssignment,
        DefenseExaminer,
        DefenseResult,
        DefenseSession,
        ExaminerScore,
    )
    from app.shared.cycle import latest_final_result_ids

    active_sessions = db.execute(
        select(func.count(DefenseSession.id)).where(
            DefenseSession.status.in_(("DRAFT", "READY", "PUBLISHED", "IN_PROGRESS"))
        )
    ).scalar() or 0
    no_examiner = db.execute(
        select(func.count(DefenseSession.id)).where(
            DefenseSession.status.in_(("DRAFT", "READY", "PUBLISHED", "IN_PROGRESS")),
            ~DefenseSession.id.in_(select(DefenseExaminer.session_id)),
        )
    ).scalar() or 0
    scored_exists = select(ExaminerScore.id).where(
        ExaminerScore.assignment_id == DefenseAssignment.id,
        ExaminerScore.status == "SUBMITTED",
    ).exists()
    pending_review = db.execute(
        select(func.count(DefenseAssignment.id))
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .where(DefenseSession.status.in_(("PUBLISHED", "IN_PROGRESS")), ~scored_exists)
    ).scalar() or 0
    published_pass = db.execute(
        select(func.count(DefenseResult.id)).where(
            DefenseResult.id.in_(latest_final_result_ids()), DefenseResult.status == "PUBLISHED",
            DefenseResult.decision == "PASS"
        )
    ).scalar() or 0
    archive_counts = dict(db.execute(
        select(ArchivePackage.status, func.count(ArchivePackage.id)).group_by(ArchivePackage.status)
    ).all())
    return {
        "active_sessions": active_sessions,
        "sessions_without_examiner": no_examiner,
        "pending_review_seats": pending_review,
        "published_final_pass": published_pass,
        "archive_counts": archive_counts,
    }


def _get_vector_index_health(db: Session, ctx: AgentContext) -> dict:
    """读取 PostgreSQL 文档索引状态、待补建向量作业与 RediSearch 索引实时指标."""
    from sqlalchemy import func

    from app.ai.vector.store import vector_store
    from app.models.ai import AIDocument, AIDocumentChunk, VectorProjectionJob

    doc_status = dict(db.execute(
        select(AIDocument.index_status, func.count(AIDocument.id)).group_by(AIDocument.index_status)
    ).all())
    chunk_total = db.execute(select(func.count(AIDocumentChunk.id))).scalar() or 0
    pending_jobs = db.execute(select(func.count(VectorProjectionJob.id))).scalar() or 0
    return {
        "database": "PostgreSQL",
        "vector_search": vector_store.index_stats(),
        "document_status_counts": doc_status,
        "sql_chunk_total": chunk_total,
        "pending_projection_jobs": pending_jobs,
    }


def _get_task_book_status(db: Session, ctx: AgentContext, limit: Any = None) -> dict:
    """读取任务书下发与签收状态(严格按角色隔离)."""
    from app.models.business import GraduationCycle, TaskBook, TopicSelection
    from app.models.user import StudentProfile, SysUser
    from app.shared import sysconfig
    from app.shared.cycle import academic_year_for, get_active_cycle

    cfg = sysconfig.get_all(db)
    require_ack = cfg.get("require_task_book_ack") == "true"
    status_cn = {"NOT_CREATED": "待导师起草", "DRAFT": "草稿中", "ISSUED": "已下发待签收", "ACKNOWLEDGED": "学生已签收"}
    role = str(ctx.role or "STUDENT").upper()
    cap = _clean_top_k(limit, default=10)

    if role == "STUDENT":
        cycle = get_active_cycle(db, ctx.student_id)
        if cycle is None:
            return {"has_cycle": False, "status": "NOT_CREATED", "status_cn": "尚未确认选题", "require_task_book_ack": require_ack}
        tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id)).scalar_one_or_none()
        st = tb.status if tb else "NOT_CREATED"
        return {
            "has_cycle": True,
            "status": st,
            "status_cn": status_cn.get(st, st),
            "issued_at": tb.issued_at.isoformat()[:19].replace("T", " ") if tb and tb.issued_at else None,
            "acknowledged_at": tb.acknowledged_at.isoformat()[:19].replace("T", " ") if tb and tb.acknowledged_at else None,
            "require_task_book_ack": require_ack,
        }

    year = academic_year_for(db)
    sel_q = (
        select(TopicSelection.cycle_id, TopicSelection.student_id, StudentProfile.student_no, SysUser.real_name)
        .join(GraduationCycle, GraduationCycle.id == TopicSelection.cycle_id)
        .join(StudentProfile, StudentProfile.id == TopicSelection.student_id)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(
            GraduationCycle.academic_year == year,
            TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1,
        )
    )
    if role == "TEACHER":
        sel_q = sel_q.where(TopicSelection.teacher_id == ctx.teacher_id)
    rows = db.execute(sel_q).all()
    cycle_ids = [r[0] for r in rows]
    tb_map = {
        tb.cycle_id: tb
        for tb in (db.execute(select(TaskBook).where(TaskBook.cycle_id.in_(cycle_ids))).scalars().all() if cycle_ids else [])
    }
    counts = {"NOT_CREATED": 0, "DRAFT": 0, "ISSUED": 0, "ACKNOWLEDGED": 0}
    pending_list = []
    for cid, _sid, sno, sname in rows:
        tb = tb_map.get(cid)
        st = tb.status if tb else "NOT_CREATED"
        counts[st] = counts.get(st, 0) + 1
        if st != "ACKNOWLEDGED" and len(pending_list) < cap:
            pending_list.append({"student_name": sname, "student_no": sno, "status": st, "status_cn": status_cn.get(st, st)})
    total = len(rows)
    acked = counts["ACKNOWLEDGED"]
    return {
        "academic_year": year,
        "total_selected": total,
        "acknowledged_count": acked,
        "ack_rate_pct": round(acked / total * 100, 1) if total else 0.0,
        "status_counts": counts,
        "require_task_book_ack": require_ack,
        "pending_students": pending_list,
    }


def _get_plagiarism_overview(db: Session, ctx: AgentContext, limit: Any = None) -> dict:
    """读取查重率登记与达标情况(严格按角色隔离)."""
    from app.models.business import GraduationCycle, GraduationMaterial
    from app.models.user import StudentProfile, SysUser, TeacherProfile
    from app.shared import sysconfig
    from app.shared.cycle import academic_year_for, get_active_cycle

    cfg = sysconfig.get_all(db)
    max_rate = float(cfg.get("max_plagiarism_rate") or 30)
    enforce = cfg.get("enforce_plagiarism_gate") == "true"
    role = str(ctx.role or "STUDENT").upper()
    cap = _clean_top_k(limit, default=10)

    if role == "STUDENT":
        cycle = get_active_cycle(db, ctx.student_id)
        mat = db.execute(select(GraduationMaterial).where(
            GraduationMaterial.cycle_id == cycle.id
        )).scalar_one_or_none() if cycle else None
        rate = float(mat.plagiarism_rate) if (mat and mat.plagiarism_rate is not None) else None
        return {
            "registered": rate is not None,
            "plagiarism_rate": rate,
            "plagiarism_source": mat.plagiarism_source if mat else None,
            "passed": (rate <= max_rate) if rate is not None else None,
            "max_plagiarism_rate": max_rate,
            "enforce_plagiarism_gate": enforce,
        }

    year = academic_year_for(db)
    q = (
        select(GraduationMaterial, StudentProfile.student_no, SysUser.real_name)
        .join(GraduationCycle, GraduationCycle.id == GraduationMaterial.cycle_id)
        .join(StudentProfile, StudentProfile.id == GraduationMaterial.student_id)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(
            GraduationCycle.academic_year == year,
            GraduationMaterial.plagiarism_rate.is_not(None),
        )
    )
    if role == "TEACHER":
        q = q.where(GraduationMaterial.teacher_id == ctx.teacher_id)
    rows = db.execute(q.order_by(GraduationMaterial.plagiarism_rate.desc())).all()
    teacher_ids = {m.teacher_id for m, _, _ in rows if m.teacher_id}
    teacher_names = dict(db.execute(
        select(TeacherProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(TeacherProfile.id.in_(teacher_ids))
    ).all()) if teacher_ids else {}

    exceeded = []
    passed_count = 0
    for mat, sno, sname in rows:
        rate = float(mat.plagiarism_rate)
        if rate <= max_rate:
            passed_count += 1
        elif len(exceeded) < cap:
            exceeded.append({
                "student_name": sname,
                "student_no": sno,
                "teacher_name": teacher_names.get(mat.teacher_id) or "—",
                "plagiarism_rate": rate,
                "plagiarism_source": mat.plagiarism_source or "未填写",
            })
    return {
        "academic_year": year,
        "max_plagiarism_rate": max_rate,
        "enforce_plagiarism_gate": enforce,
        "registered_count": len(rows),
        "passed_count": passed_count,
        "exceeded_count": len(rows) - passed_count,
        "exceeded_students": exceeded,
    }


def _get_proposal_and_blind_overview(db: Session, ctx: AgentContext, limit: Any = None) -> dict:
    """读取自拟题目待审批、未选题待调剂与匿名盲审场次概况(仅教师/管理员)."""
    from sqlalchemy import func

    from app.models.business import GraduationCycle, GraduationTopic, TopicSelection
    from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseSession
    from app.models.user import StudentProfile, SysUser
    from app.shared.cycle import academic_year_for

    role = str(ctx.role or "STUDENT").upper()
    if role not in ("TEACHER", "ADMIN"):
        raise AgentToolError("仅指导教师或教务管理员可查询自拟题目与盲审概况")
    year = academic_year_for(db)
    cap = _clean_top_k(limit, default=10)

    prop_q = select(GraduationTopic).where(
        GraduationTopic.origin == "STUDENT",
        GraduationTopic.status == "PROPOSED",
        GraduationTopic.deleted_at.is_(None),
    )
    if role == "TEACHER":
        prop_q = prop_q.where(GraduationTopic.teacher_id == ctx.teacher_id)
    proposals = db.execute(prop_q.order_by(GraduationTopic.id.desc()).limit(cap)).scalars().all()
    proposer_ids = {p.proposer_student_id for p in proposals if p.proposer_student_id}
    proposer_names = dict(db.execute(
        select(StudentProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(StudentProfile.id.in_(proposer_ids))
    ).all()) if proposer_ids else {}

    blind_q = select(DefenseSession).where(
        DefenseSession.academic_year == year,
        DefenseSession.is_blind.is_(True),
        DefenseSession.status != "CANCELLED",
    )
    if role == "TEACHER":
        blind_q = blind_q.join(DefenseExaminer, DefenseExaminer.session_id == DefenseSession.id).where(
            DefenseExaminer.teacher_id == ctx.teacher_id
        )
    blind_sessions = db.execute(blind_q.order_by(DefenseSession.starts_at.desc()).limit(cap)).scalars().all()
    blind_items = []
    for s in blind_sessions:
        seat_cnt = db.execute(select(func.count(DefenseAssignment.id)).where(
            DefenseAssignment.session_id == s.id
        )).scalar() or 0
        blind_items.append({
            "session_title": s.title or f"{s.stage}盲审场次",
            "stage": s.stage,
            "status": s.status,
            "seat_count": seat_cnt,
            "starts_at": s.starts_at.isoformat()[:19].replace("T", " ") if s.starts_at else None,
        })

    result = {
        "academic_year": year,
        "pending_student_proposals": len(proposals),
        "proposal_items": [
            {
                "title": p.title,
                "student_name": proposer_names.get(p.proposer_student_id) or "学生",
                "created_at": p.created_at.isoformat()[:19].replace("T", " ") if p.created_at else None,
            }
            for p in proposals
        ],
        "blind_sessions_count": len(blind_items),
        "blind_sessions": blind_items,
    }
    if role == "ADMIN":
        selected_ids = select(TopicSelection.student_id).join(
            GraduationCycle, GraduationCycle.id == TopicSelection.cycle_id
        ).where(
            GraduationCycle.academic_year == year,
            TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1,
        )
        unassigned = db.execute(select(func.count(StudentProfile.id)).where(
            StudentProfile.deleted_at.is_(None),
            ~StudentProfile.id.in_(selected_ids),
        )).scalar() or 0
        result["unassigned_students_count"] = unassigned
    return result


def _get_excellence_and_changes_overview(db: Session, ctx: AgentContext, limit: int = 10) -> dict:
    """教务/教师查询当前学年换题申请、缓答辩申请与优秀毕业论文推优评选概况."""
    from sqlalchemy import func

    from app.models.business import GraduationCycle, TopicChangeRequest
    from app.models.defense import DefenseDeferralRequest, DefenseResult, ExcellenceNomination
    from app.models.enums import ResultStatus
    from app.shared.cycle import academic_year_for, latest_final_result_ids

    role = (ctx.role or "STUDENT").upper()
    if role not in ("ADMIN", "TEACHER"):
        raise AgentToolError("该工具仅面向教务管理员或指导教师")
    year = academic_year_for(db)
    cap = _clean_top_k(limit, default=10)

    # 仅按状态取聚合数，不把整届申请理由、附件和评语加载到助手进程。
    def counts(model):
        stmt = (
            select(model.status, func.count(model.id))
            .join(GraduationCycle, GraduationCycle.id == model.cycle_id)
            .where(GraduationCycle.academic_year == year)
            .group_by(model.status)
        )
        if role == "TEACHER":
            stmt = stmt.where(model.teacher_id == ctx.teacher_id)
        totals = dict(db.execute(stmt).all())
        return {
            "total": sum(totals.values()),
            "pending_teacher": totals.get("PENDING_TEACHER", 0),
            "pending_admin": totals.get("PENDING_ADMIN", 0),
            "approved": totals.get("APPROVED", 0),
        }

    nomination = ExcellenceNomination
    scope = [nomination.academic_year == year]
    if role == "TEACHER":
        scope.append(nomination.teacher_id == ctx.teacher_id)
    awards = db.execute(
        select(nomination.status, nomination.award_level, func.count(nomination.id))
        .where(*scope).group_by(nomination.status, nomination.award_level)
    ).all()

    # 最多返回十条，成绩跟随当前已发布的终期结论，不能沿用推优时的快照。
    top = db.execute(
        select(nomination.award_level, DefenseResult.score.label("final_score"), nomination.status)
        .join(DefenseResult, DefenseResult.cycle_id == nomination.cycle_id)
        .where(*scope, DefenseResult.id.in_(latest_final_result_ids()),
               DefenseResult.status == ResultStatus.PUBLISHED.value, DefenseResult.decision == "PASS",
               DefenseResult.score.is_not(None))
        .order_by(DefenseResult.score.desc(), nomination.id.desc()).limit(cap)
    ).mappings().all()
    return {
        "academic_year": year,
        "topic_changes": counts(TopicChangeRequest),
        "defense_deferrals": counts(DefenseDeferralRequest),
        "excellence_nominations": {
            "total": sum(n for _, _, n in awards),
            "nominated": sum(n for status, _, n in awards if status == "NOMINATED"),
            "approved_college": sum(n for status, level, n in awards if status == "APPROVED" and level == "COLLEGE"),
            "approved_university": sum(n for status, level, n in awards if status == "APPROVED" and level == "UNIVERSITY"),
            "top_items": [dict(row) for row in top],
        },
    }


# ---------- 注册表 ----------

@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., Any]

    def run(self, db: Session, ctx: AgentContext, **kwargs) -> Any:
        _reject_identity_args(kwargs)
        return self.func(db, ctx, **kwargs)

    def render(self) -> str:
        schema = json.dumps(self.parameters, ensure_ascii=False, separators=(",", ":"))
        return f"- {self.name}: {self.description}\n  parameters(JSON Schema): {schema}"


TOOL_REGISTRY: dict[str, AgentTool] = {}


def _register(tool: AgentTool) -> AgentTool:
    TOOL_REGISTRY[tool.name] = tool
    return tool


_register(AgentTool(
    name="search_knowledge",
    description="在本人私有知识库(论文/开题/中期/终期/题目)与全局知识库中混合检索(向量+关键词 RRF), 返回带编号的片段。",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "检索问题, 中文, 越具体越好"},
            "document_types": {"type": "array", "items": {"type": "string",
                                                          "enum": [t.value for t in AIDocumentType]},
                               "description": "可选, 限定文档类型"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K, "description": "返回条数, 默认 6"},
        },
        "required": ["query"],
    },
    func=_search_knowledge,
))

_register(AgentTool(
    name="search_regulations",
    description="只检索全局知识库(答辩规范 DEFENSE_RULE / 参考资料 REFERENCE), 用于回答流程与写作规范类问题。",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "检索问题, 例如 答辩迟到多久算缺席"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K, "description": "返回条数, 默认 5"},
        },
        "required": ["query"],
    },
    func=_search_regulations,
))

_register(AgentTool(
    name="get_my_progress",
    description="读取本人毕业设计进度快照(百分比/当前阶段/是否完成/未达成项), 数值由规则引擎计算, 不可推测。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_my_progress,
))

_register(AgentTool(
    name="get_my_topic",
    description="读取本人当前有效选题(题目名称/选题状态/来源/难度/选题理由)。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_my_topic,
))

_register(AgentTool(
    name="get_my_stage_status",
    description="读取本人四个阶段材料(选题/开题/中期/终期/毕业材料)的当前状态。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_my_stage_status,
))

_register(AgentTool(
    name="get_rubric",
    description="读取当前启用中的评分细则(评分维度与权重/通过线/最低评委数); 无配置时 items 为空。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_rubric,
))

_register(AgentTool(
    name="get_my_tasks",
    description="读取本人当前学年的阶段任务、截止时间及服务端提交/逾期状态。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_my_tasks,
))

_register(AgentTool(
    name="get_my_defense",
    description="读取本人正式答辩场次安排、时间地点、席位状态与已发布的正式答辩结论。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_my_defense,
))

_register(AgentTool(
    name="get_my_archive",
    description="读取本人毕业成果归档前置条件(答辩通过+材料通过)与归档包状态。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_my_archive,
))

_register(AgentTool(
    name="get_my_practice_summary",
    description="读取本人近期 AI 模拟答辩练习得分、薄弱项与改进建议(仅供备考, 不计入正式成绩)。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_my_practice_summary,
))

_register(AgentTool(
    name="get_guidance_records",
    description="读取本人的过程指导记录与周报打卡次数、导师批阅意见及最低指导次数要求。",
    parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
    func=_get_guidance_records,
))

_register(AgentTool(
    name="get_task_book_status",
    description="读取本人毕业设计任务书的下发、签收状态及学院是否要求强制签收。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_task_book_status,
))

_register(AgentTool(
    name="get_plagiarism_overview",
    description="读取本人毕业材料查重率登记值、检测来源、学院上限要求及是否达标。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_plagiarism_overview,
))

_register(AgentTool(
    name="get_announcements",
    description="读取全校最新有效公告(最多 5 条), 用于了解答辩时间通知与重要制度更新。",
    parameters={"type": "object", "properties": {}, "required": []},
    func=_get_announcements,
))

TEACHER_TOOL_REGISTRY: dict[str, AgentTool] = {
    tool.name: tool
    for tool in (
        TOOL_REGISTRY["search_regulations"],
        AgentTool(
            name="get_guided_students_overview",
            description="读取本教师名下全部指导学生的阶段分布、风险人数及高风险名单。",
            parameters={"type": "object", "properties": {}, "required": []},
            func=_get_guided_students_overview,
        ),
        AgentTool(
            name="get_teacher_pending_reviews",
            description="读取本教师当前待审核的选题/开题/中期/终期/毕业材料及待提交正式答辩评分数。",
            parameters={"type": "object", "properties": {}, "required": []},
            func=_get_teacher_pending_reviews,
        ),
        AgentTool(
            name="get_student_brief",
            description="按姓名或学号查询本教师名下指定指导学生的题目、阶段与风险详情。",
            parameters={
                "type": "object",
                "properties": {"keyword": {"type": "string", "description": "学生姓名或学号关键词"}},
                "required": ["keyword"],
            },
            func=_get_student_brief,
        ),
        AgentTool(
            name="get_teacher_defense_sessions",
            description="读取本教师被指派为评委的正式答辩场次、时间地点与席位数。",
            parameters={"type": "object", "properties": {}, "required": []},
            func=_get_teacher_defense_sessions,
        ),
        AgentTool(
            name="get_guidance_records",
            description="读取本教师名下学生的过程指导周报、待批阅条数及历史指导意见(可按学生姓名或学号筛选)。",
            parameters={
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "学生姓名或学号(选填)"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K},
                },
                "required": [],
            },
            func=_get_guidance_records,
        ),
        AgentTool(
            name="get_task_book_status",
            description="读取本教师名下学生任务书下发与签收统计及待签收名单。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_task_book_status,
        ),
        AgentTool(
            name="get_plagiarism_overview",
            description="读取本教师名下学生毕业材料查重率达标统计与超标学生名单。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_plagiarism_overview,
        ),
        AgentTool(
            name="get_proposal_and_blind_overview",
            description="读取待本教师审批的学生自拟题目以及本教师参与的匿名盲审答辩场次概况。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_proposal_and_blind_overview,
        ),
        AgentTool(
            name="get_excellence_and_changes_overview",
            description="读取本教师名下学生的中途换题/改题申请、缓答辩申请及优秀毕业论文推优评选统计。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_excellence_and_changes_overview,
        ),
        TOOL_REGISTRY["get_announcements"],
    )
}

ADMIN_TOOL_REGISTRY: dict[str, AgentTool] = {
    tool.name: tool
    for tool in (
        TOOL_REGISTRY["search_regulations"],
        AgentTool(
            name="get_cohort_overview",
            description="读取当前学年全校毕设人数、选题率、完成人数及各阶段/风险统计总览。",
            parameters={"type": "object", "properties": {}, "required": []},
            func=_get_cohort_overview,
        ),
        AgentTool(
            name="get_overdue_risk_students",
            description="读取当前学年严重滞后(HIGH)与进度滞后(WARNING)学生名单及指导教师。",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K, "description": "返回条数, 默认 10"}},
                "required": [],
            },
            func=_get_overdue_risk_students,
        ),
        AgentTool(
            name="get_defense_archive_overview",
            description="读取全校答辩场次、缺评委场次、待评阅席位、终期通过数与归档包统计。",
            parameters={"type": "object", "properties": {}, "required": []},
            func=_get_defense_archive_overview,
        ),
        AgentTool(
            name="get_vector_index_health",
            description="读取 PostgreSQL 文档索引状态、待补建向量队列与 RediSearch 索引实时指标。",
            parameters={"type": "object", "properties": {}, "required": []},
            func=_get_vector_index_health,
        ),
        AgentTool(
            name="get_guidance_records",
            description="读取全校已确认与待批阅过程指导记录总数、最低指导要求与学生指导次数抽样。",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}},
                "required": [],
            },
            func=_get_guidance_records,
        ),
        AgentTool(
            name="get_task_book_status",
            description="读取当前学年全校任务书下发率、学生签收率与未签收学生抽样名单。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_task_book_status,
        ),
        AgentTool(
            name="get_plagiarism_overview",
            description="读取当前学年全校毕业材料查重率登记情况、合格数及超标学生名单。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_plagiarism_overview,
        ),
        AgentTool(
            name="get_proposal_and_blind_overview",
            description="读取全校待审批自拟题目数、未选题待调剂人数以及开启匿名盲审的答辩场次统计。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_proposal_and_blind_overview,
        ),
        AgentTool(
            name="get_excellence_and_changes_overview",
            description="读取当前学年全校中途换题/改题申请、缓答辩申请及优秀毕业论文推优评选与获奖汇总。",
            parameters={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOP_K}}, "required": []},
            func=_get_excellence_and_changes_overview,
        ),
        TOOL_REGISTRY["get_announcements"],
    )
}


def toolbox_for_role(role: str) -> AgentToolbox:
    """按登录角色返回严格隔离的只读工具箱."""
    clean = str(role or "STUDENT").upper()
    if clean == "TEACHER":
        return AgentToolbox(TEACHER_TOOL_REGISTRY)
    if clean == "ADMIN":
        return AgentToolbox(ADMIN_TOOL_REGISTRY)
    return AgentToolbox(TOOL_REGISTRY)


class AgentToolbox:
    """工具集合: 白名单查询 + 异常归一 + prompt 渲染."""

    def __init__(self, tools: dict[str, AgentTool] | None = None):
        self._tools = dict(tools if tools is not None else TOOL_REGISTRY)

    def names(self) -> list[str]:
        return list(self._tools)

    def get(self, name: str) -> AgentTool:
        tool = self._tools.get(str(name or ""))
        if tool is None:
            raise AgentToolError(
                f"未注册的工具 {name!r}; 只能从以下工具中选择: {', '.join(self.names())}")
        return tool

    def describe(self) -> list[dict]:
        from app.ai.agent.localization import tool_label_cn

        return [
            {"name": t.name, "label": tool_label_cn(t.name), "description": t.description}
            for t in self._tools.values()
        ]

    def tools_prompt(self) -> str:
        return "\n".join(tool.render() for tool in self._tools.values())

    def execute(self, name: str, db: Session, ctx: AgentContext, args: dict | None = None) -> Any:
        """执行工具; 任何异常都变成 {"error": ...} 观察结果, 绝不抛给决策循环."""
        try:
            tool = self.get(name)
            payload = args
            if not isinstance(payload, dict):
                raise AgentToolError(f"工具 {name} 的 args 必须是 JSON 对象")
            return tool.run(db, ctx, **payload)
        except AgentToolError as exc:
            return {"error": str(exc)}
        except TypeError as exc:
            return {"error": f"工具 {name} 参数不匹配: {exc}"[:300]}
        except Exception as exc:  # noqa: BLE001 — 工具失败不得中断 agent 循环
            return {"error": f"工具 {name} 执行失败: {type(exc).__name__}: {exc}"[:300]}


def tools_prompt(toolbox: AgentToolbox | None = None) -> str:
    """渲染给 LLM 的工具清单(紧凑文本, 明确"只能从这些工具里选")."""
    box = toolbox or AgentToolbox()
    return (
        "可用工具清单(只能从下列工具中选择, 不得发明工具、不得调用未列出的名字):\n"
        f"{box.tools_prompt()}"
    )
