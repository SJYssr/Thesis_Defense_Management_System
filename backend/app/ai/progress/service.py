"""教师进度分析。读取流程事实，模型只补充材料依据和指导建议。"""
import logging
import re
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.inference import outside_reference
from app.ai.llm.factory import LLMFactory, extract_json
from app.ai.prompts import progress_analysis_prompt, resolve_system_prompt
from app.ai.review_evidence import check_action, related_to
from app.core.exceptions import BusinessException
from app.core.permissions import CurrentUser, PermissionService
from app.models.ai import AIUsageLog
from app.models.business import GraduationTopic, GuidanceRecord
from app.models.system import ReviewRecord
from app.shared.lifecycle import build_full_lifecycle
from app.shared.teacher_action import teacher_action
from app.shared.workflow import GraduationWorkflowService

logger = logging.getLogger(__name__)
_FALLBACK_NOTICE = {
    "FLOW_CHANGED": "进度已变化，已显示最新流程。",
    "MODEL_UNAVAILABLE": "模型暂未返回内容，已显示当前流程。",
    "INVALID_FORMAT": "模型返回的格式无法识别，已显示当前流程。",
    "INVALID_SUMMARY": "模型摘要未通过校验，已显示当前流程。",
    "NO_SUGGESTION": "本次分析没有可用的指导建议，已显示当前流程。",
    "NO_EVIDENCE": "没有找到与建议对应的材料原文，已显示当前流程。",
}
_REPORTS = (
    ("opening", "开题报告", "OPENING_REPORT", ("research_content", "research_method", "schedule_plan")),
    ("midterm", "中期检查", "MIDTERM_REPORT", ("completed_content", "existing_problems", "next_plan")),
    ("final", "终期材料", "FINAL_DEFENSE", ("summary", "technical_solution", "test_result")),
)
_UNSAFE = re.compile(r"[{}<>]|https?://|已批准|已毕业|正式成绩|审核通过|已发送|自动通过")
_URGE = re.compile(r"(?:请|需|建议|尽快|及时|督促|提醒|加快|催|要求|通知|应当|务必|抓紧).{0,24}"
                   r"(?:提[交报]|交稿|补交|申报|签收|上传|撤回|重交|递交|上交|补传)|催交|催办|未交|尚未提交")


@dataclass(frozen=True)
class _Context:
    facts: dict
    action: dict
    sources: dict[str, str]

    def result(self, raw: str = "", *, changed: bool = False) -> dict:
        """两种请求共用输出白名单。模型不能给出风险、链接、收件人和流程结论。"""
        try:
            data = extract_json(raw) if raw and not changed else {}
        except (ValueError, TypeError):
            data = {}
        if not isinstance(data, dict):
            data = {}

        def clean(text, limit: int) -> str:
            if not isinstance(text, str) or len(text) > limit or _UNSAFE.search(text) or not check_action(text):
                return ""
            if not self.facts["can_remind"] and _URGE.search("".join(text.split())):
                return ""
            return text.strip()

        def points(key: str) -> list[str]:
            items = data.get(key)
            if not isinstance(items, list):
                return []
            valid = [text for item in items if (text := clean(item, 180))]
            return list(dict.fromkeys(valid))[:4]

        evidence = []
        quotes = data.get("evidence")
        for item in quotes if isinstance(quotes, list) else ():
            if not isinstance(item, dict) or not isinstance(item.get("source"), str):
                continue
            source = item["source"]
            quote = item.get("quote")
            if (isinstance(quote, str) and 6 <= len(quote.strip()) <= 120
                    and not outside_reference(quote) and quote.strip() in self.sources.get(source, "")):
                proof = {"source": source, "quote": quote.strip()}
                if proof not in evidence:
                    evidence.append(proof)
            if len(evidence) == 2:
                break
        summary = clean(data.get("summary"), 300)
        suggestions = points("suggestions")
        reason = None
        if changed:
            reason = "FLOW_CHANGED"
        elif not raw.strip():
            reason = "MODEL_UNAVAILABLE"
        elif not data:
            reason = "INVALID_FORMAT"
        elif not summary:
            reason = "INVALID_SUMMARY"
        elif not suggestions:
            reason = "NO_SUGGESTION"
        quotes = [row["quote"] for row in evidence]
        suggestions = [s for s in suggestions if related_to(s, quotes)]
        if reason is None and (not related_to(summary, quotes) or not suggestions):
            reason = "NO_EVIDENCE"
        reliable = reason is None
        reminder = clean(data.get("recommended_reminder"), 300) if reliable and self.facts["can_remind"] else ""
        if reminder and not related_to(reminder, quotes):
            reminder = ""
        if reminder and (re.search(r"\d{1,4}\s*[年月日号周天点:]|[0-9０-９]+分|[0-9０-９]+%", reminder)
                         or self.action["business_type"] in ("TASK_BOOK", "GUIDANCE_RECORD", "ARCHIVE_PACKAGE")):
            # 签收、最少周报数、归档与硬期限需要直接使用业务口径。
            reminder = self.action["reminder"]
        notes = [
            {"label": "阶段与进度", "source": "当前毕设流程 · 阶段审核记录",
             "detail": f"{self.facts['current_stage_cn']} · {self.facts['status_cn']} · 进度 {self.facts['progress_percent']}%"},
            {"label": "风险与下一步", "source": "当前流程的审核记录、学校日程与风险规则",
             "detail": self.facts["rule_reason"] or self.action["title"]},
        ]
        return {
            "source_notes": notes,
            "rule_snapshot": self.facts, "risk_level": self.facts["rule_risk"], "teacher_action": self.action,
            "summary": summary if reliable else self.action["title"],
            "problems": [s for s in points("problems") if related_to(s, quotes)] if reliable else [],
            "suggestions": suggestions if reliable else [self.action["detail"]],
            "recommended_reminder": reminder, "evidence": evidence if reliable else [],
            "degraded": not reliable, "source": "model" if reliable else "rules",
            "fallback_reason": reason, "notice": _FALLBACK_NOTICE[reason] if reason else "",
        }


