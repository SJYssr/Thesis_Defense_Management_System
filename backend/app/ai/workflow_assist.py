"""全流程嵌入式 AI 辅助引擎 + 三端首页「AI 今日行动简报」服务(A1).

核心纪律:
1. 全部模型调用统一走 LLMFactory.get() + AIUsageLog 审计, 不绕过总开关与限流;
2. 全部写作/预检/辅审提示词强制注入《毕业设计专业术语及英文大小写规范》(terminology_prompt_clause);
3. 严格执行角色权限、数据归属、匿名盲审脱敏(is_blind_viewer)与归档公开授权(ArchiveConsent);
4. AI_TEST_MODE=mock 下返回确定性结构化结果, 保证离线测试与演示 100% 稳定。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Generator
from datetime import datetime
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.llm.factory import LLMFactory
from app.ai.prompts import untrusted_note
from app.ai.review_evidence import REVIEW_CONTRACT, check_action
from app.ai.workflow_evidence import (
    SELECT_EXCERPTS,
    excerpts,
    internal,
    local_reviews,
    note,
    oral_questions,
    polish,
    reviewed,
    task_book,
)
from app.core.exceptions import (
    BusinessException,
    ConflictException,
    PermissionDeniedException,
    ResourceNotFoundException,
)
from app.core.permissions import CurrentUser
from app.db.redis import redis_client
from app.models.ai import AIUsageLog
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TaskBook,
)
from app.models.defense import (
    DefenseAssignment,
    DefenseExaminer,
    DefenseSession,
)
from app.models.enums import SessionStatus
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.defense.service import is_blind_viewer
from app.modules.excellence.review import blocker, record_for, thresholds, verify_version
from app.modules.excellence.showcase import AWARD_LEVEL_CN, showcase_rows
from app.modules.taskbook.version import task_book_version
from app.shared.cycle import get_active_cycle
from app.shared.terminology import (
    DEFAULT_TASK_BOOK_SCHEDULE_ITEMS,
    lint_terminology,
    terminology_prompt_clause,
)
from app.shared.topic_proposals import pending_proposals

logger = logging.getLogger("app.ai.workflow_assist")

BRIEF_CACHE_KEY = "cache:ai:dashboard_brief:v2:{role}:{user_id}:{digest}"
BRIEF_CACHE_TTL = 300

ALLOWED_SCENES = frozenset({
    "topic_audit",
    "task_book_draft",
    "opening_assist",
    "guidance_polish",
    "guidance_feedback",
    "stage_review_assist",
    "defense_questions",
    "defense_minutes_polish",
    "excellence_reason",
    "showcase_digest",
})


def _extract_json_block(text: str) -> dict | None:
    raw = (text or "").strip()
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw)
    candidate = fenced.group(1) if fenced else raw
    if not fenced:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start >= 0 and end > start:
            candidate = candidate[start : end + 1]
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, ValueError):
        return None


def _text(obj: dict, key: str) -> str:
    value = obj.get(key) if isinstance(obj, dict) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise ValueError("模型未返回有效建议")


def _comparison_note(meta: dict) -> dict:
    return note("题名相似度", "校内已发布题目 · 本地比对",
                f"从最近发布的题目中比对了 {meta['compared_count']} 项，按题名的字符顺序和相邻字对计算。"
                "只列出相似度达到 35% 的前三项，不代表抄袭或审核结论。")


def _record_usage(
    db: Session,
    *,
    user_id: int,
    scene: str,
    model: str,
    in_chars: int,
    out_chars: int,
    latency_ms: int,
    status: str,
) -> None:
    try:
        db.add(AIUsageLog(
            user_id=user_id,
            scene=scene[:64],
            model=(model or "unknown")[:64],
            input_tokens=in_chars,
            output_tokens=out_chars,
            latency_ms=latency_ms,
        ))
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("记录流程 AI 用量日志失败 scene=%s error=%s", scene, type(exc).__name__)
        db.rollback()


def _title_similarity(a: str, b: str) -> float:
    sa = re.sub(r"\s+", "", (a or "").lower())
    sb = re.sub(r"\s+", "", (b or "").lower())
    if not sa or not sb:
        return 0.0
    seq = SequenceMatcher(None, sa, sb).ratio()
    # 叠加 2-gram Jaccard 提升中文课题名匹配灵敏度
    ga = {sa[i : i + 2] for i in range(max(0, len(sa) - 1))}
    gb = {sb[i : i + 2] for i in range(max(0, len(sb) - 1))}
    jac = (len(ga & gb) / len(ga | gb)) if (ga and gb) else 0.0
    return round(max(seq, 0.55 * seq + 0.45 * jac) * 100, 1)


class WorkflowAssistService:
    """10 大毕业设计流程嵌入式流式 AI 助手."""

    def __init__(self, db: Session):
        self.db = db

    def preflight(self, *, scene: str, payload: dict, user: CurrentUser):
        """同步权限、参数与上下文校验(在进入 SSE 流之前触发标准 HTTP 400/403/404)."""
        if scene not in ALLOWED_SCENES:
            raise BusinessException(f"不支持的 AI 流程辅助场景: {scene}")
        return self._prepare_scene(scene, payload, user)

    def stream(
        self,
        *,
        scene: str,
        payload: dict,
        user: CurrentUser,
        prepared=None,
    ) -> Generator[dict, None, None]:
        if scene not in ALLOWED_SCENES:
            raise BusinessException(f"不支持的 AI 流程辅助场景: {scene}")

        started = datetime.now()
        model_name = "unavailable"

        yield {"event": "stage", "data": {"scene": scene, "message": "正在核对可用材料和业务记录…"}}

        system_prompt, user_prompt, meta, mock_result, parser = (
            prepared if prepared is not None else self._prepare_scene(scene, payload, user)
        )
        # 依赖业务记录的建议要在返回前重读授权、状态和输入。校验通过前仅传进度，
        # 避免另一窗口已通过审核、评委被移出或公开授权撤回后仍泄露旧内容。
        public_audit = scene == "topic_audit" and "proposal_id" not in payload
        if public_audit:
            yield {"event": "meta", "data": meta}
        yield {"event": "stage", "data": {"scene": scene, "message": "AI 正在生成结构化建议..."}}

        chunks: list[str] = []
        status = "SUCCESS"
        try:
            llm = LLMFactory.get()
            model_name = getattr(llm, "name", "unknown")
            if model_name == "mock":
                pieces = [json.dumps(mock_result, ensure_ascii=False)]
            else:
                pieces = llm.stream(system_prompt + "\n" + untrusted_note(), user_prompt, temperature=0.35)
            last_stage = datetime.now()
            for piece in pieces:
                chunks.append(piece)
                if (datetime.now() - last_stage).total_seconds() >= 4:
                    # 长生成也保留流的取消点，不向浏览器发送未经复核的正文。
                    last_stage = datetime.now()
                    yield {"event": "stage", "data": {"scene": scene, "message": "正在整理建议，可继续操作。"}}

            self.db.expire_all()
            try:
                account = self.db.get(SysUser, user.id)
                if not account or account.deleted_at or account.status != 1 or account.role != user.role:
                    raise PermissionDeniedException()
                latest = self._prepare_scene(scene, payload, user)
                current = latest[:3] == (system_prompt, user_prompt, meta)
            except BusinessException:
                current = False
            if not current:
                status = "STALE"
                yield {"event": "error", "data": {"code": "STALE_CONTEXT", "message": "记录已变化，请重新打开后核对。"}}
            else:
                parsed = parser("".join(chunks).strip(), mock_result)
                if scene == "task_book_draft":
                    parsed = task_book(parsed, json.loads(user_prompt))
                if model_name == "mock":
                    parsed["demo"] = True
                if meta and not public_audit:
                    yield {"event": "meta", "data": meta}
                yield {"event": "result", "data": parsed}
        except GeneratorExit:
            status = "CANCELLED"
            raise
        except Exception as exc:  # noqa: BLE001
            status = "FAILED"
            logger.warning("流程 AI 辅助失败 scene=%s error=%s", scene, type(exc).__name__)
            if public_audit:
                # 题名相似度由本地规则计算，模型故障时仍可显示真实检索结果。
                yield {"event": "result", "data": {
                    **meta, "degraded": True, "verdict": "AI 分析暂不可用，已比对最近发布的题目。",
                    "source_notes": [_comparison_note(meta)],
                }}
            else:
                yield {"event": "error", "data": {"message": "AI 暂未生成有效建议，请稍后重试。"}}
        finally:
            elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
            _record_usage(
                self.db,
                user_id=user.id,
                scene=f"WF_{scene.upper()}"[:32],
                model=model_name,
                in_chars=len(user_prompt),
                out_chars=sum(len(c) for c in chunks),
                latency_ms=elapsed_ms,
                status=status,
            )
        yield {"event": "done", "data": {"scene": scene, "model": model_name, "latency_ms": elapsed_ms, "status": status}}

    def _prepare_scene(self, scene: str, payload: dict, user: CurrentUser):
        term_clause = terminology_prompt_clause()

        if scene == "topic_audit":
            return self._prep_topic_audit(payload, user, term_clause)
        if scene == "task_book_draft":
            return self._prep_task_book_draft(payload, user, term_clause)
        if scene == "opening_assist":
            return self._prep_opening_assist(payload, user, term_clause)
        if scene == "guidance_polish":
            return self._prep_guidance_polish(payload, user, term_clause)
        if scene == "guidance_feedback":
            return self._prep_guidance_feedback(payload, user, term_clause)
        if scene == "stage_review_assist":
            return self._prep_stage_review_assist(payload, user, term_clause)
        if scene == "defense_questions":
            return self._prep_defense_questions(payload, user, term_clause)
        if scene == "defense_minutes_polish":
            return self._prep_defense_minutes_polish(payload, user, term_clause)
        if scene == "excellence_reason":
            return self._prep_excellence_reason(payload, user, term_clause)
        if scene == "showcase_digest":
            return self._prep_showcase_digest(payload, user, term_clause)
        raise BusinessException("未知场景")

    # ---------- 1. 题目质量体检与撞题预警 ----------
    def _prep_topic_audit(self, payload: dict, user: CurrentUser, term_clause: str):
        # 导师审核自拟选题时只接收记录编号，重新核实归属及待审状态，不相信旧窗口中的正文。
        if "proposal_id" in payload:
            proposal_id = payload["proposal_id"]
            if type(proposal_id) is not int or not 0 < proposal_id < 2**53:
                raise BusinessException("自拟题目编号无效")
            if user.role != "TEACHER":
                raise PermissionDeniedException("仅意向导师可使用自拟题目辅审")
            proposal = self.db.scalar(pending_proposals().where(
                GraduationTopic.id == proposal_id, GraduationTopic.teacher_id == user.profile_id))
            if proposal is None:
                raise ConflictException("申报已变化或不在本人待审范围")
            payload = {"topic_id": proposal.id, "title": proposal.title, "description": proposal.description,
                       "requirements": proposal.requirements}
        title = str(payload.get("title") or "").strip()
        if len(title) < 4:
            raise BusinessException("请先填写至少 4 个字的题目名称再进行 AI 选题体检")
        desc = str(payload.get("description") or "").strip()
        req = str(payload.get("requirements") or "").strip()
        if len(title) > 255 or max(len(desc), len(req)) > 2000:
            raise BusinessException("题名或研究内容超出长度限制")
        exclude_id = payload.get("topic_id")

        existing = self.db.execute(
            select(GraduationTopic.id, GraduationTopic.title, GraduationTopic.status)
            .where(GraduationTopic.deleted_at.is_(None), GraduationTopic.status == "PUBLISHED")
            .order_by(GraduationTopic.id.desc())
            .limit(300)
        ).all()
        sims = []
        compared = 0
        for tid, ttitle, tst in existing:
            if exclude_id and str(tid) == str(exclude_id):
                continue
            compared += 1
            score = _title_similarity(title, ttitle)
            if score >= 35.0:
                sims.append({"topic_id": tid, "title": ttitle, "similarity": score, "status": tst})
        sims.sort(key=lambda x: x["similarity"], reverse=True)
        top_sims = sims[:3]
        lint = lint_terminology({"title": title, "description": desc, "requirements": req})

        fields = {"title": title, "description": desc, "requirements": req}
        system = "帮助教师检查选题的边界与可验证性。仅选择题名、课题简介或研究要求中的原句。" + REVIEW_CONTRACT + "\n" + term_clause
        user_p = json.dumps(fields, ensure_ascii=False)
        meta = {"similar_topics": top_sims, "compared_count": compared, "terminology_issue_count": lint["issue_count"]}

        def parser(raw: str, fb: dict) -> dict:
            points = reviewed(_extract_json_block(raw) or {}, fields)
            risks = []
            if top_sims:
                risks.append("对照相近题名，说明研究对象、方法或交付物的差异。")
            if not desc:
                risks.append("补充课题简介，写清希望解决的问题。")
            if not req:
                risks.append("明确预期成果和验收方式。")
            risks.extend(dict.fromkeys(p["tip"] for p in points))
            labels = {"title": "题名", "description": "课题简介", "requirements": "技术与成果要求"}
            return {
                "verdict": f"发现相近题名，最高相似度为 {top_sims[0]['similarity']}%。" if top_sims else
                           ("比对范围内没有相近题名。" if compared else "暂无可比对的已发布题目。"),
                "risks": risks[:4] or ["核对选题范围和预期成果能否一一对应。"],
                "polished_description": lint["fixed_fields"].get("description", "") if internal(desc) else "",
                "polished_requirements": lint["fixed_fields"].get("requirements", "") if internal(req) else "",
                "similar_topics": top_sims, "terminology": lint,
                "source_notes": [_comparison_note(meta), note("内容和术语", "本次提交的选题 · 系统术语表",
                                                              f"{title} · 术语提醒 {lint['issue_count']} 处")]
                                + [note("核对建议", labels[p["field"]], p["quote"]) for p in points],
            }

        return system, user_p, meta, local_reviews(fields), parser

    # ---------- 2. 校标任务书一键起草 ----------
    def _prep_task_book_draft(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role not in ("TEACHER", "ADMIN"):
            raise PermissionDeniedException("仅指导教师或教务管理员可使用 AI 起草任务书")
        cycle_id = payload.get("cycle_id")
        if not cycle_id:
            raise BusinessException("缺少学生流程 cycle_id")
        cycle = self.db.get(GraduationCycle, int(cycle_id))
        if cycle is None or cycle.topic_id is None:
            raise ResourceNotFoundException("该学生尚未完成选题")
        if user.role == "TEACHER" and cycle.teacher_id != user.profile_id:
            raise PermissionDeniedException("仅可为本人指导的学生起草任务书")
        topic = self.db.get(GraduationTopic, cycle.topic_id)
        book = self.db.scalar(select(TaskBook).where(TaskBook.cycle_id == cycle.id))
        version = task_book_version(cycle, book, {
            "topic_title": topic.title if topic else None,
            "topic_description": topic.description if topic else None,
            "topic_requirements": topic.requirements if topic else None,
        })
        if payload.get("expected_version", version) != version:
            raise ConflictException("任务书已变化，请重新打开后核对")
        if not topic or not internal(topic.title):
            raise BusinessException("无法核对当前课题，请先确认选题。")
        title = topic.title

        system = (
            "你是高校毕业设计指导教师助手。仅整理课题原文，按原顺序分段，不改动事实。"
            "严格输出 JSON，main_tasks 对应 topic_description，basic_requirements 对应 topic_requirements。"
            "没有内容时填待确认。schedule_items 为九个字符串，依次从对应的任务模板选取一条适合课题的原始任务，"
            "不带序号和日期。禁止提供参考文献、数据、要求或其他外部内容。\n"
            f"{term_clause}"
        )
        user_p = json.dumps({
            "academic_year": cycle.academic_year,
            "topic_title": title,
            "topic_description": topic.description if topic else "",
            "topic_requirements": topic.requirements if topic else "",
            "schedule_template": [item["tasks"] for item in DEFAULT_TASK_BOOK_SCHEDULE_ITEMS],
        }, ensure_ascii=False)
        mock = {
            "main_tasks": topic.description if topic and topic.description else "待确认",
            "basic_requirements": topic.requirements if topic and topic.requirements else "待确认",
            "schedule_items": [it["tasks"] for it in DEFAULT_TASK_BOOK_SCHEDULE_ITEMS],
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            items = obj.get("schedule_items")
            if not isinstance(items, list) or len(items) != len(DEFAULT_TASK_BOOK_SCHEDULE_ITEMS):
                raise ValueError("任务书进度表未覆盖全部模板阶段")
            # 模板序号和周次由系统提供。解析后统一核对阶段任务。
            if not all(isinstance(item, str) and item.strip() for item in items):
                raise ValueError("任务书进度表存在无效任务")
            out = {
                "main_tasks": _text(obj, "main_tasks"),
                "basic_requirements": _text(obj, "basic_requirements"),
                "schedule_items": [
                    {**template, "tasks": task.strip()}
                    for template, task in zip(DEFAULT_TASK_BOOK_SCHEDULE_ITEMS, items, strict=True)
                ],
                "reference_materials": "",
            }
            return out

        return system, user_p, {"topic_title": title, "version": version}, mock, parser

    # ---------- 3. 开题报告 8 章写作助手 ----------
    def _prep_opening_assist(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role != "STUDENT":
            raise PermissionDeniedException("仅学生可使用开题写作辅助")
        cycle = get_active_cycle(self.db, user.profile_id)
        topic = self.db.get(GraduationTopic, cycle.topic_id) if (cycle and cycle.topic_id) else None
        title = str(payload.get("title") or (topic.title if topic else "毕业设计课题")).strip()
        target_field = str(payload.get("field") or "literature_review").strip()
        current_text = str(payload.get("current_text") or "").strip()

        system = "只检查学生开题栏目中提供的内容及课题名称。" + REVIEW_CONTRACT + "\n" + term_clause
        fields = {"topic_title": title, "current_text": current_text}
        user_p = json.dumps({**fields, "target_field": target_field}, ensure_ascii=False)

        def parser(raw: str, fb: dict) -> dict:
            points = reviewed(_extract_json_block(raw) or {}, fields)
            tips = list(dict.fromkeys(p["tip"] for p in points))
            return {
                "field": target_field,
                "draft": "\n".join(tips) or "先列出本栏要回答的问题，再对照现有材料写明依据和待验证的内容。",
                "source_notes": [note("写作提纲", "当前选题和开题草稿", title)] + [
                    note("核对建议", "栏目原文" if p["field"] == "current_text" else "选题名称", p["quote"]) for p in points
                ],
            }

        return system, user_p, {"target_field": target_field}, local_reviews(fields), parser

    # ---------- 4. 学生周报要点一键整理 ----------
    def _prep_guidance_polish(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role != "STUDENT":
            raise PermissionDeniedException("仅学生可使用周报整理助手")
        raw_notes = str(payload.get("student_summary") or "").strip()
        if len(raw_notes) < 4:
            raise BusinessException("请先输入至少 4 个字的本周工作要点")
        if len(raw_notes) > 4000:
            raise BusinessException("周报要点不能超过 4000 字")
        week_no = payload.get("week_no") or 1
        system = (
            "你是毕业设计周报整理助手。仅在原文句末调整分段，允许规范术语大小写。"
            "保留每句的所有文字、数字和标点，不添加标题、进展、计划或评价。"
            f'只输出 JSON 对象 {{"polished_summary": "按原顺序分段的周报"}}。\n{term_clause}'
        )
        user_p = json.dumps({"week_no": week_no, "raw_notes": raw_notes}, ensure_ascii=False)

        def parser(raw: str, fb: dict) -> dict:
            text = _text(_extract_json_block(raw) or {}, "polished_summary")
            return {"polished_summary": polish(raw_notes, text),
                    "source_notes": [note("整理依据", "学生本次填写的周报要点", raw_notes)]}

        return system, user_p, {"week_no": week_no}, {"polished_summary": raw_notes}, parser

    # ---------- 5. 导师周报批阅意见生成 ----------
    def _prep_guidance_feedback(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role not in ("TEACHER", "ADMIN"):
            raise PermissionDeniedException("仅指导教师或管理员可生成周报指导意见")
        rec_id = payload.get("record_id")
        if not rec_id:
            raise BusinessException("缺少周报记录 record_id")
        rec = self.db.get(GuidanceRecord, int(rec_id))
        if rec is None:
            raise ResourceNotFoundException("指导记录不存在")
        if user.role == "TEACHER" and rec.teacher_id != user.profile_id:
            raise PermissionDeniedException("仅可批阅本人指导学生的周报")

        if rec.status != "PENDING_FEEDBACK":
            raise ConflictException("该周报已批阅，请刷新列表")

        recent = self.db.scalars(
            select(GuidanceRecord)
            .where(
                GuidanceRecord.cycle_id == rec.cycle_id, GuidanceRecord.teacher_id == rec.teacher_id,
                GuidanceRecord.student_id == rec.student_id, GuidanceRecord.week_no < rec.week_no,
                GuidanceRecord.status == "CONFIRMED",
            )
            .order_by(GuidanceRecord.week_no.desc(), GuidanceRecord.id.desc())
            .limit(3)
        ).all()
        system = ("帮助老师批阅本周报告。仅从 current_summary 栏目选择原句，历史意见只用于确定本周核对重点。"
                  + REVIEW_CONTRACT + "\n" + term_clause)
        fields = {"current_summary": rec.student_summary or ""}
        source = f"第 {rec.week_no} 周 · 学生周报"
        user_p = json.dumps({
            "week_no": rec.week_no,
            "current_summary": rec.student_summary or "",
            "recent_history": [
                {"week_no": r.week_no, "summary": (r.student_summary or "")[:600], "feedback": (r.teacher_feedback or "")[:400]}
                for r in recent
            ],
        }, ensure_ascii=False)

        def parser(raw: str, fb: dict) -> dict:
            points = reviewed(_extract_json_block(raw) or {}, fields)
            if not points:
                return {"feedback": "请对照任务书说明本周进展，并列出可以核查的成果与下一步安排。",
                        "source_notes": [note("核对范围", source, fields["current_summary"])]}
            return {
                "feedback": "\n".join(f"关于“{p['quote']}”，请{p['tip']}" for p in points[:2]),
                "source_notes": [note("批阅建议", source, p["quote"]) for p in points[:2]],
            }

        return system, user_p, {"record_id": rec.id, "history_count": len(recent)}, local_reviews(fields), parser

    # ---------- 6. 阶段报告导师 AI 辅审摘要 + 评语建议 ----------
    def _prep_stage_review_assist(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role not in ("TEACHER", "ADMIN"):
            raise PermissionDeniedException("仅教师或管理员可使用阶段报告 AI 辅审")
        stage = str(payload.get("stage") or "").lower()
        report_id = payload.get("report_id")
        from app.modules.stages.catalog import REPORT_STAGES
        from app.modules.stages.engine import FIELD_LABELS_CN
        from app.modules.stages.revisions import FOLLOWUP_PROMPT, revision_for

        cfg = REPORT_STAGES.get(stage)
        if not cfg or not report_id:
            raise BusinessException("参数无效：需要合法的 stage 与 report_id")
        rep = self.db.get(cfg.model, int(report_id))
        if rep is None:
            raise ResourceNotFoundException("阶段材料不存在")
        if user.role == "TEACHER" and rep.teacher_id != user.profile_id:
            raise PermissionDeniedException("仅可辅审本人指导学生的阶段材料")

        if rep.status != "SUBMITTED" or payload.get("version", rep.current_version) != rep.current_version:
            raise ConflictException("材料已变更，请刷新后再审核")

        revision = revision_for(self.db, cfg, rep)
        field_map = {key: value.strip()[:1200] for key in cfg.fields
                     if isinstance(value := getattr(rep, key, None), str) and value.strip()}
        if rep.file_id:
            if not rep.file_text:
                raise BusinessException("原件没有可提取的文字，请直接预览并人工审核")
            field_map = {"file_text": rep.file_text[:12000]}
        lint = lint_terminology(field_map)

        system = "辅助教师审阅本版阶段材料，只选取 content 中的原句。" + REVIEW_CONTRACT + "\n" + term_clause
        facts = {"stage": stage, "version": rep.current_version, "content": field_map,
                 "terminology_issues": lint["issues"][:10]}
        if revision:
            facts["退回复查"] = revision.prompt(FIELD_LABELS_CN)
            system += "\n" + FOLLOWUP_PROMPT
        user_p = json.dumps(facts, ensure_ascii=False)
        version = rep.current_version or 1
        stage_name = {"opening": "开题", "midterm": "中期", "final": "终期"}[stage]
        origin = f"{stage_name}材料 · 第 {version} 版"

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            points = reviewed(obj, field_map)
            notes = [note("送审版本与术语提醒", origin, f"系统术语表在本次送审摘录中标记 {lint['issue_count']} 处。")]
            notes.extend(note("核对建议", origin + " · " + FIELD_LABELS_CN.get(p["field"], "正文"), p["quote"])
                         for p in points)
            tips = list(dict.fromkeys(p["tip"] for p in points))
            if lint["issue_count"]:
                tips.append("请对照术语提醒核实英文拼写和大小写。")
            if revision:
                notes.append(note("退回复查", "上次审核意见与本次材料对照", revision.comment))
            return {
                "summary": origin + ("，以下内容建议人工核对。" if points else "，未提取到可核对的重点原句。"),
                "weaknesses": [f"{FIELD_LABELS_CN.get(p['field'], '正文')} · {p['quote']}" for p in points],
                "suggested_comment": "".join(tips) or "请对照本阶段的研究目标，标明各项结论的依据。",
                "terminology": lint,
                "followups": revision.followups(obj.get("followups")) if revision else [],
                "source_notes": notes,
            }

        meta = {"terminology_issue_count": lint["issue_count"]}
        if revision:
            meta["revision"] = revision.public()
        return system, user_p, meta, local_reviews(field_map), parser

    # ---------- 7. 现场答辩盲审安全 AI 追问建议 ----------
    def _defense_context(self, payload: dict, user: CurrentUser):
        if user.role not in ("TEACHER", "ADMIN"):
            raise PermissionDeniedException("仅答辩评委或教务管理员可使用现场辅助")
        assignment_id = payload.get("assignment_id")
        if not assignment_id:
            raise BusinessException("缺少答辩席位 assignment_id")
        asgn = self.db.get(DefenseAssignment, int(assignment_id))
        if asgn is None:
            raise ResourceNotFoundException("答辩席位不存在")
        sess = self.db.get(DefenseSession, asgn.session_id)
        cycle = self.db.get(GraduationCycle, asgn.cycle_id)
        if sess is None or cycle is None:
            raise ResourceNotFoundException("场次或学生流程不存在")
        if user.role == "TEACHER":
            is_ex = self.db.scalar(
                select(DefenseExaminer.id).where(
                    DefenseExaminer.session_id == sess.id,
                    DefenseExaminer.teacher_id == user.profile_id,
                )
            )
            if is_ex is None:
                raise PermissionDeniedException("仅本场次指派评委可生成该席位追问建议")

        if sess.status == SessionStatus.CANCELLED.value:
            raise BusinessException("该场次已取消")
        # 除身份列外，标题、材料与速记中也可能出现姓名和学号。
        identities: set[str] = set()
        if sess.is_blind:
            for profile, profile_id, code in (
                (StudentProfile, cycle.student_id, StudentProfile.student_no),
                (TeacherProfile, cycle.teacher_id, TeacherProfile.teacher_no),
            ):
                row = self.db.execute(select(SysUser.real_name, code).join(
                    profile, profile.user_id == SysUser.id
                ).where(profile.id == profile_id)).first()
                if row:
                    identities.update(value for value in row if value)

        def mask(text: str) -> str:
            for identity in sorted(identities, key=len, reverse=True):
                text = text.replace(identity, "〔匿名〕")
            return text

        return sess, cycle, mask

    def _prep_defense_questions(self, payload: dict, user: CurrentUser, term_clause: str):
        sess, cycle, mask = self._defense_context(payload, user)
        blind = is_blind_viewer(sess, cycle, user)
        topic = self.db.get(GraduationTopic, cycle.topic_id) if cycle.topic_id else None
        # 开题与中期评委不应获取后续阶段的信息。只提取已提交的内容，排除草稿。
        mat_ctx = {
            "stage": sess.stage,
            "is_blind": blind,
            "topic_title": mask(topic.title) if topic else "未命名课题",
        }
        stages = [
            ("OPENING", OpeningReport, ("research_background", "research_content", "technical_route")),
            ("MIDTERM", MidtermReport, ("completed_content", "existing_problems", "next_plan")),
            ("FINAL", FinalDefense, ("summary", "technical_solution", "innovation", "test_result")),
        ]
        for stage, model, fields in stages:
            report = self.db.scalar(select(model).where(
                model.cycle_id == cycle.id, model.student_id == cycle.student_id,
                model.topic_id == cycle.topic_id, model.status.in_(("SUBMITTED", "APPROVED"))
            ))
            if report and report.file_id:
                # 盲审原件可能内嵌身份信息，仅使用已脱敏的课题信息。
                if not blind and report.file_text:
                    mat_ctx[stage.lower()] = {"file_text": mask(report.file_text)[:2000]}
            elif report:
                mat_ctx[stage.lower()] = {
                    field: mask(getattr(report, field))[:500] for field in fields if getattr(report, field)
                }
            if sess.stage == stage:
                break
        from app.modules.stages.engine import FIELD_LABELS_CN

        system = (
            "为现场评委选出适合追问的材料原句。开题侧重方案，中期侧重进度，终期侧重验证。"
            "field 用 阶段.字段 形式，例如 opening.technical_route。不得补充身份、假定进展或代替评委评分。"
            + REVIEW_CONTRACT + "\n" + term_clause
        )
        fields = {f"{stage}.{k}": v for stage, material in mat_ctx.items()
                  if isinstance(material, dict) for k, v in material.items()}

        def parser(raw: str, fb: dict) -> dict:
            return oral_questions(_extract_json_block(raw) or {}, mat_ctx, FIELD_LABELS_CN)

        meta = {"is_blind": blind, "topic_title": mat_ctx["topic_title"]}
        return system, json.dumps(mat_ctx, ensure_ascii=False), meta, local_reviews(fields), parser

    # ---------- 8. 答辩问答纪要一键规范化 ----------
    def _prep_defense_minutes_polish(self, payload: dict, user: CurrentUser, term_clause: str):
        _, _, mask = self._defense_context(payload, user)
        raw_notes = mask(str(payload.get("qa_minutes") or "").strip())
        if len(raw_notes) > 8000:
            raise BusinessException("纪要不能超过 8000 字")
        if len(raw_notes) < 4:
            raise BusinessException("请先在纪要框中输入现场速记要点后再整理")
        system = (
            "整理现场速记。仅在句末分段，允许规范术语大小写。保留原文每个字和符号，不编造问题、发言人、编号或评价。"
            f'只输出 JSON 对象 {{"polished_minutes":"按原顺序分段的纪要"}}。\n{term_clause}'
        )

        def parser(raw: str, fb: dict) -> dict:
            text = _text(_extract_json_block(raw) or {}, "polished_minutes")
            return {"polished_minutes": polish(raw_notes, text),
                    "source_notes": [note("整理依据", "本席位 · 当前现场速记", raw_notes)]}

        user_p = json.dumps({"raw_notes": raw_notes}, ensure_ascii=False)
        return system, user_p, {}, {"polished_minutes": raw_notes}, parser

    # ---------- 9. 优秀论文推荐理由起草 ----------
    def _prep_excellence_reason(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role not in ("TEACHER", "ADMIN"):
            raise PermissionDeniedException("仅指导教师或教务管理员可起草优秀论文推荐理由")
        cycle_id = payload.get("cycle_id")
        if not cycle_id:
            raise BusinessException("缺少 cycle_id")
        cycle = self.db.get(GraduationCycle, int(cycle_id))
        if cycle is None:
            raise ResourceNotFoundException("毕业流程记录不存在")
        if user.role == "TEACHER" and cycle.teacher_id != user.profile_id:
            raise PermissionDeniedException("仅可为本人指导的学生起草推荐理由")
        row = record_for(self.db, cycle.id)
        if not row or row.status in ("NOMINATED", "APPROVED"):
            raise ConflictException("提名已处理，请刷新后核对")
        limits = thresholds(self.db)
        verify_version(row, limits, payload.get("expected_version"))
        why = blocker(row, limits)
        if why:
            raise ConflictException(why)
        fin = self.db.scalar(select(FinalDefense).where(FinalDefense.cycle_id == cycle.id,
                                                         FinalDefense.student_id == row.student_id,
                                                         FinalDefense.topic_id == row.topic_id))
        title = row.topic_title or "毕业论文（设计）"
        score = row.score
        reuse = row.status == "REJECTED" and row.teacher_id == row.nominated_teacher and row.student_id == row.nominated_student
        system = ("根据退回意见，从本次通过审核的终期原件或摘要和创新点中选取推荐依据，"
                  "不得将退回意见或上次推荐原稿作为证据。" + SELECT_EXCERPTS + "\n" + term_clause)
        fields = {}
        if fin and fin.status == "APPROVED":
            if fin.file_id:
                fields["终期原件"] = (fin.file_text or "")[:1200]
            else:
                fields = {"终期摘要": (fin.summary or "")[:600], "创新点": (fin.innovation or "")[:400]}
        user_p = json.dumps({
            "topic_title": title, "final_score": score,
            "previous_reason": row.nomination_reason if reuse else "",
            "review_comment": row.review_comment if reuse else "",
            "approved": fields,
        }, ensure_ascii=False)

        def parser(raw: str, fb: dict) -> dict:
            selected = excerpts(_extract_json_block(raw) or {}, fields, count=2)
            reason = f"《{internal(title) or '毕业论文（设计）'}》终期答辩成绩为 {score} 分。"
            notes = [note("课题与成绩", "本流程选题 · 最新已发布终期成绩", reason)]
            for field, quote in selected:
                reason += f"{field}中写道“{quote}”。"
                notes.append(note("推荐依据", "已审核的终期材料 · " + field, quote))
            reason += "现推荐参评优秀毕业论文（设计），请结合终期材料复核。"
            return {"nomination_reason": reason, "source_notes": notes}

        return system, user_p, {"topic_title": title}, {"quotes": []}, parser

    # ---------- 10. 优秀展馆作品亮点速览(严守 ArchiveConsent) ----------
    def _prep_showcase_digest(self, payload: dict, user: CurrentUser, term_clause: str):
        nom_id = payload.get("nomination_id")
        if not nom_id:
            raise BusinessException("缺少展品 nomination_id")
        stmt, c = showcase_rows()
        work = self.db.scalar(stmt.where(c.id == int(nom_id)))
        if work is None:
            raise ConflictException("该展品已变化或不再展出，请刷新列表")
        can_meta = work.consent_visibility in ("METADATA", "FULL_TEXT")
        # 只将展馆公开可见的学术信息交给模型，不传个人身份、内部评审文字或成绩。
        safe_ctx = {
            "title": work.archive_title,
            "academic_year": work.academic_year,
            "award_level": AWARD_LEVEL_CN.get(work.award_level, work.award_level),
            "abstract": work.abstract,
            "keywords": work.keywords,
        }
        system = "从获奖作品已授权的公开摘要和关键词中选择亮点。" + SELECT_EXCERPTS + "\n" + term_clause
        user_p = json.dumps(safe_ctx, ensure_ascii=False)

        def parser(raw: str, fb: dict) -> dict:
            selected = excerpts(_extract_json_block(raw) or {}, {
                "公开摘要": safe_ctx["abstract"], "公开关键词": safe_ctx["keywords"],
            })
            title = internal(safe_ctx["title"]) or "该作品"
            heading = f"《{title}》 · {safe_ctx['academic_year']} · {safe_ctx['award_level']}"
            return {
                "one_liner": heading,
                "highlights": [text for _, text in selected] or ["暂无可引用的公开摘要或关键词。"],
                "source_notes": [note("获奖信息", "优秀作品展馆 · 公开题录", heading)]
                                + [note("作品摘录", "授权展品 · " + field, text) for field, text in selected],
            }

        return system, user_p, {"consent_metadata": can_meta}, {"quotes": []}, parser


class DashboardBriefService:
    """先推送可操作的规则快照，再补充模型建议。缓存仅存建议，不复用权限、链接或事实。"""

    def __init__(self, db: Session):
        self.db = db

    def _build_snapshot(self, user: CurrentUser, role: str) -> tuple[dict, list[dict], str]:
        from app.shared.lifecycle import student_workbench
        from app.shared.review_queue import review_queue

        if role != "STUDENT":
            return review_queue(self.db, user)
        work = student_workbench(self.db, user.profile_id)
        cards, step, ctx = work["cards"], work["next_action"], work["action_context"]
        actions = [{
            "title": step["title"], "detail": step["description"][:180], "route": step["route"],
            "cta": step["cta_label"], "level": "high" if step["urgency"] in ("danger", "warning") else "normal",
        }]
        for item in work["todo_items"]:
            if item["path"] == step["route"]:
                continue
            actions.append({"title": item["text"], "route": item["path"], "detail": "",
                            "cta": "查看", "level": "high" if item["level"] == "warn" else "normal"})
        # 审核意见、任务标题等自定义文本只在本人的卡片展示，不放进模型输入。
        snapshot = {
            "学年": ctx["academic_year"], "阶段": cards["current_stage_cn"], "状态": ctx["status"],
            "已完成": ctx["completed"], "版本": ctx["version"], "进度百分比": cards["progress_percent"], "当前操作": step["cta_label"],
            "等待处理": ctx["waiting"], "任务书": cards["task_book_status_cn"],
            "周报已确认": cards["guidance_confirmed"], "周报待批阅": cards["guidance_pending"],
            "周报要求": cards["guidance_min_required"], "查重达标": cards["plagiarism_passed"],
            "剩余天数": work["deadline_info"].get("days_left"),
        }
        summary = f"当前进度 {cards['progress_percent']}%。{step['title']}。"
        return snapshot, actions[:3], summary

    @staticmethod
    def _advice(text: str, snapshot: dict) -> str:
        """模型只能给出一句建议，不能改动已核实的事实、审批结论和按钮。"""
        advice = _text(_extract_json_block(text) or {}, "advice")
        if len(advice) > 120 or not check_action(advice) or re.search(r"[{}<>/\\]|https?:|[0-9０-９]|已毕业|审核通过|正式成绩|已发送|已批准", advice):
            raise ValueError("简报包含未经确认的结论、链接或数字")
        if snapshot.get("等待处理") and re.search(r"(提交|补交|催促|签收|上传|撤回|重交)", advice):
            raise ValueError("不能催促待处理的学生再次办理")
        return advice

    @staticmethod
    def _basis(role: str, snapshot: dict) -> str:
        if role == "STUDENT":
            return "个人毕设进度、当前阶段任务及最近审核记录"
        scope = "指导学生" if role == "TEACHER" else "全校"
        return f"{snapshot['学年']} · {scope}待办列表与流程风险记录"

    def stream(self, user: CurrentUser, *, force: bool = False) -> Generator[dict, None, None]:
        role = user.role
        yield {"event": "stage", "data": {"message": "正在核对最新进度和待办…"}}
        snapshot, actions, summary = self._build_snapshot(user, role)
        result = {"role": role, "summary": summary, "actions": actions, "cached": False,
                  "generated_at": datetime.now().isoformat(timespec="seconds"), "source": "rules",
                  "basis": self._basis(role, snapshot)}
        yield {"event": "meta", "data": result.copy()}
        if role == "STUDENT" and snapshot["已完成"]:
            yield {"event": "result", "data": result}
            yield {"event": "done", "data": {"status": "SUCCESS", "cached": False}}
            return

        started = datetime.now()
        chunks: list[str] = []
        model_name = None
        status = "SUCCESS"
        prompt = json.dumps({"身份": {"ADMIN": "教务", "TEACHER": "导师", "STUDENT": "学生"}[role],
                             "业务快照": snapshot}, ensure_ascii=False)
        system = (
            '你是毕业设计管理助手。只输出 JSON {"advice":"一句建议"}。结合当前阶段给出一个具体核对方法，'
            '以核对、确认、检查或建议开头，中文六十字以内。不要复述状态或数量，不写数字、日期、路径和审批结论，不代替用户作决定。'
            '等待处理时只建议核对或准备资料，不得要求任何提交、上传、催办或撤回。没有待办时不虚构任务。'
            '教师和教务优先考虑会阻塞学生下一阶段的工作。' + untrusted_note()
        )
        try:
            from app.ai.runtime_config import resolve_ai_config

            llm = LLMFactory.get(self.db)
            model_name = llm.name
            slot = resolve_ai_config(self.db).chat
            cycle = get_active_cycle(self.db, user.profile_id) if role == "STUDENT" else None
            identity = [user.profile_id, cycle.id if cycle else None, slot.provider_id, slot.model, model_name, snapshot, actions]
            digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
            key = BRIEF_CACHE_KEY.format(role=role, user_id=user.id, digest=digest)
            if not force:
                try:
                    cached = redis_client.get(key)
                    if cached:
                        result["advice"] = self._advice(cached.decode() if isinstance(cached, bytes) else cached, snapshot)
                        result.update(cached=True, source="model")
                except Exception as exc:  # noqa: BLE001
                    logger.info("简报缓存不可用，实时生成 %s", type(exc).__name__)
            if model_name == "mock":
                result.update(source="mock", demo=True)
            elif not result["cached"]:
                yield {"event": "stage", "data": {"message": "待办已就绪，正在整理建议…"}}
                for piece in llm.stream(system, prompt, temperature=0.2):
                    chunks.append(piece)
                advice = self._advice("".join(chunks), snapshot)
                result.update(advice=advice, source="model")
                try:
                    redis_client.setex(key, BRIEF_CACHE_TTL, json.dumps({"advice": advice}, ensure_ascii=False))
                except Exception as exc:  # noqa: BLE001
                    logger.info("简报缓存写入失败 %s", type(exc).__name__)
        except GeneratorExit:
            status = "CANCELLED"
            raise
        except Exception as exc:  # noqa: BLE001
            status = "DEGRADED"
            result["degraded"] = True
            logger.warning("简报建议不可用，保留实时待办 role=%s error=%s", role, type(exc).__name__)
        finally:
            elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
            if model_name and not result["cached"]:
                _record_usage(self.db, user_id=user.id, scene="DASHBOARD_BRIEF", model=model_name,
                              in_chars=len(prompt), out_chars=sum(map(len, chunks)), latency_ms=elapsed_ms, status=status)
        if model_name and model_name != "mock" and not result["cached"]:
            # 模型往返期间可能已提交、撤回或完成处理。不能把旧建议配到新任务上。
            self.db.expire_all()
            latest, tasks, caption = self._build_snapshot(user, role)
            if (latest, tasks, caption) != (snapshot, actions, summary):
                result.pop("advice", None)
                result.update(summary=caption, actions=tasks, basis=self._basis(role, latest),
                              generated_at=datetime.now().isoformat(timespec="seconds"), source="rules",
                              changed=True, degraded=True)
                status = "DEGRADED"
        yield {"event": "result", "data": result}
        yield {"event": "done", "data": {"cached": result["cached"], "latency_ms": elapsed_ms, "status": status}}
