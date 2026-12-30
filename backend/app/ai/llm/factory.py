"""LLM 实现选择: OpenAI 兼容云端 / 本地 ollama / 显式测试替身(P11).

不静默降级: 没有绑定真实供应商时抛 AIServiceUnavailable(code=50301), 而不是悄悄返回
MockLLM 继续输出模板文本 —— 假模型必须让 /health 与前台一眼看见。

配置来源只有数据库: 管理员在 系统设置 → AI 服务 里添加"供应商"(Base URL + Key) 并把它
绑定到"会话模型"能力位, 保存即生效。环境变量只剩 AI_TEST_MODE 一个测试替身开关,
Base URL / Key / 模型名一律不从 .env 读(见 app/ai/runtime_config.py)。

- ollama : 本地或远端 ollama 的 OpenAI 兼容端点({base}/v1), 不校验 Key
- openai : 任意 OpenAI 兼容云端(DeepSeek/智谱/百炼/Moonshot/OpenAI/自建), 必须有 API Key
- mock   : AI_TEST_MODE=mock 时的离线替身, 不是真实模型
"""
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Generator

from app.ai.inference import INFERENCE_ONLY, check_inference_response, validate_chat_model
from app.ai.net import open_url, openai_http_client, provider_errors
from app.ai.providers import openai_base_url
from app.ai.runtime_config import resolve_ai_config
from app.core.exceptions import BusinessException

logger = logging.getLogger("app.ai.llm")

# 统一话术: 消息必须能直接指向修复动作(去绑定供应商), 前端原样透出
UNAVAILABLE_MESSAGE = "未绑定可用的模型供应商: 请在 系统设置 → AI 服务 里添加供应商并把「会话模型」绑定到它"
AI_DISABLED_MESSAGE = "AI 功能已在系统设置中关闭(ai_defense_enabled=false): 如需启用请在 系统设置 → AI 服务 中打开"

# 本地 ollama 的预设地址: 与 ai_provider 预设一致, 只是"没有绑定 ollama 供应商时的展示兜底"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"


class AIServiceUnavailable(BusinessException):
    """没有可用的模型来源(而不是降级成 Mock): code 50301 -> HTTP 503."""

    code = 50301
    message = UNAVAILABLE_MESSAGE


def default_ollama_base_url() -> str:
    """本地 ollama 地址: 优先取已绑定的 ollama 供应商 Base URL, 否则用预设默认值.

    地址属于供应商记录(数据库), 不是环境变量: 用户在界面上改了 ollama 的 Base URL,
    这里的探测目标会立刻跟着变。
    """
    try:
        cfg = resolve_ai_config()
        for slot in (cfg.chat, cfg.embedding_slot, cfg.rerank_slot):
            if (slot.kind or "").strip().lower() == "ollama" and slot.base_url:
                base = slot.base_url.rstrip("/")
                return base[:-3] if base.endswith("/v1") else base
    except Exception as exc:  # noqa: BLE001 — 探测兜底不允许把配置读取异常抛出去
        logger.debug("解析 ollama 地址失败, 退回默认值: %s", exc)
    return DEFAULT_OLLAMA_BASE_URL


