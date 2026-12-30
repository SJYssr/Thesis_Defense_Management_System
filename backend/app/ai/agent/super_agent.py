"""Super-Agent 编排器: 面向三角色的专家路由 + Agent-RAG 多步执行.

架构定位:
- 存储层: PostgreSQL(事务性业务状态 + 文档分块主存储) + RediSearch(HNSW 向量 KNN + TAG 隔离过滤)
- 编排层: Super-Agent(零延迟专家路由 + 按角色隔离的只读工具箱 + Agent-RAG 混合检索与引用核验)

角色权限边界(强制):
- STUDENT: 仅能访问本人论文/报告/源码知识库、答辩规范及个人进度/任务/答辩/归档/演练摘要;
- TEACHER: 仅能访问全局答辩规范及名下指导学生的学情、待审核与个人评委场次;
- ADMIN:   可访问全局答辩规范、全校毕设态势、滞后风险名单、答辩归档统计与 PostgreSQL+RediSearch 向量健康度。
"""
from __future__ import annotations

import logging
import time
from collections.abc import Generator
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.ai.agent.loop import AgentRunner
from app.ai.agent.tools import AgentContext, toolbox_for_role
from app.ai.agent.trace import agent_trace
from app.ai.llm.factory import LLMFactory
from app.ai.vector.store import vector_store
from app.core.config import settings
from app.core.permissions import CurrentUser

logger = logging.getLogger(__name__)


SPECIALISTS: dict[str, dict[str, str]] = {
    "agent_rag": {
        "id": "agent_rag",
        "label": "Agent-RAG 知识检索专家",
        "description": "基于 PostgreSQL + RediSearch 混合检索，执行多步追问、证据交叉核验与溯源引用。",
    },
    "workflow_ops": {
        "id": "workflow_ops",
        "label": "毕设流程与答辩专家",
        "description": "实时读取 PostgreSQL 毕设业务状态（选题/任务/审核/风险/答辩排期/归档与向量索引健康）。",
    },
    "defense_coach": {
        "id": "defense_coach",
        "label": "答辩准备与诊断顾问",
        "description": "结合评分细则、模拟答辩历史薄弱项与论文内容，给出针对性答辩备考与应答策略。",
    },
}

_QUICK_PROMPTS: dict[str, list[dict[str, str]]] = {
    "STUDENT": [
        {
            "label": "检查当前进度与待办",
            "query": "我目前的毕设处于哪个阶段？还有哪些待完成或即将截止的任务，导师最近有什么审核评语？",
        },
        {
            "label": "按论文梳理答辩重点",
            "query": "请检索我的论文与报告，梳理核心创新点、系统架构以及答辩评委最可能追问的 3 个问题。",
        },
        {
            "label": "结合模拟答辩查漏补缺",
            "query": "结合我最近的模拟答辩记录和学院评分标准，指出我目前最薄弱的环节及改进建议。",
        },
        {
            "label": "核对答辩安排与归档",
            "query": "我的正式答辩时间地点、成绩及归档材料准备情况如何？还需要注意哪些最新通知？",
        },
    ],
    "TEACHER": [
        {
            "label": "汇总今日待审核事项",
            "query": "帮我汇总当前所有待审核的选题、阶段报告、毕业材料以及待提交的正式答辩评分。",
        },
        {
            "label": "排查滞后与高风险学生",
            "query": "我指导的学生目前各阶段分布如何？有哪些严重滞后或高风险学生需要优先督促？",
        },
        {
            "label": "查看评委答辩场次",
            "query": "我被安排了哪些正式答辩场次？各自的时间、地点和待评阅学生情况是什么？",
        },
        {
            "label": "核查答辩规范与公告",
            "query": "结合学校答辩规范和最新系统公告，导师在答辩前和归档阶段需要重点审核哪些要求？",
        },
    ],
    "ADMIN": [
        {
            "label": "全校毕设进度总览",
            "query": "汇总当前学年全校毕设人数、选题率、各阶段分布以及严重滞后学生名单。",
        },
        {
            "label": "检查任务书与查重达标",
            "query": "查询当前学年全校任务书签收率、待审批自拟题目、未选题人数以及查重率超标学生名单。",
        },
        {
            "label": "答辩排期与盲审归档盘点",
            "query": "目前全校答辩场次、匿名盲审场次、缺少评委的场次及归档完成情况如何？",
        },
        {
            "label": "RediSearch 向量索引体检",
            "query": "检查当前 PostgreSQL 文档索引状态、待补建向量队列和 RediSearch 向量索引健康度。",
        },
        {
            "label": "答辩制度与最新公告",
            "query": "查询答辩规范要求和近期已发布公告，梳理接下来教务侧需要推进的关键节点。",
        },
    ],
}

