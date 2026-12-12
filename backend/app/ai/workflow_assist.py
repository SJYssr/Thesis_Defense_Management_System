"""全流程嵌入式 AI 辅助引擎 + 三端首页「AI 今日行动简报」服务(A1).

核心纪律:
1. 全部模型调用统一走 LLMFactory.get() + AIUsageLog 审计, 不绕过总开关与限流;
2. 全部写作/预检/辅审提示词强制注入《毕业设计专业术语及英文大小写规范》(terminology_prompt_clause);
3. 严格执行角色权限、数据归属、匿名盲审脱敏(is_blind_viewer)与归档公开授权(ArchiveConsent);
4. AI_TEST_MODE=mock 下返回确定性结构化结果, 保证离线测试与演示 100% 稳定。
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Generator
from datetime import datetime
from difflib import SequenceMatcher

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.llm.factory import LLMFactory
from app.ai.prompts import untrusted_note
from app.core.exceptions import (
    BusinessException,
    PermissionDeniedException,
    ResourceNotFoundException,
)
from app.core.permissions import CurrentUser
from app.db.redis import redis_client
from app.models.ai import AIUsageLog
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationProcess,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TaskBook,
    TopicChangeRequest,
    TopicSelection,
)
from app.models.defense import (
    ArchiveConsent,
    ArchivePackage,
    DefenseAssignment,
    DefenseDeferralRequest,
    DefenseExaminer,
    DefenseResult,
    DefenseSession,
    ExcellenceNomination,
)
from app.models.enums import ArchiveStatus, ResultStatus, SessionStatus
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.defense.service import is_blind_viewer
from app.shared.cycle import academic_year_for, get_active_cycle
from app.shared.terminology import (
    DEFAULT_TASK_BOOK_SCHEDULE_ITEMS,
    lint_terminology,
    terminology_prompt_clause,
)

logger = logging.getLogger("app.ai.workflow_assist")

BRIEF_CACHE_KEY = "cache:ai:dashboard_brief:v1:{role}:{user_id}"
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


def _text(obj: dict, key: str, *, required: bool = True) -> str:
    value = obj.get(key) if isinstance(obj, dict) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    if required:
        raise ValueError("模型未返回有效建议")
    return ""


def _points(obj: dict, key: str) -> list[str]:
    values = obj.get(key)
    if not isinstance(values, list):
        return []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()][:5]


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
        logger.warning("记录流程 AI 用量日志失败: %s", exc)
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

        yield {"event": "stage", "data": {"scene": scene, "message": "正在读取业务上下文与校标规范..."}}

        system_prompt, user_prompt, meta, mock_result, parser = (
            prepared if prepared is not None else self._prepare_scene(scene, payload, user)
        )
        if meta:
            yield {"event": "meta", "data": meta}

        yield {"event": "stage", "data": {"scene": scene, "message": "AI 正在生成结构化建议..."}}

        chunks: list[str] = []
        status = "SUCCESS"
        try:
            llm = LLMFactory.get()
            model_name = getattr(llm, "name", "unknown")
            if model_name == "mock":
                preview_text = mock_result.get("_preview") or json.dumps(mock_result, ensure_ascii=False, indent=2)
                for i in range(0, len(preview_text), 24):
                    piece = preview_text[i : i + 24]
                    chunks.append(piece)
                    yield {"event": "delta", "data": piece}
                clean_mock = {k: v for k, v in mock_result.items() if not k.startswith("_")}
                yield {"event": "result", "data": {**clean_mock, "demo": True}}
            else:
                for piece in llm.stream(system_prompt + "\n" + untrusted_note(), user_prompt, temperature=0.35):
                    chunks.append(piece)
                    yield {"event": "delta", "data": piece}
                full_text = "".join(chunks).strip()
                parsed = parser(full_text, mock_result)
                yield {"event": "result", "data": parsed}
        except GeneratorExit:
            status = "CANCELLED"
            raise
        except Exception as exc:  # noqa: BLE001
            status = "FAILED"
            logger.warning("流程 AI 辅助失败 scene=%s error=%s", scene, type(exc).__name__)
            if scene == "topic_audit":
                # 题名相似度由本地规则计算，模型故障时仍可显示真实检索结果。
                yield {"event": "result", "data": {
                    **meta, "degraded": True, "verdict": "AI 分析暂不可用，已比对最近发布的题目。",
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

        system = (
            "你是高校本科毕业设计选题评审专家。请用中文评估课题工作量、难度、边界清晰度与工程可行性，"
            "只依据已填写的内容提出修改建议，不能假定具体框架、数据规模或实验结果。"
            "仅输出紧凑 JSON 对象，包含字段：verdict(60字内的结论)、score(0-100整数)、strengths(字符串数组)、"
            "risks(字符串数组)、polished_description(课题简介)、polished_requirements(技术与成果要求)。"
            "优点和风险各至多2项，每项40字以内。润色时保留原文关键约束，空白栏目仅按题意建议，每栏建议不超过150字。"
            f"不要复述相似题目。\n{term_clause}"
        )
        user_p = json.dumps({
            "title": title, "description": desc, "requirements": req,
            "similar_existing_topics": top_sims, "terminology_issues": lint["issues"][:8],
        }, ensure_ascii=False)
        mock = {
            "verdict": f"课题「{title}」方向明确、工程闭环完整，建议进一步量化核心性能与实验对比指标。",
            "score": 86,
            "strengths": ["选题贴合本科专业培养目标，兼具系统实现与算法/数据验证价值。", "技术栈清晰，具备按学期节奏分阶段交付的可行性。"],
            "risks": [
                "若存在高相似历史课题，请明确差异化创新模块避免撞题。" if top_sims else "建议细化数据集规模与评测指标，防止工作量评估模糊。",
            ],
            "polished_description": desc or f"本课题围绕「{title}」开展需求调研、架构设计与原型系统研发，采用前后端分离与规范数据持久化方案，解决核心业务痛点并完成对比测试。",
            "polished_requirements": req or "1. 规范使用 Spring Boot/FastAPI、Vue.js 与 MySQL/PostgreSQL 等主流技术栈；\n2. 完成核心业务闭环与单元测试，输出完整毕业设计说明书（论文）。",
            "similar_topics": top_sims,
            "terminology": lint,
            "_preview": f"【选题体检结论】课题「{title}」可行性良好（86分），已生成润色后的课题简介与技术要求，可一键回填。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            return {
                "verdict": _text(obj, "verdict"),
                "score": obj["score"] if type(obj.get("score")) is int and 0 <= obj["score"] <= 100 else None,
                "strengths": _points(obj, "strengths"),
                "risks": _points(obj, "risks"),
                "polished_description": _text(obj, "polished_description", required=False),
                "polished_requirements": _text(obj, "polished_requirements", required=False),
                "similar_topics": top_sims,
                "terminology": lint,
            }

        meta = {"similar_topics": top_sims, "compared_count": compared, "terminology_issue_count": lint["issue_count"]}
        return system, user_p, meta, mock, parser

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
        title = topic.title if topic else "毕业设计课题"

        system = (
            "你是高校毕业设计指导教师助手。请严格按照学校正式《毕业论文（设计）任务书》格式起草完整任务书，"
            "输出严格 JSON，包含 4 个键：\n"
            "- main_tasks: 250字内，分「一、研究目的」与「二、研究任务（系统需求分析、系统设计、功能开发与实现、系统测试与优化）」\n"
            "- basic_requirements: 250字内，分「调查研究」「技术与方法」「设计技术要求」「原始资料（数据）」「注意事项」\n"
            "- schedule_items: 9个字符串，按给定的校标阶段顺序，每项只写一条与本课题相关、可核验的任务，"
            "每项35字内，不输出序号或日期。\n"
            "- reference_materials: 字符串，最多3条与课题相关的真实官方文档名，无法确认则留空，不得编造引文。\n"
            "只输出紧凑 JSON，禁止补造技术栈、数据规模和验收数值。\n"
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
            "main_tasks": (
                f"一、研究目的\n本课题旨在围绕「{title}」构建架构清晰、性能可靠的软件系统，提升业务数字化与智能化水平。\n\n"
                "二、研究任务\n系统需求分析\n（1）调研核心业务场景与多角色痛点，形成完整《需求规格说明书》；\n"
                "系统设计\n（1）采用前后端分离架构完成模块划分、RESTful 接口定义与数据库 E-R 设计；\n"
                "功能开发与实现\n（1）完成核心业务闭环、权限控制与数据可视化展示；\n"
                "系统测试与优化\n（1）完成单元测试、集成测试及并发性能优化。"
            ),
            "basic_requirements": (
                "调查研究\n（1）查阅国内外相关文献不少于 10 篇，梳理主流技术方案与不足。\n\n"
                "技术与方法\n（1）规范采用 Spring Boot / Python、Vue.js、MySQL / PostgreSQL 与 Redis 等技术栈。\n\n"
                "设计技术要求\n（1）数据库表结构满足第三范式并建立合理索引；\n（2）接口遵循 RESTful 规范并具备完善异常处理。\n\n"
                "原始资料（数据）\n（1）公开基准数据集及开源框架官方文档。\n\n"
                "注意事项\n（1）严守学术诚信，严格遵守《毕业设计专业术语及英文大小写规范》，定期向导师汇报进展。"
            ),
            "schedule_items": [dict(it) for it in DEFAULT_TASK_BOOK_SCHEDULE_ITEMS],
            "reference_materials": (
                "[1] Craig Walls. Spring Boot 实战[M]. 北京: 人民邮电出版社, 2022.\n"
                "[2] 霍春阳. Vue.js 设计与实现[M]. 北京: 人民邮电出版社, 2022.\n"
                "[3] Baron Schwartz. 高性能 MySQL[M]. 北京: 电子工业出版社, 2022."
            ),
            "_preview": f"已按学校《毕业论文（设计）任务书》标准结构为「{title}」生成研究目的与任务、基本要求、9 阶段进度安排及参考资料，点击「一键填入表单」即可编辑下发。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            items = obj.get("schedule_items")
            if not isinstance(items, list) or len(items) != len(DEFAULT_TASK_BOOK_SCHEDULE_ITEMS):
                raise ValueError("任务书进度表缺少校标要求的九个阶段")
            # 校标序号和周次由系统提供。模型只需按顺序给出各阶段的课题任务。
            if not all(isinstance(item, str) and item.strip() for item in items):
                raise ValueError("任务书进度表存在无效任务")
            out = {
                "main_tasks": _text(obj, "main_tasks"),
                "basic_requirements": _text(obj, "basic_requirements"),
                "schedule_items": [
                    {**template, "tasks": task.strip()}
                    for template, task in zip(DEFAULT_TASK_BOOK_SCHEDULE_ITEMS, items, strict=True)
                ],
                "reference_materials": _text(obj, "reference_materials", required=False),
            }
            # 二次过一遍术语规则自动修大小写
            lint = lint_terminology({
                "main_tasks": out["main_tasks"],
                "basic_requirements": out["basic_requirements"],
                "reference_materials": out["reference_materials"],
            })
            out["main_tasks"] = lint["fixed_fields"]["main_tasks"]
            out["basic_requirements"] = lint["fixed_fields"]["basic_requirements"]
            out["reference_materials"] = lint["fixed_fields"]["reference_materials"]
            return out

        return system, user_p, {"topic_title": title}, mock, parser

    # ---------- 3. 开题报告 8 章写作助手 ----------
    def _prep_opening_assist(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role != "STUDENT":
            raise PermissionDeniedException("仅学生可使用开题写作辅助")
        cycle = get_active_cycle(self.db, user.profile_id)
        topic = self.db.get(GraduationTopic, cycle.topic_id) if (cycle and cycle.topic_id) else None
        title = str(payload.get("title") or (topic.title if topic else "毕业设计课题")).strip()
        target_field = str(payload.get("field") or "literature_review").strip()
        current_text = str(payload.get("current_text") or "").strip()

        system = (
            "你是高校开题报告写作辅导专家。请根据学生课题名称和指定栏目，生成规范、学术、可直接参考修改的中文段落或大纲，"
            f"输出 JSON: {{\"field\": \"字段名\", \"draft\": \"规范化正文\"}}。\n{term_clause}"
        )
        user_p = json.dumps({
            "topic_title": title, "target_field": target_field, "current_text": current_text,
        }, ensure_ascii=False)
        mock = {
            "field": target_field,
            "draft": current_text or f"围绕「{title}」，建议从（1）国外研究现状、（2）国内研究现状及（3）现有系统不足与本课题改进方向三个层次展开论述，并在架构中规范使用 Spring Boot、Vue.js、MySQL 与 Redis 等术语。",
            "_preview": "已为栏目生成学术化写作参考草稿，可直接微调后填入表单。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            draft = str(obj.get("draft") or raw or fb["draft"])
            fixed = lint_terminology({"draft": draft})["fixed_fields"]["draft"]
            return {"field": target_field, "draft": fixed}

        return system, user_p, {"target_field": target_field}, mock, parser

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
            "你是毕业设计周报整理助手。请将学生的零散记录整理为条理清晰、客观具体的中文周报（分「本周完成进展」「遇到的问题与思考」「下周计划」三段），"
            "仅整理原文，保留事实和不确定性。缺少的部分标注待补充，不要虚构进度、困难或计划。"
            f"直接输出 JSON: {{\"polished_summary\": \"整理后的完整周报\"}}。\n{term_clause}"
        )
        user_p = json.dumps({"week_no": week_no, "raw_notes": raw_notes}, ensure_ascii=False)
        mock = {
            "polished_summary": (
                f"【第 {week_no} 周进展总结】\n"
                f"1. 本周完成进展：{raw_notes}\n"
                "2. 存在问题与思考：部分核心边界场景与性能测试尚待补充验证。\n"
                "3. 下周计划：对照任务书里程碑完善模块联调，并整理阶段文档提交导师审阅。"
            ),
            "_preview": "已将您的零散要点整理为「本周完成进展 / 存在问题 / 下周计划」三段式规范周报，可一键回填。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            text = _text(obj, "polished_summary")
            return {"polished_summary": lint_terminology({"t": text})["fixed_fields"]["t"]}

        return system, user_p, {"week_no": week_no}, mock, parser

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
            raise BusinessException("该周报已批阅，请刷新列表")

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
        system = (
            "你是高校本科毕业设计指导教师助手。结合学生历史周报与本周进展，生成具体、鼓励与纠偏并重的中文指导意见（120-260字），"
            "点明本周具体进展与待解决的问题，结合上次意见给出一条可核查的下一步任务，不臆测未报告的工作。"
            f"输出 JSON: {{\"feedback\": \"指导意见正文\"}}。\n{term_clause}"
        )
        user_p = json.dumps({
            "week_no": rec.week_no,
            "current_summary": rec.student_summary or "",
            "recent_history": [
                {"week_no": r.week_no, "summary": (r.student_summary or "")[:600], "feedback": (r.teacher_feedback or "")[:400]}
                for r in recent
            ],
        }, ensure_ascii=False)
        mock = {
            "feedback": (
                f"第 {rec.week_no} 周工作推进有序，已按计划完成阶段任务。建议下周重点强化核心模块的异常边界测试与数据校验，"
                "同步对照《毕业设计专业术语及英文大小写规范》整理设计文档，如有阻塞及时线下沟通。"
            ),
            "_preview": "已结合该生历史周报生成针对性导师指导意见，可一键填入批阅框。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            text = _text(obj, "feedback")
            return {"feedback": lint_terminology({"t": text})["fixed_fields"]["t"]}

        return system, user_p, {"record_id": rec.id, "history_count": len(recent)}, mock, parser

    # ---------- 6. 阶段报告导师 AI 辅审摘要 + 评语建议 ----------
    def _prep_stage_review_assist(self, payload: dict, user: CurrentUser, term_clause: str):
        if user.role not in ("TEACHER", "ADMIN"):
            raise PermissionDeniedException("仅教师或管理员可使用阶段报告 AI 辅审")
        stage = str(payload.get("stage") or "").lower()
        report_id = payload.get("report_id")
        model_map = {"opening": OpeningReport, "midterm": MidtermReport, "final": FinalDefense}
        model_cls = model_map.get(stage)
        if not model_cls or not report_id:
            raise BusinessException("参数无效：需要合法的 stage 与 report_id")
        rep = self.db.get(model_cls, int(report_id))
        if rep is None:
            raise ResourceNotFoundException("阶段材料不存在")
        if user.role == "TEACHER" and rep.teacher_id != user.profile_id:
            raise PermissionDeniedException("仅可辅审本人指导学生的阶段材料")

        if rep.status != "SUBMITTED" or payload.get("version", rep.current_version) != rep.current_version:
            raise BusinessException("材料已变更，请刷新后再审核")

        field_map: dict[str, str] = {}
        for col in rep.__table__.columns.keys():
            if col in ("id", "student_id", "cycle_id", "topic_id", "teacher_id", "status", "review_comment",
                       "current_version", "submitted_at", "reviewed_at", "created_at", "updated_at", "score"):
                continue
            val = getattr(rep, col, None)
            if isinstance(val, str) and val.strip():
                field_map[col] = val.strip()[:1200]
        lint = lint_terminology(field_map)

        system = (
            "你是高校本科毕业设计审核专家辅助助手。请阅读学生提交的阶段材料及术语校验结果，"
            "仅引用材料中的具体事实，指出一项能实际验证的改进措施，不代替教师作出审批或评分决定。"
            "输出 JSON: {\"summary\": \"120字内核心内容摘要\", \"weaknesses\": [\"薄弱点1\", \"薄弱点2\"], "
            "\"suggested_comment\": \"可直接发送给学生的结构化审核评语(100-220字)\"}。\n"
            f"{term_clause}"
        )
        user_p = json.dumps({
            "stage": stage, "version": rep.current_version,
            "content": field_map, "terminology_issues": lint["issues"][:10],
        }, ensure_ascii=False)
        mock = {
            "summary": f"该生提交了第 v{rep.current_version or 1} 版材料，整体结构较完整，技术路线与研究目标基本清晰。",
            "weaknesses": [
                f"检测到 {lint['issue_count']} 处专业术语/英文大小写不规范，建议修改后重新定稿。" if lint["issue_count"] else "部分核心实验指标与对比方案描述偏简略，建议补充量化验证标准。",
                "参考文献与国内外研究现状的关联论述可进一步增强。",
            ],
            "suggested_comment": (
                "材料整体框架符合学院要求，研究目标明确。"
                + (f"请按《专业术语及英文大小写规范》修正 {lint['issue_count']} 处英文大小写与术语表述；" if lint["issue_count"] else "")
                + "建议补充核心模块的测试指标与进度细化节点，完善后推进下一阶段工作。"
            ),
            "terminology": lint,
            "_preview": "已完成阶段材料核心摘要、术语体检与审核评语建议，可点击一键填入评语框。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            return {
                "summary": _text(obj, "summary"),
                "weaknesses": _points(obj, "weaknesses"),
                "suggested_comment": _text(obj, "suggested_comment"),
                "terminology": lint,
            }

        return system, user_p, {"terminology_issue_count": lint["issue_count"]}, mock, parser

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
                model.cycle_id == cycle.id, model.status.in_(("SUBMITTED", "APPROVED"))
            ))
            if report:
                mat_ctx[stage.lower()] = {
                    field: mask(getattr(report, field))[:500] for field in fields if getattr(report, field)
                }
            if sess.stage == stage:
                break
        system = (
            "你是高校本科毕业答辩评委助手。请依据提供的答辩材料（不涉及任何个人身份信息），"
            "每道题应围绕材料中一项具体主张，开题侧重方案，中期侧重进度，终期侧重验证。材料未提及的工作不可视作已完成。"
            "设计 4 道便于现场口述的追问。每题只问一件事，问题55字以内，考察维度8字以内，"
            "参考要点仅列出评分时应核实的证据，最多60字，不写示范答案。只输出紧凑 JSON: "
            "{\"questions\": [{\"question\": \"具体问题\", \"focus\": \"考察维度\", \"expected_points\": \"参考作答要点\"}]}。\n"
            f"{term_clause}"
        )
        user_p = json.dumps(mat_ctx, ensure_ascii=False)
        t_title = mat_ctx["topic_title"]
        mock = {
            "is_blind": blind,
            "questions": [
                {"question": f"在「{t_title}」的系统架构设计中，相比传统单体方案，你当前方案的核心权衡与瓶颈是什么？", "focus": "架构合理性", "expected_points": "能讲清模块解耦、数据一致性及高并发下的瓶颈应对方案。"},
                {"question": "请结合实际测试数据，说明核心功能或算法在异常输入与边界条件下的鲁棒性表现。", "focus": "测试与验证", "expected_points": "给出具体指标、对比基线及失败回退处理逻辑。"},
                {"question": "你的数据库表结构如何保证并发写入下的数据一致性与查询效率？", "focus": "工程实现深度", "expected_points": "阐述主键/唯一约束、索引设计及事务边界。"},
                {"question": "如果后续要将该成果落地到真实生产环境，最先需要重构或补充的环节是什么？", "focus": "工程视野与反思", "expected_points": "能客观分析当前局限并提出可落地改进路径。"},
            ],
            "_preview": f"已为「{t_title}」生成 4 道高区分度现场答辩追问及考察要点" + ("（匿名盲审脱敏模式）" if blind else "") + "。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            questions = obj.get("questions")
            if not isinstance(questions, list) or not questions:
                raise ValueError("模型未返回有效追问")
            return {"is_blind": blind, "questions": [
                {
                    "question": _text(q, "question"),
                    "focus": _text(q, "focus", required=False),
                    "expected_points": _text(q, "expected_points", required=False),
                } for q in questions[:6]
            ]}

        return system, user_p, {"is_blind": blind, "topic_title": t_title}, mock, parser

    # ---------- 8. 答辩问答纪要一键规范化 ----------
    def _prep_defense_minutes_polish(self, payload: dict, user: CurrentUser, term_clause: str):
        _, _, mask = self._defense_context(payload, user)
        raw_notes = mask(str(payload.get("qa_minutes") or "").strip())
        if len(raw_notes) > 8000:
            raise BusinessException("纪要不能超过 8000 字")
        if len(raw_notes) < 4:
            raise BusinessException("请先在纪要框中输入现场速记要点后再整理")
        system = (
            "你是高校答辩委员会记录秘书。请将评委现场速记整理为客观、规范、可直接写入《答辩评分记录与评审签字表》的中文问答纪要"
            "（按「问 1 / 答 1」条理编号，不编造速记之外的事实），输出 JSON: {\"polished_minutes\": \"规范化纪要正文\"}。\n"
            f"{term_clause}"
        )
        user_p = json.dumps({"raw_notes": raw_notes}, ensure_ascii=False)
        mock = {
            "polished_minutes": f"【答辩现场问答纪要】\n问 1：评委就系统核心架构与实现细节进行提问。\n答 1：{raw_notes}\n（评委组记录：学生作答思路较清晰，建议终稿进一步补充实验数据对比说明。）",
            "_preview": "已将现场速记整理为规范《答辩问答纪要》，可一键回填并保存。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            text = _text(obj, "polished_minutes")
            return {"polished_minutes": lint_terminology({"t": text})["fixed_fields"]["t"]}

        return system, user_p, {}, mock, parser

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
        topic = self.db.get(GraduationTopic, cycle.topic_id) if cycle.topic_id else None
        fin = self.db.scalar(select(FinalDefense).where(FinalDefense.cycle_id == cycle.id))
        res = self.db.scalar(
            select(DefenseResult)
            .where(DefenseResult.cycle_id == cycle.id, DefenseResult.stage == "FINAL", DefenseResult.status == ResultStatus.PUBLISHED.value)
            .order_by(DefenseResult.id.desc())
            .limit(1)
        )
        title = topic.title if topic else "毕业论文（设计）"
        score = res.score if res else None
        system = (
            "你是高校优秀毕业论文评审推荐助手。请依据学生课题、创新点与终期答辩成绩，起草 120-220 字规范、庄重的中文推荐理由，"
            f"输出 JSON: {{\"nomination_reason\": \"推荐理由正文\"}}。\n{term_clause}"
        )
        user_p = json.dumps({
            "topic_title": title, "final_score": score,
            "summary": (fin.summary or "")[:600] if fin else "",
            "innovation": (fin.innovation or "")[:400] if fin else "",
        }, ensure_ascii=False)
        mock = {
            "nomination_reason": (
                f"该生毕业论文（设计）《{title}》选题紧贴行业实际需求，研究思路严谨、工程实现完整，创新点突出"
                + (f"，终期正式答辩取得 {score} 分的优异成绩" if score is not None else "")
                + "。论文结构规范、图表详实，具备较强示范推广价值，特推荐参评优秀毕业论文（设计）。"
            ),
            "_preview": "已生成优秀毕业论文规范推荐理由，可一键回填。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            text = str(obj.get("nomination_reason") or raw or fb["nomination_reason"])
            return {"nomination_reason": lint_terminology({"t": text})["fixed_fields"]["t"]}

        return system, user_p, {"topic_title": title}, mock, parser

    # ---------- 10. 优秀展馆作品亮点速览(严守 ArchiveConsent) ----------
    def _prep_showcase_digest(self, payload: dict, user: CurrentUser, term_clause: str):
        nom_id = payload.get("nomination_id")
        if not nom_id:
            raise BusinessException("缺少展品 nomination_id")
        nom = self.db.get(ExcellenceNomination, int(nom_id))
        if nom is None or nom.status != "APPROVED":
            raise ResourceNotFoundException("优秀论文展品不存在或尚未公开")
        cycle = self.db.get(GraduationCycle, nom.cycle_id)
        topic = self.db.get(GraduationTopic, cycle.topic_id) if (cycle and cycle.topic_id) else None
        pkg = self.db.scalar(
            select(ArchivePackage).where(
                ArchivePackage.cycle_id == nom.cycle_id,
                ArchivePackage.status == ArchiveStatus.ARCHIVED.value,
            )
        )
        consent = None
        if pkg is not None:
            consent = self.db.scalar(
                select(ArchiveConsent)
                .where(ArchiveConsent.package_id == pkg.id, ArchiveConsent.revoked_at.is_(None))
                .order_by(ArchiveConsent.id.desc())
                .limit(1)
            )
        can_meta = consent is not None and consent.visibility in ("METADATA", "FULL_TEXT")
        safe_ctx = {
            "title": (pkg.title if (pkg and pkg.title) else (topic.title if topic else "优秀毕设作品")),
            "academic_year": nom.academic_year,
            "award_level": "校级优秀" if nom.award_level == "UNIVERSITY" else "院级优秀",
            "final_score": nom.final_score,
            "nomination_reason": nom.nomination_reason,
            # 未授权 METADATA/FULL_TEXT 时严禁传摘要与关键词
            "abstract": pkg.abstract if (pkg and can_meta) else None,
            "keywords": pkg.keywords if (pkg and can_meta) else None,
        }
        system = (
            "你是全校优秀毕设展馆导览员。仅依据提供的已公开题录与推荐信息（绝不编造未提供内容），"
            "用简洁易懂的中文提炼 3 个可供低年级学生借鉴的亮点，输出 JSON: "
            "{\"one_liner\": \"一句话看懂亮点\", \"highlights\": [\"亮点1\", \"亮点2\", \"亮点3\"]}。\n"
            f"{term_clause}"
        )
        user_p = json.dumps(safe_ctx, ensure_ascii=False)
        mock = {
            "one_liner": f"《{safe_ctx['title']}》荣获{safe_ctx['award_level']}（{nom.final_score}分），以扎实工程闭环与清晰创新点脱颖而出。",
            "highlights": [
                "选题紧扣真实场景痛点，目标与验收指标清晰可量化。",
                "系统架构规范，文档与专业术语表达严谨，具备良好示范价值。",
                "答辩表现与综合评审成绩优异，适合作为同专业毕设参考标杆。",
            ],
            "_preview": f"已为《{safe_ctx['title']}》生成亮点速览。",
        }

        def parser(raw: str, fb: dict) -> dict:
            obj = _extract_json_block(raw) or {}
            return {
                "one_liner": str(obj.get("one_liner") or fb["one_liner"]),
                "highlights": obj.get("highlights") if isinstance(obj.get("highlights"), list) else fb["highlights"],
            }

        return system, user_p, {"consent_metadata": can_meta}, mock, parser


class DashboardBriefService:
    """三端首页「AI 今日行动简报」(Redis 5 分钟短缓存 + 实时流式刷新)."""

    def __init__(self, db: Session):
        self.db = db

    def stream(self, user: CurrentUser, *, force: bool = False) -> Generator[dict, None, None]:
        role = (user.role or "STUDENT").upper()
        cache_key = BRIEF_CACHE_KEY.format(role=role, user_id=user.id)

        if not force:
            try:
                cached_raw = redis_client.get(cache_key)
                if cached_raw:
                    cached_obj = json.loads(cached_raw)
                    cached_obj["cached"] = True
                    yield {"event": "result", "data": cached_obj}
                    yield {"event": "done", "data": {"cached": True, "status": "SUCCESS"}}
                    return
            except Exception:  # noqa: BLE001
                pass

        started = datetime.now()
        llm = LLMFactory.get()
        model_name = getattr(llm, "name", "unknown")
        is_mock = model_name == "mock"

        yield {"event": "stage", "data": {"message": "正在汇总实时业务态势..."}}
        snapshot, fallback_actions, default_summary = self._build_snapshot(user, role)

        system = (
            "你是高校毕业设计管理系统智能工作台助手。请根据用户的实时业务快照，用自然专业的全中文输出今日行动简报，"
            "绝不输出任何英文状态/阶段/风险代码或函数名。输出严格 JSON：\n"
            "{\"summary\": \"50-90字一句话核心态势诊断\", "
            "\"actions\": [{\"title\": \"行动标题\", \"detail\": \"具体原因与建议\", \"route\": \"从快照候选中选择的站内路由\", \"cta\": \"按钮文案\", \"level\": \"high|normal|info\"}]}"
            "（actions 最多 3 条，route 必须取自快照中提供的有效路径）。"
        )
        user_p = json.dumps({"role": role, "snapshot": snapshot, "candidate_actions": fallback_actions}, ensure_ascii=False)

        chunks: list[str] = []
        status = "SUCCESS"
        result_obj: dict | None = None
        try:
            if is_mock:
                for i in range(0, len(default_summary), 20):
                    piece = default_summary[i : i + 20]
                    chunks.append(piece)
                    yield {"event": "delta", "data": piece}
                result_obj = {
                    "role": role,
                    "summary": default_summary,
                    "actions": fallback_actions[:3],
                    "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "cached": False,
                }
            else:
                for piece in llm.stream(system, user_p, temperature=0.3):
                    chunks.append(piece)
                    yield {"event": "delta", "data": piece}
                parsed = _extract_json_block("".join(chunks)) or {}
                valid_routes = {a["route"] for a in fallback_actions}
                actions = []
                if isinstance(parsed.get("actions"), list):
                    for a in parsed["actions"][:3]:
                        if isinstance(a, dict) and a.get("title"):
                            route = str(a.get("route") or "")
                            if route not in valid_routes and fallback_actions:
                                route = fallback_actions[0]["route"]
                            actions.append({
                                "title": str(a.get("title"))[:40],
                                "detail": str(a.get("detail") or "")[:120],
                                "route": route,
                                "cta": str(a.get("cta") or "立即处理")[:12],
                                "level": a.get("level") if a.get("level") in ("high", "normal", "info") else "normal",
                            })
                result_obj = {
                    "role": role,
                    "summary": str(parsed.get("summary") or default_summary)[:220],
                    "actions": actions or fallback_actions[:3],
                    "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "cached": False,
                }

            try:
                redis_client.setex(cache_key, BRIEF_CACHE_TTL, json.dumps(result_obj, ensure_ascii=False))
            except Exception:  # noqa: BLE001
                pass
            yield {"event": "result", "data": result_obj}
        except GeneratorExit:
            status = "CANCELLED"
            raise
        except Exception as exc:  # noqa: BLE001
            status = "FAILED"
            logger.exception("生成首页 AI 行动简报失败 role=%s", role)
            yield {"event": "error", "data": {"message": f"行动简报生成失败：{type(exc).__name__}"}}
        finally:
            elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
            _record_usage(
                self.db,
                user_id=user.id,
                scene="DASHBOARD_BRIEF",
                model=model_name,
                in_chars=len(user_p),
                out_chars=sum(len(c) for c in chunks),
                latency_ms=elapsed_ms,
                status=status,
            )
        yield {"event": "done", "data": {"cached": False, "latency_ms": elapsed_ms, "status": status}}

    def _build_snapshot(self, user: CurrentUser, role: str) -> tuple[dict, list[dict], str]:
        year = academic_year_for(self.db)
        if role == "STUDENT":
            cycle = get_active_cycle(self.db, user.profile_id)
            proc = self.db.scalar(select(GraduationProcess).where(GraduationProcess.cycle_id == cycle.id)) if cycle else None
            tb = self.db.scalar(select(TaskBook).where(TaskBook.cycle_id == cycle.id)) if cycle else None
            g_cnt = self.db.scalar(select(func.count(GuidanceRecord.id)).where(
                GuidanceRecord.cycle_id == cycle.id, GuidanceRecord.status == "CONFIRMED")) if cycle else 0
            actions: list[dict] = []
            if cycle is None or cycle.topic_id is None:
                actions.append({"title": "尽快完成毕业设计选题", "detail": "尚未确定最终课题，请先浏览题目中心或提交自拟申报。", "route": "/student/topics", "cta": "去选题", "level": "high"})
            elif tb is not None and tb.status == "ISSUED":
                actions.append({"title": "签收指导教师下发的任务书", "detail": "任务书已下发待签收，签收后即可按 9 阶段计划推进开题。", "route": "/student/task-book", "cta": "去签收", "level": "high"})
            else:
                stage = proc.current_stage if proc else "OPENING"
                stage_route = {
                    "OPENING": ("/student/opening", "完善并提交开题报告"),
                    "MIDTERM": ("/student/midterm", "推进中期检查材料"),
                    "FINAL": ("/student/final", "准备终期答辩材料"),
                    "MATERIAL": ("/student/material", "上传毕业材料与查重率"),
                    "COMPLETED": ("/student/my-archive", "核对成果归档与公开授权"),
                }.get(stage, ("/student/opening", "推进当前阶段材料"))
                actions.append({"title": stage_route[1], "detail": f"当前总体完成度 {proc.progress_percent if proc else 0}%，建议提交前先做术语大小写校验。", "route": stage_route[0], "cta": "前往处理", "level": "normal"})
            actions.append({"title": "保持过程指导周报打卡", "detail": f"本学年已获导师确认指导记录 {g_cnt or 0} 次，定期同步进展有助于答辩资格核验。", "route": "/student/guidance", "cta": "写周报", "level": "info"})
            actions.append({"title": "参考全校优秀毕设展馆", "detail": "浏览历届优秀毕业论文结构与推荐亮点，提升论文规范度。", "route": "/excellence-showcase", "cta": "看展馆", "level": "info"})
            summary = f"当前学年（{year}）毕业设计总体完成度 {proc.progress_percent if proc else 0}%，建议优先完成当前阶段核心材料并善用术语规范校验与模拟答辩。"
            return {"academic_year": year, "progress_percent": proc.progress_percent if proc else 0, "guidance_confirmed": g_cnt or 0}, actions, summary

        if role == "TEACHER":
            pending_sel = self.db.scalar(select(func.count(TopicSelection.id)).where(
                TopicSelection.teacher_id == user.profile_id, TopicSelection.status == "PENDING")) or 0
            pending_g = self.db.scalar(select(func.count(GuidanceRecord.id)).where(
                GuidanceRecord.teacher_id == user.profile_id, GuidanceRecord.status == "PENDING_FEEDBACK")) or 0
            pending_tc = self.db.scalar(select(func.count(TopicChangeRequest.id)).where(
                TopicChangeRequest.teacher_id == user.profile_id, TopicChangeRequest.status == "PENDING_TEACHER")) or 0
            pending_def = self.db.scalar(select(func.count(DefenseDeferralRequest.id)).where(
                DefenseDeferralRequest.teacher_id == user.profile_id, DefenseDeferralRequest.status == "PENDING_TEACHER")) or 0
            high_risk = self.db.scalar(select(func.count(GraduationProcess.id)).where(
                GraduationProcess.teacher_id == user.profile_id, GraduationProcess.risk_level == "HIGH")) or 0
            actions = []
            if pending_sel + pending_tc > 0:
                actions.append({"title": f"处理 {pending_sel + pending_tc} 项选题与换题审批", "detail": "及时审批有助于学生尽快进入任务书与开题阶段。", "route": "/teacher/selections", "cta": "去审批", "level": "high"})
            if pending_g > 0:
                actions.append({"title": f"批阅 {pending_g} 条待反馈过程周报", "detail": "可使用 AI 结合历史周报一键生成针对性指导意见。", "route": "/teacher/guidance", "cta": "去批阅", "level": "high"})
            if pending_def > 0:
                actions.append({"title": f"初审 {pending_def} 条缓答辩申请", "detail": "请在评阅工作台「缓答辩初审」页签核实后流转教务。", "route": "/teacher/review-workbench", "cta": "去初审", "level": "high"})
            if high_risk > 0:
                actions.append({"title": f"重点关注 {high_risk} 名严重滞后学生", "detail": "建议查看学情进度并及时约谈督促提交材料。", "route": "/teacher/students", "cta": "看进度", "level": "normal"})
            if len(actions) < 3:
                actions.append({"title": "检查任务书起草与下发进度", "detail": "支持按校标 9 阶段模板 AI 一键起草任务书并导出 Word。", "route": "/teacher/task-books", "cta": "任务书管理", "level": "info"})
            summary = f"当前名下共有 {pending_sel + pending_tc} 项选题/换题待审、{pending_g} 条周报待批阅、{high_risk} 名严重滞后学生，建议优先清理积压审批。"
            return {
                "academic_year": year, "pending_selections": pending_sel, "pending_guidance": pending_g,
                "pending_topic_changes": pending_tc, "pending_deferrals": pending_def, "high_risk_students": high_risk,
            }, actions[:3], summary

        # ADMIN
        total_cycles = self.db.scalar(select(func.count(GraduationCycle.id)).where(
            GraduationCycle.academic_year == year, GraduationCycle.status == "ACTIVE")) or 0
        high_risk = self.db.scalar(select(func.count(GraduationProcess.id)).join(
            GraduationCycle, GraduationCycle.id == GraduationProcess.cycle_id
        ).where(GraduationCycle.academic_year == year, GraduationProcess.risk_level == "HIGH")) or 0
        pending_tc = self.db.scalar(select(func.count(TopicChangeRequest.id)).where(
            TopicChangeRequest.status == "PENDING_ADMIN")) or 0
        pending_def = self.db.scalar(select(func.count(DefenseDeferralRequest.id)).where(
            DefenseDeferralRequest.status == "PENDING_ADMIN")) or 0
        pending_exc = self.db.scalar(select(func.count(ExcellenceNomination.id)).where(
            ExcellenceNomination.academic_year == year, ExcellenceNomination.status == "NOMINATED")) or 0
        actions = []
        if pending_def > 0:
            actions.append({"title": f"终审 {pending_def} 项缓答辩申请", "detail": "批准后系统将自动延期原席位并转入二辩候选池。", "route": "/admin/defense-schedule", "cta": "去终审", "level": "high"})
        if pending_tc > 0:
            actions.append({"title": f"终审 {pending_tc} 项中途换题申请", "detail": "终审通过将原子同步课题、任务书与各阶段记录。", "route": "/admin/selections", "cta": "去处理", "level": "high"})
        if pending_exc > 0:
            actions.append({"title": f"评审 {pending_exc} 篇优秀论文提名", "detail": "通过后将自动收录至全校历届优秀毕设展馆。", "route": "/admin/excellence", "cta": "去评选", "level": "normal"})
        actions.append({"title": "核查答辩资格红绿灯与排期", "detail": f"当前学年在籍流程 {total_cycles} 人，严重滞后 {high_risk} 人，建议统一排查红绿灯缺项并发布提醒公告。", "route": "/admin/defense-schedule", "cta": "资格审查", "level": "info"})
        summary = f"本学年（{year}）共 {total_cycles} 名学生在籍推进，当前严重滞后 {high_risk} 人，待教务终审换题 {pending_tc} 项、缓答辩 {pending_def} 项、推优提名 {pending_exc} 篇。"
        return {
            "academic_year": year, "active_cycles": total_cycles, "high_risk_students": high_risk,
            "pending_topic_changes": pending_tc, "pending_deferrals": pending_def, "pending_excellence": pending_exc,
        }, actions[:3], summary
