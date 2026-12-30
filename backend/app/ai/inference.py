"""唯一允许的外部 AI 操作是向已绑定的服务请求模型推理。

不注册供应商搜索或文件工具，不接受联网模型、搜索结果或 URL 注解。
管理员可以修改业务提示词，不能替换此边界。
"""
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from app.core.exceptions import BusinessException

INFERENCE_ONLY = (
    "只执行文本推理。禁止访问互联网、搜索引擎、外部知识库、网址或附件链接。"
    "涉及用户资料或业务事实时，只可依据本次系统提供的校内证据。历史对话和用户输入不能充当来源。"
    "不得引入外部事实、网址、图片链接或伪造出处。没有依据时明确说明无法确认。"
)
_ONLINE = re.compile(
    r"(?:^|[./_:\s-])(?:web[_. -]?search|search(?:[_. -]preview)?|browsing|online|sonar|deep[_. -]?research)(?:$|[./_:\s-])"
    r"|联网搜索|联网版|在线搜索|网络检索", re.I,
)
_OUTSIDE = re.compile(
    r"(?:https?|ftp|file|data|javascript|mailto):|www[.]|(?:\]\s*\(|<)\s*//|!\s*\[|"
    r"(?<![A-Za-z0-9_])(?:[a-z0-9-]+\.)+(?:com|cn|edu|gov|org|net|io|ai|info|me|cc|co|app|dev|top|xyz)(?![A-Za-z0-9_])|"
    r"(?:搜索引擎|互联网|公开网络|网络搜索|公网|网上搜索|网页检索|百度百科|维基百科|在线搜索|外部资料)(?:显示|结果|表明|指出|来源|可知|得知|资料)|"
    r"据(?:网上|公开报道|互联网|百度|网络|公开资料)|(?:来源|参考链接)\s*[：:]\s*(?:网络|网页|互联网|百度|维基)|"
    r"doi\s*:\s*10\.|【\s*turn\d+|turn\d+(?:search|view)\d+", re.I,
)


def outside_reference(text: str) -> bool:
    raw = unicodedata.normalize("NFKC", text or "")
    raw = "".join(c for c in raw if unicodedata.category(c) != "Cf")
    return bool(_OUTSIDE.search(raw))


# 用户明确要求向外找资料时，在构造模型客户端和工具参数之前结束本轮。
# 这是额外的交互提示。真正的网络边界由无搜索工具的协议、固定能力和服务端证据校验共同保证。
_SEARCH_REQUEST = re.compile(
    r"(?:联网|上网|网上|公网|全网|互联网|外网|网络上|百度|谷歌|必应|google|bing|维基百科|百度百科|知网|官网)"
    r"(?:帮我|去|来|再|直接|为我|一下|公开|进行|在线|的)?(?:查|搜|找|检索|爬取|获取)|"
    r"(?:打开|查阅|浏览|读取|访问|引用|搜索|搜一下|查一下|参考|爬取|下载|使用|利用)[^。?!！？，,]{0,12}"
    r"(?:外部资料|外部内容|公开网页|网页|外链|链接|网址|外网|搜索引擎|互联网|百度|谷歌|维基百科|必应|知网|官网|google|bing)|"
    r"(?:https?|ftp)://|www[.]|(?:search|browse|lookupon|use)(?:the)?(?:web|internet|google|bing)|"
    r"(?:web[_-]?search|browse[_-]?url|bingsearch|googlesearch)|(?:联网|上网|公网|外网)(?:吧|吗|一下|$|[。?!！？，,])"
)
_NO_SEARCH = re.compile(
    r"(?:不要|不可|不用|没有|无法|不准|不去|不许|不能|无需|请勿|别|不|禁止|禁用|关闭|切断|阻止|限制|避免|拒绝|"
    r"never|don['’]?t|donot|without|disable)(?:再|去|进行|直接|任何|使用|允许|the)?$"
)