_DEFENSE_COACH_KEYWORDS = (
    "评分", "细则", "扣分", "模拟答辩", "演练", "薄弱", "准备", "怎么答",
    "回答", "追问", "提纲", "ppt", "陈述", "备考", "面试", "评委",
)
_WORKFLOW_KEYWORDS = (
    "进度", "阶段", "滞后", "风险", "任务", "截止", "逾期", "审核", "评语",
    "打回", "驳回", "待办", "待审", "待评", "选题", "题目", "成绩", "分数",
    "答辩时间", "地点", "场次", "排期", "归档", "通知", "公告", "多少人",
    "总览", "统计", "名单", "学生", "缺评委", "任务书", "签收", "周报",
    "指导记录", "自拟", "调剂", "盲审", "重复率", "查重率", "超标",
)
_VECTOR_OPS_KEYWORDS = (
    "redis", "redisearch", "向量", "索引", "chunk", "分块", "投影", "补建",
    "健康", "同步", "hnsw", "knn", "rag",
)
_KNOWLEDGE_KEYWORDS = (
    "规范", "制度", "要求", "格式", "字数", "查重", "参考文献", "论文",
    "报告", "源码", "代码", "算法", "架构", "章节", "实验", "数据",
    "原理", "创新", "方法", "文献", "依据", "规定",
)


@dataclass(frozen=True)
class RouteDecision:
    primary: str
    primary_label: str
    collaborators: list[str]
    recommended_tools: list[str]
    reason: str
    specialist_note: str
    answer_note: str = ""


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(word in text for word in keywords)


