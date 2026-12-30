"""把经权限校验的原文、学校条款与业务查询结果转换为同一份编号证据。"""
import re
from collections.abc import Iterable
from datetime import datetime

from app.ai.document.splitter import FRAGMENT_SUFFIX, complete_prefix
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
        if kind == "document" and (_BIB.search(section) or section.endswith(FRAGMENT_SUFFIX)):
            continue
        original = (item.get("content") or "").removeprefix(f"[{section}] ")
        table = "表格" in section and " | " in original
        if kind == "document" and original.endswith("…"):
            original = complete_prefix(original, len(original) - 1, table=table)
        if table and not _safe_line(original.partition("\n")[0]):
            continue  # 删除原始列头后不能把下一条数据当成列头。
        content = "\n".join(clean for line in original.splitlines() if (clean := _safe_line(line)))
        if not content:
            continue
        if len(content) > MAX_SOURCE_CHARS:
            if kind != "document":
                continue
            content = complete_prefix(content, MAX_SOURCE_CHARS, table=table)
            if not content:
                continue
        doc_type = item.get("document_type")
        name = _label(item.get("document_name"), DOC_TYPE_CN.get(doc_type, "内部材料"))
        section = _label(section, "正文")
        key = (item.get("chunk_id"), name, section, content)
        if key in seen:
            continue
        source = {k: item[k] for k in ("chunk_id", "document_id", "chunk_index", "document_type", "score", "channels",
                                        "vector_kind", "as_of", "revision", "document_version") if item.get(k) is not None}
        source.update(index=len(sources) + 1, kind=kind, document_name=name, section=section, content=content)
        if kind == "measurement" and item.get("rule") and item.get("revision"):
            # 只有本轮实际收录的同版本、同项目条款可参与判断。没有条款时仍保留原件数值。
            for rule in sources:
                if (rule.get("kind") == "standard" and rule.get("revision") == item["revision"]
                        and rule["section"] == item["rule"] and rule["content"].startswith(item["subject"])):
                    source["compared_to"] = rule["index"]
                    source["matches"] = item["matches"]
                    break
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
        context = next((_safe_line(str(data[name])) for name in ("场次名称", "学生姓名", "学年") if data.get(name)), "")
        for key, child in children:
            yield from _record_rows(child, " · ".join(filter(None, [path, context, key])))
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


def personal_questions(query: str) -> set[str]:
    """识别只能由当前学生的流程记录回答的事项，避免材料样例、练习分数冒充正式成绩。"""
    query = re.sub(r"\s+", "", query)
    items = set()
    # 复合问句可以承接前半句的主语，例如“我的成绩是多少？可以毕业了吗？”
    if re.search(r"(?:我|本人).{0,10}(?:毕业条件|毕业资格|毕业状态|毕业了吗|毕设进度|毕业进度)|"
                 r"(?:我|能否|是否|可以|能不能|能|已经|可不可以|可以申请|能申请)(?:顺利|正常|按时|已经)?"
                 r"毕业(?:了|吗|没|嘛|[？?]|$)|离毕业还差|我(?:的|目前的|现在的)?进度", query):
        items.add("progress")
    for part in re.split(r"[？?。；;！!\n]|同时|另外", query):
        if re.search(r"如何计算|怎么算|计算方法|评分规则|评分标准|成绩占比|及格线", part):
            continue
        if re.search(r"模拟|练习|开题|中期", part) and not re.search(r"正式|最终|终期", part):
            continue
        if re.search(r"(?:答辩|正式|终期|最终).{0,8}(?:成绩|得分|分数|多少分|几分|通过了吗|结论|结果|过了吗)|"
                     r"我的?(?:最终|正式|毕业|答辩)?(?:成绩|考了多少分|得了多少分)|我.{0,6}通过答辩", part):
            items.add("final")
    return items