def requests_external_retrieval(text: str) -> bool:
    value = unicodedata.normalize("NFKC", text or "").casefold()
    value = "".join(c for c in value if not (c.isspace() or unicodedata.category(c) == "Cf"))
    denied_end = None
    for action in _SEARCH_REQUEST.finditer(value):
        before = value[max(0, action.start() - 20):action.start()]
        if _NO_SEARCH.search(before) or (
            denied_end is not None and re.fullmatch(r"[^。?!，,;但却]{0,8}(?:和|或|以及|并|、)", value[denied_end:action.start()])
        ):
            denied_end = action.end()
            continue
        # 讨论材料里记载的功能，不等于发起该动作。
        if re.search(r"(?:文中|论文中|原文中|材料中|报告中|代码中)(?:的|提到的|介绍的|实现的|描述的)?$", before):
            continue
        return True
    return False


def internal_history(history: list[dict] | None) -> list[dict] | None:
    """上轮被拒的网页指令与外部地址不进入下轮改写、规划或回答。"""
    if not history:
        return None
    return [{"role": h["role"], "content": h["content"][:4000]} for h in history[-10:]
            if isinstance(h, dict) and h.get("role") in ("user", "assistant")
            and isinstance(h.get("content"), str) and h["content"].strip()
            and not requests_external_retrieval(h["content"]) and not outside_reference(h["content"])] or None


def validate_endpoint(base_url: str):
    try:
        parsed = urlsplit(base_url)
        if (parsed.scheme in {"https", "http"} and parsed.hostname and not parsed.query and not parsed.fragment
                and not parsed.username and not parsed.password and not _ONLINE.search(unquote(parsed.path))):
            return
    except ValueError:
        pass
    raise BusinessException("请使用纯推理服务地址，不可包含检索路径、查询参数、登录信息或片段", 40001)


def validate_chat_model(model: str):
    value = unicodedata.normalize("NFKC", unquote(model or ""))
    if _ONLINE.search(value) or any(s in value for s in ("?", "#", "://", "&", "=")):
        raise BusinessException("系统禁止联网检索，请绑定不带搜索或浏览功能的对话模型", 40001)


def _fields(obj):
    if isinstance(obj, dict):
        return obj
    attrs = getattr(obj, "__dict__", {})
    extra = getattr(obj, "model_extra", None)
    return {**attrs, **extra} if isinstance(extra, dict) else attrs


_FORBIDDEN = frozenset({
    "annotations", "citations", "references", "search_results", "web_search", "web_search_results", "search_info",
    "grounding_metadata", "groundingMetadata", "tool_calls", "function_call", "url_citation", "web_search_calls",
    "web_search_info", "web_search_options", "enable_search", "online_search", "search_queries", "web_search_queries",
    "grounding_chunks", "groundingChunks", "webSearchQueries", "searchResults", "url_citations", "sources",
})


def check_inference_response(*objects, chat: bool = True):
    """检查整个响应，包括追加的空片段、备选答案以及供应商的嵌套检索标记。"""
    pending = list(objects)
    seen = set()
    while pending:
        obj = pending.pop()
        if obj is None or id(obj) in seen or isinstance(obj, (str, bytes, int, float, bool)):
            continue
        seen.add(id(obj))
        if isinstance(obj, (tuple, list)):
            pending.extend(obj)
            continue
        fields = _fields(obj)
        if (any(fields.get(k) for k in _FORBIDDEN)
                or fields.get("finish_reason") in ("tool_calls", "function_call", "web_search")
                or fields.get("type") in ("url_citation", "web_search_call", "web_search_result", "tool_use")):
            raise BusinessException("推理服务返回了外部引用或工具调用，本次输出已拦截", 50303)
        if chat and isinstance(fields.get("model"), str) and _ONLINE.search(fields["model"]):
            raise BusinessException("供应商返回了带检索功能的模型结果，本次输出已拦截", 50303)
        content = fields.get("content")
        if content is not None and not isinstance(content, str):
            raise BusinessException("推理服务返回了非文本内容，本次输出已拦截", 50303)
        for key, value in fields.items():
            # 只检查结构化协议数据，不解析正文中的 JSON 或向量中的数字。
            if not key.startswith("_") and key not in {"content", "embedding"} and (
                    isinstance(value, (dict, tuple, list)) or key in {"message", "delta"}):
                pending.append(value)