def route_query(query: str, role: str = "STUDENT") -> RouteDecision:
    """零延迟确定性专家路由: 根据角色与问题语义选定主专家、协作专家与优先工具."""
    clean_role = str(role or "STUDENT").upper()
    lower = (query or "").strip().lower()

    has_coach = _contains_any(lower, _DEFENSE_COACH_KEYWORDS)
    has_workflow = _contains_any(lower, _WORKFLOW_KEYWORDS)
    has_changes = clean_role in ("TEACHER", "ADMIN") and _contains_any(lower, ("换题", "改题申请", "缓答辩", "推优", "优秀论文评选"))
    has_workflow = has_workflow or has_changes
    has_vector = _contains_any(lower, _VECTOR_OPS_KEYWORDS)
    has_knowledge = _contains_any(lower, _KNOWLEDGE_KEYWORDS)

    if clean_role == "ADMIN":
        if has_vector:
            primary = "workflow_ops"
            collaborators = ["agent_rag"]
            tools = ["get_vector_index_health", "get_cohort_overview", "search_regulations"]
            reason = "识别到 PostgreSQL + RediSearch 向量索引与运维体检诉求，由流程运维专家主责并协同检索规范。"
        elif has_knowledge and not has_workflow:
            primary = "agent_rag"
            collaborators = ["workflow_ops"]
            tools = ["search_regulations", "get_announcements"]
            reason = "识别到制度规范检索诉求，由 Agent-RAG 专家优先检索全局规范并结合系统公告作答。"
        else:
            primary = "workflow_ops"
            collaborators = ["agent_rag"] if (has_knowledge or has_coach) else []
            tools = [
                "get_cohort_overview",
                "get_overdue_risk_students",
                "get_task_book_status",
                "get_plagiarism_overview",
                "get_proposal_and_blind_overview",
                "get_excellence_and_changes_overview",
                "get_defense_archive_overview",
                "get_announcements",
            ]
            reason = "识别到教务全局态势/风险/答辩归档分析诉求，由流程专家读取 PostgreSQL 实时统计作答。"
        role_scope = "当前服务对象为教务管理员，请以全局统计、异常排查和可落地教务建议为主，严禁编造具体学生私密论文内容。"
    elif clean_role == "TEACHER":
        if has_knowledge and not has_workflow and not has_coach:
            primary = "agent_rag"
            collaborators = ["workflow_ops"]
            tools = ["search_regulations", "get_announcements"]
            reason = "识别到答辩规范/制度检索诉求，由 Agent-RAG 专家优先检索全局规范与公告。"
        elif has_coach and not has_workflow:
            primary = "defense_coach"
            collaborators = ["agent_rag", "workflow_ops"]
            tools = ["get_teacher_defense_sessions", "search_regulations", "get_guided_students_overview"]
            reason = "识别到答辩评阅与指导策略诉求，由答辩顾问协同流程与规范工具输出建议。"
        else:
            primary = "workflow_ops"
            collaborators = ["agent_rag"] if has_knowledge else []
            tools = [
                "get_teacher_pending_reviews",
                "get_guided_students_overview",
                "get_task_book_status",
                "get_plagiarism_overview",
                "get_proposal_and_blind_overview",
                "get_excellence_and_changes_overview",
                "get_teacher_defense_sessions",
                "get_student_brief",
            ]
            reason = "识别到导师指导学情/待审核/答辩场次诉求，由流程专家查询名下指导学生数据作答。"
        role_scope = "当前服务对象为指导教师，所有学情结论必须基于本教师名下工具返回数据，禁止猜测未返回的学生信息。"
    else:
        if has_coach and not (has_workflow and not has_knowledge):
            primary = "defense_coach"
            collaborators = ["agent_rag", "workflow_ops"]
            tools = ["get_my_practice_summary", "get_rubric", "search_knowledge", "get_my_defense"]
            reason = "识别到模拟答辩诊断、评分标准或备考追问诉求，由答辩准备顾问协同 Agent-RAG 制定改进建议。"
        elif has_workflow and not has_knowledge:
            primary = "workflow_ops"
            collaborators = ["agent_rag"] if has_coach else []
            tools = [
                "get_my_progress",
                "get_my_tasks",
                "get_task_book_status",
                "get_guidance_records",
                "get_plagiarism_overview",
                "get_my_stage_status",
                "get_my_defense",
                "get_my_archive",
                "get_announcements",
            ]
            reason = "识别到个人进度/任务/审核/答辩/归档查询诉求，由流程专家直接查询本人 PostgreSQL 实时记录。"
        else:
            primary = "agent_rag"
            collaborators = ["workflow_ops"] if (has_workflow or has_coach) else []
            tools = ["search_knowledge", "search_regulations", "get_my_topic", "get_my_progress"]
            reason = "识别到论文/报告/源码/答辩规范知识检索诉求，由 Agent-RAG 专家通过 RediSearch 混合检索并核验引用。"
        role_scope = "当前服务对象为学生本人，涉及论文/报告/规范内容时必须标注 [n] 来源编号，不得编造不存在的出处。"

    if has_changes and "get_excellence_and_changes_overview" in tools:
        tools.remove("get_excellence_and_changes_overview")
        tools.insert(0, "get_excellence_and_changes_overview")
    spec = SPECIALISTS[primary]
    collab_labels = "、".join(SPECIALISTS[c]["label"] for c in collaborators) or "无"
    specialist_note = (
        f"当前激活专家: {spec['label']}（协同专家: {collab_labels}）。\n"
        f"路由依据: {reason}\n"
        f"优先考虑工具: {', '.join(tools)}（如已有充分证据可直接回答，不要重复无意义调用）。\n"
        f"角色要求: {role_scope}"
    )
    answer_note = (
        f"当前激活专家: {spec['label']}（协同专家: {collab_labels}）。\n"
        f"角色要求: {role_scope}\n"
        "表达要求: 面向用户使用自然、专业的全中文回复，可用加粗和表格突出重点；"
        "严禁提及任何内部工具名（英文函数名或下划线名称）及英文状态/阶段/风险枚举代码。"
    )
    return RouteDecision(
        primary=primary,
        primary_label=spec["label"],
        collaborators=collaborators,
        recommended_tools=tools,
        reason=reason,
        specialist_note=specialist_note,
        answer_note=answer_note,
    )


