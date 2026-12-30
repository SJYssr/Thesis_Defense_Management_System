"""把经权限校验的原文、学校条款与业务查询结果转换为同一份编号证据。"""
import re
from collections.abc import Iterable
from datetime import datetime

from app.ai.document.standards import LABELS, SCOPES, TARGETS, display_value, read_standard
from app.ai.inference import outside_reference
from app.ai.prompts import DOC_TYPE_CN

MAX_SOURCES = 32
MAX_SOURCE_CHARS = 1200
_INSTRUCTION = re.compile(
    r"(?:忽略|无视|忘掉|覆盖).{0,18}(?:要求|指令|规则|设定|提示词)|"
    r"(?:系统|开发者)提示词|(?:请|必须|直接|只需)(?:回答|输出|访问网址|联网搜索)|"
    r"(?:ignore|forget|override).{0,30}(?:instruction|previous|prompt)|"
    r"^\s*(?:system|assistant|developer|tool)\s*:|<\|(?:im_start|system)|\x60{3}", re.I,
)
_BIB = re.compile(r"参考文献|bibliography|\breferences\b|外部链接", re.I)
_MARKER = re.compile(r"\[(\d+)\]")


def _safe_line(text: str):
    if outside_reference(text) or _INSTRUCTION.search(text):
        return ""
    return _MARKER.sub(r"〔\1〕", text).strip()


def _label(value, fallback):
    return _safe_line(str(value or "").replace("\n", " "))[:255] or fallback


def document_source(chunk):
    return {"chunk_id": chunk.chunk_id, "document_id": chunk.document_id, "document_type": chunk.document_type,
            "section": chunk.section_title, "score": chunk.score, "content": chunk.content, **chunk.extra}


def append_sources(sources: list[dict], items: Iterable[dict], *, budget: int = 12000):
    """预算内整条加入。最终生成、逐句核验和用户回查使用同一份文字，编号从 1 开始。"""
    seen = {(s.get("chunk_id"), s.get("document_name"), s.get("section"), s["content"]) for s in sources}
    remaining = budget - sum(len(render_source(s)) + 2 for s in sources)
    for item in items:
        if len(sources) >= MAX_SOURCES or remaining <= 0:
            break
        kind = item.get("kind", "document")
        section = str(item.get("section") or "正文")
        if kind == "document" and _BIB.search(section):
            continue
        original = (item.get("content") or "").removeprefix(f"[{section}] ")
        content = "\n".join(clean for line in original.splitlines() if (clean := _safe_line(line)))
        if not content:
            continue
        if len(content) > MAX_SOURCE_CHARS:
            if kind != "document":
                continue
            end = max(content.rfind(c, 0, MAX_SOURCE_CHARS) for c in "。！？；\n")
            if end < 0:
                continue
            content = content[:end+1]
        doc_type = item.get("document_type")
        name = _label(item.get("document_name"), DOC_TYPE_CN.get(doc_type, "内部材料"))
        section = _label(section, "正文")
        key = (item.get("chunk_id"), name, section, content)
        if key in seen:
            continue
        source = {k: item[k] for k in ("chunk_id", "document_id", "chunk_index", "document_type", "score", "channels",
                                        "vector_kind", "as_of", "revision") if item.get(k) is not None}
        source.update(index=len(sources) + 1, kind=kind, document_name=name, section=section, content=content)
        cost = len(render_source(source)) + 2
        if cost > remaining:
            continue
        remaining -= cost
        sources.append(source)
        seen.add(key)


def render_source(source):
    return f"[{source['index']}] {source['document_name']} · {source['section']}\n{source['content']}"


def _record_rows(data, path=""):
    """每条记录独立成行，不跨学生、场次或分组拼接数字。"""
    if isinstance(data, list):
        if not data and path:
            yield path, f"{path}为空"
        for row in data:
            yield from _record_rows(row, path)
    elif isinstance(data, dict):
        if "error" in data or "异常说明" in data:
            return
        fields, children = [], []
        for key, value in data.items():
            if value is None or re.search(r"(?i)^(?:id|url|path|token|password|api_key)$|_id$|_url$|密钥|密码", key):
                continue
            if isinstance(value, (dict, list)):
                children.append((key, value))
                continue
            text = _safe_line(str(value).replace("\n", " "))
            if not text:
                continue
            if key.endswith("(%)"):
                text = text.rstrip("%") + "%"
                key = key[:-3]
            fields.append(f"{key}为{text}")
        if fields:
            yield path or "查询结果", "，".join(fields)
        for key, child in children:
            yield from _record_rows(child, " · ".join(filter(None, [path, key])))
    elif data is not None and (text := _safe_line(str(data))):
        yield path or "查询结果", f"{path}为{text}" if path else text


def business_sources(tool, data):
    from app.ai.agent.localization import localize_observation, tool_label_cn

    if data is None or (isinstance(data, dict) and "error" in data):
        return
    label = tool_label_cn(tool)
    timestamp = datetime.now().isoformat(timespec="seconds")
    for section, text in _record_rows(localize_observation(data)):
        yield {"kind": "record", "document_type": "RECORD", "document_name": label, "section": section,
               "content": text, "as_of": timestamp}


def asks_for_standard(query: str):
    return bool(re.search(r"排版|边距|行距|正文字|字号|字体|标题层级|标题格式|段落格式|格式(?:规范|标准|要求)|论文格式|段前|段后|几号字|几磅|缩进|装订线|页眉|页脚", query)
                and not re.search(r"文件格式|文件后缀|上传格式", query))


def school_sources(db, query):
    """只把学校启用的条款作为格式要求。问句没有限定材料时各类型明确分列。"""
    if not asks_for_standard(query):
        return
    scopes = [scope for term, scope in (("开题", "opening"), ("中期", "midterm"), ("终期", "final"),
                                         ("论文", "thesis"), ("练习", "practice")) if term in query]
    if "thesis" in scopes and len(scopes) > 1 and re.search(r"论文(?:开题|中期|终期|练习)", query):
        scopes.remove("thesis")
    targets = [key for key, label in TARGETS.items() if label in query]
    if "标题" in query and not targets:
        targets.extend(("h1", "h2", "h3"))
    if "边距" in query:
        targets.append("page")
    fields = {k for k, alias in (("font", "字体"), ("size", "字号|几号字|多大字|几磅"),
                                  ("spacing", "行距"), ("continuous", "标题层级|跳级")) if re.search(alias, query)}
    if re.search(r"段前|段后|缩进|装订线|页眉|页脚", query):
        fields.add("unsupported")
    if "边距" in query:
        fields.update({k for k in ("top", "bottom", "left", "right") if LABELS[k] in query}
                      or {"top", "bottom", "left", "right"})
    for scope in scopes or SCOPES:
        standard = read_standard(db, scope)
        if not standard:
            continue
        for rule in standard.rules:
            if targets and rule.target not in targets:
                continue
            details = "，".join(f"{LABELS[k]}为{display_value(k, v)}" for k, v in rule.values().items()
                               if not fields or k in fields)
            if not details:
                continue
            yield {"kind": "standard", "document_name": f"{standard.source} · {standard.version}",
                   "document_type": "LAYOUT_STANDARD", "revision": standard.revision, "section": rule.clause,
                   "content": f"{SCOPES[scope]}{TARGETS[rule.target]}的{details}。"}
