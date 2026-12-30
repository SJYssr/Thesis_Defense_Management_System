"""流程建议的依据必须来自本次有权查看的字段或系统模板。

模型可选取重点、建议分段。数字、题名、进度日期与事实原句由服务器填入。
禁止把参考意见、外部链接或模型自述当作材料证据。
"""
from __future__ import annotations

import re

from app.ai.inference import outside_reference
from app.ai.review_evidence import FOCUS, review_points, segments
from app.shared.terminology import DEFAULT_TASK_BOOK_SCHEDULE_ITEMS, lint_terminology

SELECT_EXCERPTS = (
    "仅从给定的公开或已审材料中挑选最多三句原文，按相关性递减排列。"
    '输出 JSON 对象 {"quotes":["原文完整句子"]}，保留否定和数值，不得截取半句。无可用内容则返回空数组。'
)


def internal(text) -> str:
    return text.strip() if isinstance(text, str) and not outside_reference(text) else ""


def note(label: str, source: str, detail: str) -> dict:
    value = internal(detail)
    return {"label": label, "source": source, "detail": value[:400] + ("…" if len(value) > 400 else "")}


def excerpts(obj: dict, fields: dict[str, str], count: int = 3) -> list[tuple[str, str]]:
    """模型只排序，按原句重新找到公开栏目。既不使用生成的摘要，也不把半句话当作完整结论。"""
    selected = obj.get("quotes")
    if not isinstance(selected, list):
        raise ValueError("缺少原文选择")
    options = {sentence: name for name, text in fields.items() for sentence in segments(text)}
    choices = [s.strip() for s in selected[:10] if isinstance(s, str) and s.strip() in options]
    return [(options[s], s) for s in list(dict.fromkeys(choices or options))[:count]]


def polish(original: str, candidate: str) -> str:
    """只允许调整分段和术语大小写。保留原顺序、发言人、数值、单位、标点与条件。"""
    if outside_reference(original):
        raise ValueError("含外部链接的原稿请人工整理")
    text = lint_terminology({"text": original})["fixed_fields"]["text"]
    if not text:
        return ""
    # 不允许连接原有段落、打断数字或通过在「未」后换行改变语义。
    def units(value):
        return [line.strip() for line in re.split(r"(?<=[。！？；;])|\r?\n", value) if line.strip()]

    candidate = internal(candidate)
    if candidate and candidate != text and units(candidate) == units(text):
        return candidate
    return "\n".join(units(text))


def reviewed(obj: dict, fields: dict[str, str]) -> list[dict]:
    """仅从原有栏目挑选可定位的关注点。摘录补全所在原句，避免只截取否定词后的内容。"""
    if not isinstance(obj.get("reviews"), list) and not isinstance(obj.get("followups"), list):
        raise ValueError("缺少材料核对结果")
    return review_points(obj, fields)


def local_reviews(fields: dict[str, str]) -> dict:
    """仅供离线测试使用，返回与真实模型相同的候选协议，经过同一套核对。"""
    results = []
    for field, text in fields.items():
        for quote in segments(text):
            focus = next((k for k, (pattern, _) in FOCUS.items() if re.search(pattern, quote)), None)
            if focus:
                results.append({"field": field, "quote": quote, "focus": focus})
                break
    return {"reviews": results[:3]}


def task_book(parsed: dict, facts: dict) -> dict:
    """题目、要求、任务与进度只取本流程课题及既有任务书模板。参考文献留给导师核实填写。"""
    title = internal(facts["topic_title"])
    description = internal(facts["topic_description"])
    requirements = internal(facts["topic_requirements"])
    if not title:
        raise ValueError("缺少可用的课题名称")
    schedule = []
    for row, suggestion in zip(DEFAULT_TASK_BOOK_SCHEDULE_ITEMS, parsed["schedule_items"], strict=True):
        options = {re.sub(r"^\d+[.、]\s*", "", line).strip() for line in row["tasks"].splitlines()}
        selected = suggestion["tasks"].strip()
        schedule.append({**row, "tasks": selected if selected in options else row["tasks"]})
    return {
        "main_tasks": f"一、研究目的\n围绕「{title}」明确研究目标与验证方法。\n\n二、研究任务\n"
                      + (polish(description, parsed["main_tasks"]) or "请与导师核对研究内容、实施步骤和交付物。"),
        "basic_requirements": polish(requirements, parsed["basic_requirements"]) or "请与导师确认具体要求及验收依据。",
        "schedule_items": schedule, "reference_materials": "",
        "source_notes": [
            note("研究目的与任务", "本次选题 · 题名与简介", title + "\n" + description),
            note("基本要求", "本次选题 · 技术与成果要求", requirements or "课题未提供可用要求，请与导师确认。"),
            note("周次和任务", "系统任务书进度模板", "采用模板原有的阶段安排。参考资料留空，请核实后填写。"),
        ],
    }


_LENSES = {
    "goal": ("目标", "如何界定要解决的问题？", "核对研究对象、范围与目标。"),
    "method": ("方法", "计划采用或已经采用的方法有哪些，选择依据是什么？", "核对约束条件与选择理由。"),
    "test": ("验证", "怎样检查结果能否复现？", "核对验证条件、数据出处与判断标准。"),
    "plan": ("计划", "如何判断这一阶段的任务已经完成？", "核对交付物和完成条件。"),
    "source": ("依据", "哪些原始材料可以支持这部分论述？", "核对原始出处及其适用范围。"),
    "limits": ("局限", "在什么条件下需要重新评估结论？", "核对局限及其影响。"),
}


def oral_questions(obj: dict, context: dict, labels: dict[str, str]) -> dict:
    """追问围绕已授权且已脱敏的原句，缺少细节时只围绕题名提出开放问题。"""
    fields, origins = {}, {}
    for stage, name in (("opening", "开题"), ("midterm", "中期"), ("final", "终期")):
        for key, value in context.get(stage, {}).items():
            fields[f"{stage}.{key}"] = value
            origins[f"{stage}.{key}"] = f"{name}材料 · {labels.get(key, '正文')}"
    title = internal(context["topic_title"]) or "本课题"
    questions, notes, used = [], [], set()

    def add(focus, quote, source):
        if focus in used or len(questions) == 4:
            return
        used.add(focus)
        name, question, points = _LENSES[focus]
        if quote != title and len(quote) <= 60:
            question = f"材料中写道“{quote}”。{question}"
        elif quote == title and not questions and len(title) <= 50:
            question = f"围绕“{title}”，{question}"
        questions.append({"question": question, "focus": name, "expected_points": points})
        notes.append(note(f"追问 {len(questions)}", source, quote))

    for point in reviewed(obj, fields):
        add(point["focus"], point["quote"], origins[point["field"]])
    default = {
        "OPENING": ("goal", "method", "source", "plan", "limits"),
        "MIDTERM": ("plan", "method", "test", "limits", "goal"),
        "FINAL": ("goal", "method", "test", "limits", "source"),
    }
    for focus in default[context["stage"]]:
        add(focus, title, "本场答辩 · 选题名称")
    return {"is_blind": context["is_blind"], "questions": questions, "source_notes": notes}