class ProgressAnalysisService:
    def __init__(self, db: Session, actor: CurrentUser | None = None):
        self.bind = db.get_bind()
        self.actor = actor

    def _context(self, student_id: int, user_id: int) -> _Context:
        # 网络往返前后分别读取，既能看到最新提交，也不持有业务会话的锁或未提交数据。
        with Session(self.bind) as db:
            return self._read_context(db, student_id, user_id)

    def _read_context(self, db: Session, student_id: int, user_id: int) -> _Context:
        if self.actor:
            PermissionService.ensure_teacher_can_access_student(db, self.actor, student_id)
        process = GraduationWorkflowService.get_process(db, student_id)
        if not process:
            raise BusinessException("该学生尚未开始毕业设计流程(未通过选题)")
        life = build_full_lifecycle(db, student_id)
        action = teacher_action(db, student_id, user_id, life)
        action.pop("last_reminder")
        current = next((s for s in life["steps"] if s["current"]), None)
        facts = {
            "student_id": student_id, "cycle_id": process.cycle_id,
            "updated_at": process.updated_at.isoformat(timespec="seconds") if process.updated_at else None,
            "current_stage": life["current_stage"], "current_stage_cn": life["current_stage_cn"],
            "status_cn": current["status_cn"] if current else "已完成",
            "progress_percent": life["progress_percent"], "rule_risk": life["risk_level"],
            "rule_reason": life["risk_reason"], "deadline_info": life["deadline_info"],
            "teacher_step": action["title"], "can_remind": action["can_remind"],
            "reminder_goal": action["reminder"], "completed": life["completed"],
        }
        sources = self._collect_materials(db, student_id, process.cycle_id, process.topic_id)
        return _Context(facts, action, sources)

    @staticmethod
    def _collect_materials(db: Session, student_id: int, cycle_id: int, topic_id: int | None) -> dict[str, str]:
        """只读本轮已公开给导师的材料。学生正在修改的草稿及其他学年的审核记录不发送。"""
        sources = {}
        topic = db.get(GraduationTopic, topic_id) if topic_id else None
        if topic:
            sources["课题要求"] = f"{topic.title}\n{(topic.requirements or '')[:300]}".strip()
        reports = GraduationWorkflowService.get_stage_snapshot(db, student_id)
        for key, label, kind, fields in _REPORTS:
            report = reports[key]
            if not report or report.cycle_id != cycle_id or report.student_id != student_id:
                continue
            if report.status in ("SUBMITTED", "APPROVED"):
                text = ((report.file_text or "")[:900] if report.file_id
                        else "\n".join((getattr(report, field) or "")[:300] for field in fields).strip())
                if text:
                    sources[f"{label}第{report.current_version}版"] = text
            review = db.scalar(select(ReviewRecord).where(
                ReviewRecord.student_id == student_id, ReviewRecord.business_id == report.id,
                ReviewRecord.business_type == kind, ReviewRecord.action.in_(("RETURN", "REJECT", "APPROVE")),
            ).order_by(ReviewRecord.id.desc()).limit(1))
            if review and review.comment:
                sources[f"{label}上次审核意见"] = review.comment[:250]
        records = db.scalars(select(GuidanceRecord).where(
            GuidanceRecord.student_id == student_id, GuidanceRecord.cycle_id == cycle_id,
            GuidanceRecord.status.in_(("CONFIRMED", "PENDING_FEEDBACK")),
        ).order_by(GuidanceRecord.guidance_date.desc(), GuidanceRecord.id.desc()).limit(2))
        for n, record in enumerate(records, start=1):
            label = f"近期指导{n}（第{record.week_no}周）"
            if record.student_summary:
                sources[label + "学生周报"] = record.student_summary[:360]
            if record.status == "CONFIRMED" and record.teacher_feedback:
                sources[label + "导师反馈"] = record.teacher_feedback[:240]
        return sources

    def analyse(self, student_id: int, user_id: int) -> dict:
        context = self._context(student_id, user_id)
        return next(self._generate(context, student_id, user_id, stream=False))["data"]

    def analyse_stream(self, student_id: int, user_id: int):
        yield {"event": "stage", "data": {"message": "正在核对阶段、审核状态与截止时间…"}}
        try:
            context = self._context(student_id, user_id)
            yield {"event": "snapshot", "data": context.facts}
            yield {"event": "stage", "data": {"message": "正在结合已交材料和近期指导记录整理建议…"}}
            yield from self._generate(context, student_id, user_id, stream=True)
            yield {"event": "done", "data": {"status": "SUCCESS"}}
        except Exception as exc:
            logger.warning("进度快照不可用 error=%s", type(exc).__name__)
            msg = exc.message if isinstance(exc, BusinessException) else "暂时无法核对进度，请稍后重试"
            yield {"event": "error", "data": {"message": msg}}
            yield {"event": "done", "data": {"status": "FAILED"}}

    def _generate(self, context: _Context, student_id: int, user_id: int, *, stream: bool):
        started = time.monotonic()
        prompt = progress_analysis_prompt(context.facts, context.sources)
        llm = None
        pieces = []
        try:
            with Session(self.bind) as db:
                llm = LLMFactory.get(db)
                system = resolve_system_prompt(db, "PROGRESS_ANALYSIS")
            if stream:
                for piece in llm.stream(system, prompt):
                    if piece:
                        pieces.append(piece)
                        # 二次校验权限与材料之前，仅允许展示生成进度。
                        yield {"event": "delta", "data": {"characters": len(piece)}}
            else:
                pieces.append(llm.complete(system, prompt))
            raw = "".join(pieces)
        except Exception as exc:
            logger.warning("进度分析已切回流程信息 error=%s", type(exc).__name__)
            raw = ""
        finally:
            if llm:
                try:
                    with Session(self.bind) as audit, audit.begin():
                        audit.add(AIUsageLog(
                            user_id=user_id, scene="PROGRESS_ANALYSIS", model=llm.name, input_tokens=len(prompt),
                            output_tokens=sum(len(p) for p in pieces if isinstance(p, str)),
                            latency_ms=int((time.monotonic() - started) * 1000),
                        ))
                except Exception as exc:
                    logger.warning("进度分析用量未写入 error=%s", type(exc).__name__)
        # 生成期间可能已经重交、换导师或进入下一阶段。再次核对权限和输入，仅保留当前建议。
        latest = self._context(student_id, user_id)
        yield {"event": "result", "data": latest.result(raw, changed=latest != context)}