class OllamaProbe:
    """ollama 可达性探测: GET {base}/api/tags, 带 TTL 缓存的线程安全快照.

    探测失败只返回 reachable=False(连 detail), 绝不把网络异常抛给调用方 —— 异常路径由
    LLMFactory/EmbeddingFactory 统一翻译成 AIServiceUnavailable。tests 里替换 _fetch
    即可完全离线地验证 TTL 行为。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cached_at = 0.0
        self._result: dict = self._empty("尚未探测")

    @staticmethod
    def _empty(detail: str) -> dict:
        return {"reachable": False, "models": None, "latency_ms": None, "detail": detail}

    def invalidate(self) -> None:
        with self._lock:
            self._cached_at = 0.0
            self._result = self._empty("缓存已失效")

    def snapshot(self, force: bool = False, base_url: str | None = None) -> dict:
        """返回 {reachable, models, latency_ms, detail}; TTL 内复用上次结果."""
        from app.core.config import settings

        ttl = max(0.0, float(settings.ollama_probe_ttl))
        with self._lock:  # 持锁探测: 并发调用只打一次 /api/tags
            fresh = self._cached_at > 0 and (time.monotonic() - self._cached_at) < ttl
            if fresh and not force:
                return dict(self._result)
            try:
                result = self._fetch(base_url or default_ollama_base_url(),
                                     float(settings.ollama_probe_timeout))
            except Exception as exc:  # noqa: BLE001 — 探测永远不把异常抛给调用方
                result = self._empty(f"探测异常: {type(exc).__name__}: {exc}")
            self._cached_at = time.monotonic()
            self._result = result
            return dict(result)

    @staticmethod
    def _fetch(base_url: str, timeout: float) -> dict:
        url = base_url.rstrip("/") + "/api/tags"
        started = time.monotonic()
        try:
            # 回环地址必须绕系统代理: 否则 127.0.0.1:11434 被代理转发成 502, 本地 ollama 被误判为不可达
            with open_url(url, timeout=max(0.1, timeout)) as resp:  # noqa: S310 — 地址来自配置
                payload = json.loads((resp.read() or b"{}").decode("utf-8", "replace") or "{}")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {
                "reachable": False, "models": None,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "detail": f"无法连接 {url}: {type(exc).__name__}: {exc}",
            }
        models = []
        for item in payload.get("models") or []:
            name = str(item.get("name") or item.get("model") or "").strip()
            if name:
                models.append(name)
        return {
            "reachable": True, "models": models,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "detail": f"{url} 可达, 已安装 {len(models)} 个模型",
        }


_ollama_probe = OllamaProbe()


def probe_ollama(force: bool = False) -> dict:
    """ollama 探测快照(TTL 缓存): 供 LLM/Embedding 工厂与 ai/health 共用同一份事实."""
    try:
        return _ollama_probe.snapshot(force=force)
    except Exception as exc:  # noqa: BLE001 — 探测失败只体现为 reachable=False
        logger.warning("ollama 探测失败: %s", exc)
        return {"reachable": False, "models": None, "latency_ms": None,
                "detail": f"探测异常: {type(exc).__name__}: {exc}"}


def ollama_available() -> bool:
    return bool(probe_ollama().get("reachable"))


def reset_ollama_probe_cache() -> None:
    """清空探测缓存(配置变更/测试用)."""
    _ollama_probe.invalidate()


def ollama_model_present(models: list[str] | None, target: str) -> bool:
    """ollama 模型清单里是否有目标模型(models=None 表示清单未知, 不据此判缺失)."""
    if models is None or not (target or "").strip():
        return True
    target = target.strip()
    base = target.split(":")[0]
    return any(m == target or m == f"{target}:latest" or m.split(":")[0] == base for m in models)


class BaseLLMService(ABC):
    name = "base"

    @abstractmethod
    def complete(self, system: str, user: str, temperature: float = 0.3) -> str:
        """同步补全."""

    @abstractmethod
    def stream(self, system: str, user: str, history: list[dict] | None = None, temperature: float = 0.5) -> Generator[str, None, None]:
        """流式补全, 逐段 yield 文本."""

    def live_complete(self, system: str, user: str) -> str:
        """Override for providers with a live examiner transport; never use the slow bulk path."""
        return "{}"

    def structured(self, system: str, user: str, temperature: float = 0.1) -> dict:
        """要求 JSON 结构化输出: 优先用模型 JSON 模式, 失败则正则提取."""
        raw = self.complete(system, user, temperature)
        return extract_json(raw)


def extract_json(text: str) -> dict:
    """从 LLM 输出中稳健提取 JSON 对象(容忍 markdown 代码块/前后缀文本)."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass
    raise ValueError(f"无法解析 LLM JSON 输出: {text[:200]}")