class SuperAgentOrchestrator:
    """统一三角色 Super-Agent + Agent-RAG 编排入口."""

    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def _vector_engine_summary() -> dict:
        try:
            return vector_store.index_stats()
        except Exception as exc:  # noqa: BLE001 — 探测失败不阻断能力列表
            logger.warning("读取 RediSearch 指标失败: %s", exc)
            return {"mode": "postgresql", "ready": False, "num_docs": 0}

    def capabilities(self, role: str) -> dict:
        clean_role = str(role or "STUDENT").upper()
        toolbox = toolbox_for_role(clean_role)
        return {
            "role": clean_role,
            "architecture": {
                "storage": "PostgreSQL + RediSearch",
                "orchestration": "Super-Agent + Agent-RAG",
                "retrieval": "RediSearch HNSW KNN + BM25 + RRF",
            },
            "specialists": list(SPECIALISTS.values()),
            "tools": toolbox.describe(),
            "keyword_search": settings.bm25_enabled,
            "vector_engine": self._vector_engine_summary(),
            "quick_prompts": _QUICK_PROMPTS.get(clean_role, _QUICK_PROMPTS["STUDENT"]),
            "max_steps": int(getattr(settings, "agent_max_steps", 4) or 4),
        }

    def _build_context(self, user: CurrentUser, *, scene: str, history: list[dict] | None) -> AgentContext:
        role = str(getattr(user, "role", "STUDENT") or "STUDENT").upper()
        if role == "STUDENT":
            return AgentContext(
                student_id=user.profile_id,
                user_id=user.id,
                scene=scene,
                history=history,
                role="STUDENT",
            )
        if role == "TEACHER":
            return AgentContext(
                teacher_id=user.profile_id,
                user_id=user.id,
                scene=scene,
                history=history,
                role="TEACHER",
            )
        if role == "ADMIN":
            return AgentContext(
                user_id=user.id,
                scene=scene,
                history=history,
                role="ADMIN",
            )
        raise RuntimeError(f"不支持的 Super-Agent 角色: {role}")

    def stream(self, query: str, *, user: CurrentUser,
               history: list[dict] | None = None, scene: str = "QA",
               page_context: dict | None = None, show_route: bool = True) -> Generator[dict, None, None]:
        """三角色共用问答路径。输出顺序为进度、核对依据、完整结论、结束。"""
        from app.ai.inference import internal_history, outside_reference, requests_external_retrieval
        from app.ai.rag.evidence import asks_for_standard, personal_questions
        from app.ai.rag.grounding import check_answer, confirm_documents, invalid_references
        from app.ai.rag.question import analyze_query
        from app.ai.rag.rag_service import RAGService
        from app.shared.terminology import terminology_prompt_clause

        role = user.role.upper()
        student_id = user.profile_id if role == "STUDENT" else None
        route = route_query(query, role)
        toolbox = toolbox_for_role(role)
        rag = RAGService(self.db)
        started = time.monotonic()
        model_name, status, text = "internal", "FAILED", ""
        forced = ""
        degraded = False
        skip_usage = False
        runner = llm = None
        citations = {"sources": [], "invalid": []}
        try:
            history = internal_history(history)
            ctx = self._build_context(user, scene=scene, history=history)
            external = requests_external_retrieval(query)
            if not (external or asks_for_standard(query) or (student_id and personal_questions(query))):
                try:
                    llm = LLMFactory.get()
                    model_name = llm.name
                except Exception:
                    logger.warning("对话模型未就绪，尝试使用校内证据")
            details = toolbox.describe()
            meta = {
                "provider": model_name, "agent": True, "super_agent": True, "role": role, "grounding": True,
                "specialist": route.primary, "specialist_label": route.primary_label,
                "collaborators": route.collaborators, "recommended_tools": route.recommended_tools,
                "tools": [item["name"] for item in details], "tool_details": details, "sources": [],
                "max_steps": int(getattr(settings, "agent_max_steps", 4) or 4), "scene": scene,
                "analysis": analyze_query(query).public(),
            }
            if show_route and not external:
                meta["vector_engine"] = self._vector_engine_summary()
            yield {"event": "meta", "data": meta}
            if show_route and not external:
                yield {"event": "step", "data": {
                    "index": 0, "kind": "route", "thought": "正在确定可用的校内资料",
                    "tool": None, "args": {}, "observation": None, "elapsed_ms": 0,
                    "specialist": route.primary, "specialist_label": route.primary_label,
                }}

            ctx_note = ""
            if isinstance(page_context, dict):
                parts = []
                for k, lbl in (("title", "所在页面"), ("path", "页面路径"), ("stage", "当前阶段"), ("entity_label", "当前对象")):
                    val = str(page_context.get(k) or "").strip()[:120]
                    if val and not outside_reference(val) and not requests_external_retrieval(val):
                        parts.append(f"{lbl}={val}")
                if parts:
                    ctx_note = "\n页面信息仅作语境参考，不作为证据。" + "，".join(parts)

            runner = AgentRunner(self.db, ctx, toolbox=toolbox, llm=llm,
                                 specialist_note=route.specialist_note + ctx_note,
                                 answer_note=route.answer_note + ctx_note + "\n" + terminology_prompt_clause())
            try:
                for event in runner.run(query, history):
                    if event["event"] == "step":
                        yield event
                draft = runner.answer_text
            except Exception:
                # 上游可能在最后一个片段才报告引用、工具调用或传输失败。
                # 本次草稿整体作废。已有工具证据仍可用于展示逐字原文。
                draft = ""
                degraded = True
                forced = "生成中断，已转为核对原文"
                logger.warning("多步回答中断，角色 %s", role)
                if not runner.sources and role == "STUDENT":
                    skip_usage = True
                    yield {"event": "step", "data": {"index": runner.step_count + 1, "kind": "fallback",
                                                     "thought": "正在改用单轮校内检索"}}
                    for event in rag.answer_stream(query, student_id, history, user_id=user.id, scene=scene):
                        if event["event"] == "meta":
                            continue
                        if event["event"] == "done":
                            status = "FAILED" if event["data"]["status"] == "FAILED" else "DEGRADED"
                            continue
                        if event["event"] == "citations":
                            citations = event["data"]
                        if event["event"] == "delta":
                            text += event["data"]
                        yield event
                elif (role in ("TEACHER", "ADMIN") and not runner.tool_calls and not runner.sources
                      and "search_regulations" in toolbox.names() and not asks_for_standard(query)
                      and _contains_any(query, ("规范", "制度", "规定", "参考资料", "材料要求", "答辩要求"))):
                    # 非学生端不借用学生问答路径。只按当前角色的公共资料权限给出原句。
                    from app.ai.rag.evidence import append_sources

                    yield {"event": "step", "data": {"index": runner.step_count + 1, "kind": "fallback",
                                                     "thought": "正在查找校内公共资料原文"}}
                    runner.step_count += 1
                    runner.tool_calls.append("search_regulations")
                    records = toolbox.execute("search_regulations", self.db, ctx, {"query": query})
                    if isinstance(records, list):
                        append_sources(runner.sources, records)

            if not skip_usage:
                yield {"event": "step", "data": {"index": runner.step_count + 1, "kind": "verify",
                                                 "thought": "正在逐句核对原文与数据"}}
                invalid = invalid_references(draft, len(runner.sources))
                # 旧开关只控制是否允许一次纠正请求。校验本身不可关闭。
                retry = bool(settings.agent_citation_check and invalid and runner.sources and llm)
                if retry:
                    draft = rag._regenerate_for_citations(query, runner, invalid, history)
                checked = check_answer(query, draft, runner.sources, llm=llm, regenerated=retry)
                checked = confirm_documents(self.db, student_id, checked)
                text, citations = checked.text, checked.citations
                forced = forced or runner.forced
                degraded = bool(degraded or forced or citations["invalid"] or citations["rejected"])
                status = "DEGRADED" if degraded else "SUCCESS"
                yield from checked.events()
        except GeneratorExit:
            status = "CANCELLED"
            raise
        except Exception:
            status, degraded = "FAILED", True
            logger.exception("校内问答失败，角色 %s", role)
            yield {"event": "error", "data": {"message": "本次查询未能完成核对，请稍后重试"}}
        finally:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            steps = runner.step_count if runner else 0
            if not skip_usage:
                rag._write_usage_log(user_id=user.id, scene=scene, model=model_name, input_tokens=len(query or ""),
                                     output_tokens=len(text), latency_ms=elapsed_ms, status=status)
            try:
                agent_trace.record(query=query, student_id=student_id, steps=steps, elapsed_ms=elapsed_ms,
                                   tool_calls=list(runner.tool_calls) if runner else [], status=status, degraded=degraded,
                                   forced=forced, sources=len(citations["sources"]), role=role, specialist=route.primary,
                                   user_id=user.id)
            except Exception:
                logger.exception("助手轨迹记录失败")
        yield {"event": "done", "data": {
            "length": len(text), "status": status, "agent": True, "super_agent": True, "role": role,
            "specialist": route.primary, "degraded": degraded, "steps": steps, "forced": forced,
            "sources": len(citations["sources"]), "invalid_citations": citations["invalid"],
        }}