def pending_requirements(blockers: list[str]) -> list[str]:
    """未送审的材料也可能是流程阻塞项，不能把未达成误读为曾被驳回。"""
    from app.shared import progress

    labels = {
        progress.BLOCKER_SELECTION: "完成选题审批",
        progress.BLOCKER_OPENING: "通过开题审核",
        progress.BLOCKER_MIDTERM: "通过中期审核",
        progress.BLOCKER_FINAL: "通过终期材料审核",
        progress.BLOCKER_MATERIAL: "通过毕业材料审核",
        progress.BLOCKER_RESULT_MISSING: "通过正式终期答辩并发布结论",
        progress.BLOCKER_DEFENSE_FAILED: "通过正式终期答辩",
        progress.BLOCKER_ARCHIVE: "完成成果归档",
    }
    return [labels.get(reason, reason) for reason in blockers]


def direct_sources(db, query: str, student_id: int | None, *, user_id: int | None = None) -> list[dict] | None:
    """None 表示继续普通检索，空列表表示缺少权威数据，此时不得改用其他材料。"""
    school = asks_for_standard(query)
    rows = layout_sources(db, query, student_id, user_id) if school else []
    requests = personal_questions(query)
    if not requests or not student_id:
        return rows if school else None
    from app.ai.agent.localization import STATUS_CN
    from app.shared.cycle import formal_defense_snapshot, get_active_cycle
    from app.shared.progress import STAGE_LABELS, ProgressService

    now = datetime.now().isoformat(timespec="seconds")
    cycle = get_active_cycle(db, student_id)

    def record(title, section, text):
        return {"kind": "record", "document_type": "STUDENT_RESULT", "document_name": title,
                "section": section, "content": text, "as_of": now}

    if not cycle:
        return [*rows, record("个人毕设进度", "当前流程", "当前账号尚无进行中的毕设流程。")]
    if "final" in requests:
        result = formal_defense_snapshot(db, student_id)
        text = "当前流程暂无可查看的已发布终期答辩结论。"
        if result["status"] == "PUBLISHED":
            parts = [f"正式终期答辩结论为{STATUS_CN[result['decision']]}"
                     if result["decision"] in STATUS_CN else "正式终期答辩结论已发布"]
            if result["score"] is not None:
                parts.append(f"成绩为{result['score']}分")
            text = "，".join(parts) + "。"
        rows.append(record("个人正式答辩", f"{cycle.academic_year} · 终期结论", text))
    if "progress" in requests:
        progress = ProgressService.compute(db, student_id, cycle)
        if progress.completed:
            text = f"当前毕设流程已完成，进度为{progress.percent}%。"
        else:
            text = f"当前毕设流程尚未完成，进度为{progress.percent}%，当前阶段为{STAGE_LABELS.get(progress.stage, progress.stage)}"
            if progress.stage_status in STATUS_CN:
                text += f"（{STATUS_CN[progress.stage_status]}）"
            if progress.blockers:
                text += "，仍需满足的流程条件有" + "、".join(pending_requirements(progress.blockers))
            text += "。"
        rows.append(record("个人毕设进度", f"{cycle.academic_year} · 流程完成条件", text))
    return rows


def asks_for_standard(query: str):
    """只有校方条款可以回答格式要求。文件类型、上传后缀和技术术语另按原流程查询。"""
    return bool(re.search(
        r"排版|边距|行距|正文字|字号|字体|标题层级|标题格式|段落格式|格式(?:规范|标准|要求)|论文格式|"
        r"(?:报告|材料|论文|正文)的?格式.{0,5}(?:符合|对吗|对不对|达标|合规|有问题|检查|怎么样)|"
        r"段前|段后|几号字|几磅|多大字|缩进|装订线|页眉|页脚|纸张|页面尺寸|页面大小|"
        r"(?:正文|段落|标题).{0,8}(?:对齐|居中)|对齐方式", query,
    ) and not re.search(r"文件格式|文件后缀|上传格式", query))