class OpenAICompatibleLLM(BaseLLMService):
    """OpenAI 兼容 Chat Completions: 通过 base_url 适配各家模型."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 120.0):
        from openai import OpenAI

        validate_chat_model(model)
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout,
                             http_client=openai_http_client(base_url))
        self.base_url = base_url
        self.model = model
        self.name = f"openai:{model}"

    @staticmethod
    def _messages(system: str, user: str, history: list[dict] | None = None):
        messages = [{"role": "system", "content": system.rstrip() + "\n\n" + INFERENCE_ONLY}]
        for h in (history or [])[-10:]:
            if (isinstance(h, dict) and h.get("role") in ("user", "assistant")
                    and isinstance(h.get("content"), str) and h["content"].strip()):
                messages.append({"role": h["role"], "content": h["content"][:4000]})
        messages.append({"role": "user", "content": user})
        return messages

    def complete(self, system: str, user: str, temperature: float = 0.3) -> str:
        with provider_errors("对话模型"):
            resp = self.client.chat.completions.create(
                model=self.model, messages=self._messages(system, user), temperature=temperature,
            )
            check_inference_response(resp, resp.choices[0], resp.choices[0].message)
            return resp.choices[0].message.content or ""

    def live_complete(self, system: str, user: str) -> str:
        # Do not retry on the conversational path. Slow/invalid output uses an oral fallback.
        with provider_errors("答辩提问"):
            response = self.client.with_options(timeout=3.0, max_retries=0).chat.completions.create(
                model=self.model, messages=self._messages(system, user), temperature=0.2, max_tokens=180,
            )
            check_inference_response(response, response.choices[0], response.choices[0].message)
            return response.choices[0].message.content or ""

    def stream(self, system: str, user: str, history: list[dict] | None = None, temperature: float = 0.5):
        with provider_errors("对话模型"):
            resp = self.client.chat.completions.create(
                model=self.model, messages=self._messages(system, user, history),
                temperature=temperature, stream=True,
            )
            try:
                for chunk in resp:
                    check_inference_response(chunk)
                    if chunk.choices:
                        check_inference_response(chunk.choices[0], chunk.choices[0].delta)
                        if chunk.choices[0].delta.content:
                            yield chunk.choices[0].delta.content
            finally:
                if hasattr(resp, "close"):
                    resp.close()


class OllamaLLM(OpenAICompatibleLLM):
    """本地 ollama 的 OpenAI 兼容端点({base}/v1): 复用云端实现, 只换 base_url/key/model.

    base_url 与模型名都由调用方从"生效配置"(供应商行 + 绑定键)传入, 这里不读环境变量。
    ollama 的 /v1 同时提供 chat/completions 与 embeddings, 因此不需要独立协议实现;
    真正决定"能不能用"的是模型是否已 pull, 由 ai/health 单独判定并展示。
    """

    def __init__(self, model: str, base_url: str, timeout: float | None = None):
        from app.core.config import settings

        resolved = (model or "").strip()
        base = (base_url or "").strip()
        if not base:
            raise AIServiceUnavailable(
                "ollama 供应商缺少 Base URL: 请在 系统设置 → AI 服务 里补全后重试"
            )
        super().__init__(
            openai_base_url(base),
            "ollama",  # ollama 不校验 key, 但 OpenAI SDK 要求非空
            resolved,
            timeout=float(timeout if timeout is not None else settings.llm_timeout),
        )
        self.name = f"ollama:{resolved}"


class MockLLM(BaseLLMService):
    """离线 Mock: 无 API Key 时保证整条链路可演示. 基于 prompt 内嵌的 JSON 上下文生成模板化输出."""

    name = "mock"

    def complete(self, system: str, user: str, temperature: float = 0.3) -> str:
        return self._render(system, user)

    def stream(self, system: str, user: str, history: list[dict] | None = None, temperature: float = 0.5):
        text = self._render(system, user)
        for i in range(0, len(text), 12):
            yield text[i:i + 12]
            time.sleep(0.02)

    def _render(self, system: str, user: str) -> str:
        # 本地验收替身也通过角色工具实际取数。不得从测试样例或历史消息拼造业务事实。
        if "「规划器」" in system:
            if "【预算】已用步数 0/" not in user:
                return '{"action":"answer"}'
            question = user.partition("【学生问题】")[2].split("\n", 1)[0]
            if "search_knowledge" in system:
                tool = "get_my_progress" if re.search(r"进度|我.*毕业|下一步", question) else "search_knowledge"
            elif "get_teacher_pending_reviews" in system:
                tool = "get_teacher_pending_reviews"
            elif "get_cohort_overview" in system:
                tool = "get_cohort_overview"
            else:
                tool = "search_regulations"
            args = {"query": question} if tool.startswith("search_") else {}
            return json.dumps({"action": "tool", "tool": tool, "args": args}, ensure_ascii=False)
        if "「充分性自检器」" in system:
            return '{"enough":true}'
        if "每行一个完整事实" in user:
            from app.ai.rag.question import analyze_query

            question = user.partition("【用户问题】")[2].split("\n", 1)[0]
            keys = analyze_query(question).keywords
            quotes = []
            for no, label, body in re.findall(r"^\[(\d+)\] ([^\n]+)\n(.+?)(?=\n\n|\Z)", user.split("【用户问题】")[0], re.M | re.S):
                for line in re.split(r"(?<=[。！？；])|\n", body):
                    score = sum(len(k) for k in keys if k in line.lower())
                    if line.strip() and score:
                        quotes.append((score, f"{line.strip().rstrip('。')}[{no}]。"))
            return max(quotes, key=lambda item: item[0])[1] if quotes else "无法确认"
        ctx = self._extract_context(user)

        topic = ctx.get("topic_title") or ctx.get("topic") or ctx.get("学生毕业设计题目") or "本毕业设计"
        chunks = ctx.get("chunks") or ctx.get("reference_chunks") or []
        answer = ctx.get("学生回答") or ctx.get("student_answer") or ctx.get("answer") or ""

        # 场景识别依据 System Prompt 中的 JSON schema 关键词, 分支条件互斥且顺序敏感
        if "为给定问题选择" in system:
            return json.dumps({"rubric": [{"expectation": c["excerpt"][:50].strip(),
                                           "source_ids": [c["chunk_id"]]} for c in chunks[:1]]}, ensure_ascii=False)

        if "accuracy" in system:  # 回答评价
            length = len(answer)
            base = max(60, min(90, 55 + length // 8))
            deferred = "口试结束后的评分" in system
            rubric = ctx.get("rubric", [])
            return json.dumps({
                "accuracy": int(base * 0.35), "logic": int(base * 0.25),
                "clarity": int(base * 0.2), "depth": int(max(50, base - 12) * 0.2),
                "assessment": [{"id": p["id"], "verdict": "partial", "answer_quote": answer[:40],
                                "reason": "请对照本题原文进一步说明回答的依据。"} for p in rubric],
                "rubric": rubric,
                "follow_up_rubric": [{"expectation": c["excerpt"][:50], "source_ids": [c["chunk_id"]]}
                                     for c in chunks[:1]],
                "feedback": f"练习反馈：你的回答提到“{answer[:48]}”。请用材料中具体的实现或测试结果支撑这个说法。",
                "source_ids": [c["chunk_id"] for c in chunks[:1] if "chunk_id" in c],
                "follow_up_needed": not deferred and length < 120,
                "follow_up_question": f"你刚才提到“{answer[:48]}”，材料中的哪处实现或测试能验证这个说法？" if length < 120 else None,
            }, ensure_ascii=False)

        if "dimension_scores" in system:  # 答辩报告
            turns = ctx.get("turns") or []
            avg = ctx.get("overall_score", 0)
            summary = f"本次模拟练习完成 {len(turns)} 轮问答，逐轮练习评分的平均分为 {avg}。"
            if ctx.get("score_basis") == "main_questions":
                main = sum(not t.get("is_follow_up") for t in turns)
                summary = f"本次完成 {main} 道主问题、{len(turns) - main} 次追问，主问题平均分为 {avg}。"
            strongest = max(turns, key=lambda t: t["total_score"], default={})
            weakest = min(turns, key=lambda t: t["total_score"], default={})
            sources = weakest.get("sources") or []
            section = "、".join(s.get("section") or s.get("document_name", "") for s in sources)
            dimensions = {}
            for label, field, limit in (("知识准确性", "accuracy", 35), ("逻辑完整性", "logic", 25),
                                        ("表达清晰度", "clarity", 20), ("技术深度", "depth", 20)):
                observed = [t["scores"][field] for t in turns if (t.get("scores") or {}).get(field) is not None]
                if observed:
                    dimensions[label] = round(100 * sum(observed) / (limit * len(observed)))
            return json.dumps({
                "overall_score": avg,
                "dimension_scores": dimensions,
                "summary": summary,
                "strengths": [f"第{strongest.get('turn_no')}轮回答获得 {strongest.get('total_score')} 分。"],
                "weaknesses": [weakest.get("feedback", "")],
                "risky_questions": [weakest.get("question", "")],
                "suggestions": [f"重读{section or '本轮引用材料'}，用一处材料依据重新回答第{weakest.get('turn_no')}轮的问题。"],
            }, ensure_ascii=False)

        if "questions" in system and "问题库" in system:  # 问题生成
            angles = [
                ("BASIC", "这部分解决了什么问题"), ("DESIGN", "该设计依赖什么前提"),
                ("IMPLEMENTATION", "数据从哪里进入、如何处理"), ("TEST", "你如何验证该行为"),
                ("TECHNOLOGY", "为何采用这种实现"), ("LIMITATION", "何种输入会暴露它的局限"),
                ("EXTENSION", "如果需求变化，哪部分必须先改"), ("INNOVATION", "相对基线改进在哪里"),
                ("BASIC", "如何判断这项需求已经满足"), ("DESIGN", "这一部分与其他模块如何交互"),
                ("TEST", "哪一个反例最值得加入测试"), ("IMPLEMENTATION", "实现中最重要的约束是什么"),
                ("TECHNOLOGY", "替代方案会带来什么代价"), ("LIMITATION", "现有证据还不能说明什么"),
                ("TEST", "若实验结果与预期不同，如何排查"), ("DESIGN", "它在整个流程中承担什么职责"),
                ("BASIC", "你会用哪个具体场景说明它的作用"), ("EXTENSION", "怎样逐步扩大适用范围"),
                ("IMPLEMENTATION", "如何确保错误能够被发现"), ("TECHNOLOGY", "哪些条件会改变技术选择"),
                ("INNOVATION", "比较方案时应用什么指标"), ("LIMITATION", "优先改进的细节是什么"),
            ]
            questions = []
            for i, (kind, angle) in enumerate(angles[:ctx.get("question_count", 22)]):
                if not chunks:
                    break
                chunk = chunks[i % len(chunks)]

                quote = chunk.get("excerpt", "")[:40].strip()
                questions.append({"question": f"在你的项目里，{angle}？",
                                  "question_type": kind, "difficulty": "MEDIUM",
                                  "source_ids": [chunk.get("chunk_id")], "reference": quote,
                                  "rubric": [{"expectation": quote, "source_ids": [chunk.get("chunk_id")]}]})
            return json.dumps({"questions": questions[:22]}, ensure_ascii=False)

        if "follow_up_question" in system and "追问" in system:
            return json.dumps({
                "follow_up_question": f"针对你的回答: 在「{topic}」中为什么采用该方案而不是常见替代方案?",
                "follow_up_needed": False,
            }, ensure_ascii=False)

        if "speaker_notes" in system or "PPT" in system:
            return json.dumps({
                "title": f"{topic} 毕业设计答辩",
                "pages": [
                    {"page": 1, "title": "封面", "goal": "呈现题目与个人信息, 建立第一印象", "key_points": [topic, "姓名 / 指导教师 / 日期"], "speaker_notes": "开场自我介绍", "recommended_visual": "校徽+标题"},
                    {"page": 2, "title": "研究背景与意义", "goal": "说明选题来源与研究价值", "key_points": ["行业现状与痛点", "研究价值"], "speaker_notes": "用1-2个例子说明痛点", "recommended_visual": "背景图"},
                    {"page": 3, "title": "系统总体架构", "goal": "讲清系统分层与组件职责", "key_points": ["前端 Vue3", "后端 FastAPI", "PostgreSQL + Redis"], "speaker_notes": "按调用链讲一遍", "recommended_visual": "架构图"},
                    {"page": 4, "title": "核心功能实现", "goal": "展示核心业务流程的技术方案", "key_points": ["毕业流程状态机", "审核工作流", "进度跟踪"], "speaker_notes": "重点讲状态机设计", "recommended_visual": "流程图"},
                    {"page": 5, "title": "RAG 智能能力", "goal": "解释RAG链路如何服务答辩场景", "key_points": ["文档解析与分块", "向量检索", "AI模拟答辩"], "speaker_notes": "结合检索流程图讲解", "recommended_visual": "RAG流程图"},
                    {"page": 6, "title": "系统测试", "goal": "用数据证明功能与检索质量达标", "key_points": ["功能测试", "检索质量测试"], "speaker_notes": "给出关键指标", "recommended_visual": "表格"},
                    {"page": 7, "title": "总结与展望", "goal": "收束工作并指出改进方向", "key_points": ["完成工作", "不足与改进"], "speaker_notes": "致谢", "recommended_visual": "简洁文字"},
                ],
            }, ensure_ascii=False)

        if "recommended_reminder" in system:
            return json.dumps({
                "summary": ctx.get("teacher_step") or "请先核对学生当前进度。",
                "problems": [], "suggestions": ["结合当前阶段与最近的指导记录核对计划执行情况。"],
                "recommended_reminder": ctx.get("reminder_goal", "") if ctx.get("can_remind") else "",
                "evidence": [],
            }, ensure_ascii=False)

        if "standalone_query" in system:
            return json.dumps({"standalone_query": ctx.get("question") or user[:80]}, ensure_ascii=False)

        # 通用 RAG 回答
        ref = ""
        if chunks:
            ref = "\n\n".join(f"- {c.get('content', '')[:100]}" for c in chunks[:3])
        material = ctx.get("materials") or ctx.get("检索上下文") or ""
        return (f"基于检索到的资料, 对问题回答如下:\n\n"
                f"{ref or (str(material)[:400] if material else '') or '当前知识库中未找到直接相关内容, 建议补充材料后重试。'}\n\n"
                "（离线演示模式。使用真实模型需在「系统设置 → AI 服务」绑定会话和向量模型，并关闭测试模式。）")

    @staticmethod
    def _extract_context(user: str) -> dict:
        """从 prompt 的【标签】段落或内嵌 JSON 中提取上下文."""
        if user.startswith("{"):
            try:
                fields = json.loads(user)
                if isinstance(fields, dict):
                    return fields
            except ValueError:
                pass
        ctx: dict = {}
        for label in ("学生毕业设计题目", "答辩问题", "学生回答", "学生问题", "之前问答概要",
                      "规则引擎结果", "学生材料文本", "论文材料节选", "模拟答辩表现摘要", "历史对话"):
            m = re.search(rf"【{label}】\s*(.+?)(?=【|$)", user, re.DOTALL)
            if m:
                text = m.group(1).strip()
                if text.startswith("{"):
                    try:
                        ctx[label] = json.loads(text)
                        continue
                    except json.JSONDecodeError:
                        pass
                ctx[label] = text[:400]
        m = re.search(r"【上下文】\s*(\{.*?\})(?:\s*【|$)", user, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(1))
                ctx.update(data)
            except json.JSONDecodeError:
                pass
        # 检索上下文中的 chunk 内容供引用
        chunks = re.findall(r"\[\d+\][^\n]*\n(.{10,200})", user)
        if chunks:
            ctx.setdefault("chunks", [{"content": c.strip()} for c in chunks[:5]])
        return ctx


class LLMFactory:
    _instance: BaseLLMService | None = None
    _instance_model: str | None = None
    _instance_key: tuple | None = None  # (来源, 模型): 变了就重建, 防止把旧来源的客户端复用成新来源
    _lock = threading.Lock()

    @classmethod
    def _cached(cls, key: tuple, build) -> BaseLLMService:
        """按 (来源, 模型) 缓存实例; 来源或模型变了就重建, 不跨来源复用旧客户端."""
        with cls._lock:
            if cls._instance is None or cls._instance_key != key:
                cls._instance = build()
                cls._instance_key = key
                cls._instance_model = key[1]
            return cls._instance

    @staticmethod
    def _require_key(key: str) -> str:
        """云端供应商必须有 key: 缺 key 属于配置错误, 必须显式失败而不是降级替身."""
        if not (key or "").strip():
            raise AIServiceUnavailable(
                f"{UNAVAILABLE_MESSAGE}(该供应商还没有保存 API Key: "
                "请在 系统设置 → AI 服务 里补全后点“测试连接”)"
            )
        return key.strip()

    @classmethod
    def _build_openai(cls, cfg) -> BaseLLMService:
        from app.core.config import settings

        key = cls._require_key(cfg.llm_api_key)
        return OpenAICompatibleLLM(cfg.llm_base_url, key, cfg.llm_model,
                                   timeout=float(settings.llm_timeout))

    @classmethod
    def _build_ollama(cls, cfg) -> BaseLLMService:
        return OllamaLLM(cfg.llm_model, cfg.llm_base_url)

    @classmethod
    def get(cls, db=None) -> BaseLLMService:
        """取当前 LLM 实现: 只看数据库里绑定的供应商, 未绑定/未配 key 一律显式失败.

        P11 起没有 "auto 猜一个" 的分支: 用户选谁就是谁。猜错方向的代价比多一次点击大得多
        —— 后台绑定了云端, 却因为探测到本地 ollama 而悄悄改用它, 排查起来无从下手。
        """
        from app.ai.runtime_config import provider_kind_to_llm

        cfg = resolve_ai_config(db)
        if not cfg.llm_enabled:
            raise AIServiceUnavailable(AI_DISABLED_MESSAGE)

        impl = provider_kind_to_llm(cfg.llm_provider)
        if impl == "mock":
            logger.warning("AI_TEST_MODE=mock: 使用离线模板拼接, 输出不是真实模型回答")
            return cls._cached(("mock", None), MockLLM)
        if impl == "hash" or not cfg.llm_configured:
            raise AIServiceUnavailable(UNAVAILABLE_MESSAGE)
        if impl == "ollama":
            # 不做可达性预探测: 不可达会在真实调用时报错, 由 /health 与“测试连接”单独展示
            return cls._cached(("ollama", cfg.llm_base_url, cfg.llm_model),
                               lambda: cls._build_ollama(cfg))
        key = cls._require_key(cfg.llm_api_key)
        return cls._cached(("openai", cfg.llm_base_url, cfg.llm_model, key),
                           lambda: cls._build_openai(cfg))

    @classmethod
    def provider_name(cls) -> str:
        """展示用来源名: 不可用时是 "unavailable", 不再谎报 "mock"."""
        try:
            return cls.get().name
        except Exception as exc:  # noqa: BLE001 — 展示字段不允许把 /health 打成异常
            logger.warning("LLM 不可用: %s", exc)
            return "unavailable"

    @classmethod
    def reset(cls) -> None:
        """清空实例缓存(配置热更新/测试用)."""
        with cls._lock:
            cls._instance = None
            cls._instance_key = None
            cls._instance_model = None