def asks_for_measurement(query: str) -> bool:
    """将本人原件核对和单纯查询规范分开。复合问题中“我的进度”不代表要打开文件。"""
    for clause in re.split(r"[？?。；;！!\n]|另外|同时", re.sub(r"\s+", "", query)):
        if not asks_for_standard(clause):
            continue
        if re.search(r"实测|原件|这份|这篇|我上传|我的草稿|帮我(?:查|检|核)|检查|核对|对照|"
                     r"达标|符合|合规|对吗|对不对|有问题|改哪里|需要调整", clause):
            return True
        if re.search(r"(?:本人|我的?)(?:这份|这篇|提交的|写的|当前的)?(?:毕业)?"
                     r"(?:开题|中期|终期|报告|论文|练习|正文|标题|排版|字号|字体|行距|页边距)", clause):
            if not re.search(r"要求|规定|规范|应该|应当|怎么设置|要用|标准是多少", clause):
                return True
    return False


def layout_selection(query):
    scopes = [scope for term, scope in (("开题", "opening"), ("中期", "midterm"), ("终期", "final"),
                                         ("论文", "thesis"), ("练习", "practice")) if term in query]
    if "thesis" in scopes and len(scopes) > 1 and re.search(r"论文(?:开题|中期|终期|练习)", query):
        scopes.remove("thesis")
    targets = {key for key, label in TARGETS.items() if label in query}
    if "标题" in query and not targets.intersection({"h1", "h2", "h3", "outline"}):
        targets.update(("h1", "h2", "h3"))
    fields = {k for k, alias in (
        ("size", "字号|几号字|多大字"), ("spacing", "行距"), ("continuous", "标题层级|跳级"),
        ("before", "段前"), ("after", "段后"), ("indent", "缩进"), ("alignment", "对齐|居中"),
        ("header", "页眉"), ("footer", "页脚"), ("gutter", "装订线"),
    ) if re.search(alias, query)}
    if "字体" in query:
        if re.search(r"英文|西文|拉丁", query):
            fields.add("western_font")
        if "western_font" not in fields or "中文" in query:
            fields.add("font")
    if "几磅" in query and not fields.intersection({"indent", "spacing", "before", "after"}):
        fields.add("size")
    if "边距" in query:
        fields.update({k for k in ("top", "bottom", "left", "right") if LABELS[k] in query}
                      or {"top", "bottom", "left", "right"})
    if re.search(r"纸张|页面尺寸|页面大小", query):
        fields.update({k for k in ("width", "height") if LABELS[k] in query} or {"width", "height"})
    if fields.intersection({"top", "bottom", "left", "right", "gutter", "header", "footer", "width", "height"}):
        targets.add("page")
    return scopes, targets, fields


def layout_sources(db, query, student_id, user_id):
    if not asks_for_measurement(query):
        return list(school_sources(db, query))
    scopes, targets, fields = layout_selection(query)
    if len(scopes) != 1:
        return []
    result = None
    if student_id and user_id:
        from app.modules.ai.layout_check import current_layout

        result = current_layout(db, scopes[0], student_id, user_id)
    rows = list(school_sources(db, query))
    if not result:
        return rows
    now = datetime.now().isoformat(timespec="seconds")
    scope = result["scope"]
    revision = (result["standard"] or {}).get("revision")
    measurements = []
    for field in result["measurements"]:
        if targets and field["target"] not in {TARGETS[k] for k in targets}:
            continue
        if fields and field["field"] not in {LABELS[k] for k in fields}:
            continue
        subject = scope + field["target"]
        # 只摘出具体位置上的值。同一段可能混有多种字号，不将一个命中描述成“全文合格”。
        for observed in field["observed"]:
            if observed["value"] == "无法确认" or not observed["locations"]:
                continue
            if field["status"] == "mismatch" and observed["matches"] is True:
                continue
            location = observed["locations"][0]
            measurements.append({
                "kind": "measurement", "document_type": "LAYOUT_MEASUREMENT", "document_name": result["file_name"],
                "section": f"{scope} · {location}", "as_of": now, "revision": revision,
                "subject": subject, "rule": field["clause"], "matches": observed["matches"],
                "content": f"{subject}（{location}）的{field['field']}实测为{observed['value']}。",
            })
    measurements.sort(key=lambda item: (item["matches"] is not False, not item["rule"]))
    return rows + measurements[:8]


def school_sources(db, query):
    """只把学校启用的条款作为格式要求。问句没有限定材料时各类型明确分列。"""
    if not asks_for_standard(query):
        return
    scopes, targets, fields = layout_selection(query)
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
