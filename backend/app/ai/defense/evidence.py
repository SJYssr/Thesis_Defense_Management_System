"""模拟答辩的题面、反馈和分数均可回查到本次练习。"""
from __future__ import annotations

import re
import unicodedata

from app.ai.document.splitter import FRAGMENT_SUFFIX, complete_prefix
from app.ai.inference import outside_reference
from app.ai.review_evidence import segments

# 准确性按核定要点计分，其余维度是模型对本次回答的练习评价。
DIMENSIONS = {
    "accuracy": ("知识准确性", 35, "重读本题的材料要点，按原文核对回答中的条件和结论。"),
    "logic": ("逻辑完整性", 25, "先给出结论，再依次说明前提、推导和验证方法。"),
    "clarity": ("表达清晰度", 20, "用一句话直接回答问题，再用材料中的一处细节解释。"),
    "depth": ("技术深度", 20, "选取一个具体实现，说明选择依据及适用边界。"),
}
_NUMBER = re.compile(r"[-+]?\d+(?:[.]\d+)?(?:%|‰|毫秒|秒|分钟|小时|倍|次|个|份|条|分|页|年|月|日|周|天|万|亿)?")
_NAMED = re.compile(r"[A-Za-z][A-Za-z0-9+.#-]{1,}|百分之[零一二三四五六七八九十百点]+|"
                    r"(?<!同)[一二三四五六七八九十百千万两零〇]+(?:倍|毫秒|秒|分钟|小时|次|条|份|个月|周|天)")
_NEGATION = re.compile(r"(?:未|没|无|免|不|非|并不|并未|没有|不能|无法|尚未|禁止|拒绝|从未|不再|无需|并非|不得)(?:曾|能|会|是|使用|采用|完成|实现|支持|允许)?\s*$")


def _text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def numbers(text: str) -> set[str]:
    return set(_NUMBER.findall(_text(text)))


def intact(quote: str, body: str) -> bool:
    """精确子串仍可能漏掉紧邻的否定、负号或小数部分。重复出现时不接受有歧义的摘录。"""
    if not quote or quote not in body or outside_reference(quote):
        return False
    pos = body.find(quote)
    while pos >= 0:
        left, right = body[max(0, pos - 12):pos], body[pos + len(quote):pos + len(quote) + 2]
        if (_NEGATION.search(left)
                or (quote[0].isdigit() and re.search(r"[\d.+\-−]$", left))
                or (quote[-1].isdigit() and re.match(r"[\d%％‰]|[.]\d", right))):
            return False
        pos = body.find(quote, pos + len(quote))
    return True


def grounded_question(text: str, points: list[dict], sources: list[dict], *, answer: str = "") -> bool:
    """口语可概括材料。题面出现的数值和专有词必须有本题的材料依据。"""
    if not isinstance(text, str) or outside_reference(text):
        return False
    if re.search(r"据(?:报道|统计|文献)|官方(?:文档|网站)|某研究|国内外研究|公网|网上搜索|学校规定|已通过答辩|正式成绩", text):
        return False
    # 追问可以明确引用上一轮学生原话。只豁免原话本身，后面的数值和术语仍须另有材料依据。
    spoken = re.match(r'^你(?:刚才)?(?:提到|说过|说)[“「"]([^”」"]{2,100})[”」"][，,。]?', text)
    if spoken:
        if not answer or not intact(spoken.group(1), answer):
            return False
        text = text[spoken.end():]
    evidence = [p["expectation"] for p in points] or [s["excerpt"] for s in sources]
    required = numbers(text)
    if required and not any(required <= numbers(quote) for quote in evidence):
        return False
    available = "\n".join(_text(s["excerpt"]) for s in sources)
    return all(token.casefold() in available for token in _NAMED.findall(text))


def excerpt(content: str, section: str = "") -> str:
    """只展示连续的校内原文，不能跨外链拼接出一句话。"""
    if section.endswith(FRAGMENT_SUFFIX):
        return ""
    body = content.removeprefix(f"[{section}] ").strip()
    table = "表格" in section and " | " in body
    value = complete_prefix(body, 750, table=table)
    if table and (outside_reference(value) or ("\n" in body and "\n" not in value)):
        return ""
    if not outside_reference(value):
        return value
    sentences = re.split(r"(?<=[。！？；])|\r?\n", value)
    return max((s.strip() for s in sentences if not outside_reference(s)), key=len, default="")


def feedback(scores: dict, assessment: list[dict]) -> str:
    """保留可核对的材料评价。既成事实和具体数字不从自由生成的反馈中取。"""
    measured = [key for key in DIMENSIONS if type(scores.get(key)) is int]
    if not measured:
        return "本轮没有可复核的分项记录。"
    weakest = min(measured, key=lambda k: scores[k] / DIMENSIONS[k][1])
    covered = [item for item in assessment if item.get("verdict") != "insufficient_evidence"]
    missed = [str(item["id"]) for item in covered if item["verdict"] != "supported"]
    if missed:
        return f"建议重看下方评分依据中的要点 {'、'.join(missed)}，对照本次回答补充说明。{DIMENSIONS[weakest][2]}"
    if covered:
        return f"本轮评分将 {len(covered)} 个可核对要点标为有依据。{DIMENSIONS[weakest][2]}"
    return DIMENSIONS[weakest][2]


def scored_report(records: list[dict], overall: int, *, main_only: bool, model: dict | None) -> dict:
    """模型可选定复习轮次。平均分、维度、优势、题面和复习依据直接从可计分记录计算。"""
    scored = [t for t in records if not main_only or not t["is_follow_up"]]
    main_count = sum(not t["is_follow_up"] for t in records)
    basis = "主问题" if main_only else "全部已评分轮次"
    notes = [{"label": "练习分", "source": f"逐题评分记录 · {basis}",
              "detail": "、".join(f"第 {r['turn_no']} 轮 {r['total_score']} 分" for r in scored)
                        + f"。合计 {sum(t['total_score'] for t in scored)} 分，取 {len(scored)} 轮平均值并取整。"}]
    dimensions = {}
    for key, (label, maximum, _) in DIMENSIONS.items():
        observed = [r["scores"][key] for r in scored if r["scores"].get(key) is not None]
        if observed:
            dimensions[label] = round(sum(observed) * 100 / (maximum * len(observed)))
            notes.append({"label": label, "source": f"{basis} · 分项评分",
                          "detail": f"得到 {sum(observed)} 分，{len(observed)} 轮满分 {len(observed) * maximum} 分，"
                                    f"折算为百分制后为 {dimensions[label]} 分。"})
    usable = model is not None and model.get("overall_score") == overall
    summary = (f"本次完成 {main_count} 道主问题、{len(records) - main_count} 次追问，{basis}平均分为 {overall}。"
               + ("追问分单独展示。" if main_only else ""))
    report = {
        "summary_source": "model" if usable else "scored_turns",
        "score_basis": "main_questions" if main_only else "all_turns",
        "overall_score": overall, "dimension_scores": dimensions,
        "summary": summary if usable else "AI 文字总评暂不可用。" + summary,
        "strengths": [], "weaknesses": [], "risky_questions": [], "suggestions": [],
        "score_source": "practice_turns", "source_notes": notes,
    }
    if not usable:
        return report
    # 只允许模型从低于或等于本次平均分的实际轮次里选题。旧供应商未返回编号时优先最低分。
    low = min(scored, key=lambda t: t["total_score"])
    high = max(scored, key=lambda t: t["total_score"])
    chosen = next((t for t in scored if t["turn_no"] == model.get("review_turn") and t["total_score"] <= overall), low)
    no = chosen["turn_no"]
    report["review_turn"] = no
    quote = model.get("answer_quote")
    if no == model.get("review_turn") and quote and quote in segments(chosen["student_answer"]):
        notes.append({"label": "复习重点", "source": f"第 {no} 轮 · 我的回答", "detail": quote})
    candidates = [k for k in DIMENSIONS if chosen["scores"].get(k) is not None]
    if candidates:
        weak = min(candidates, key=lambda k: chosen["scores"][k] / DIMENSIONS[k][1])
        label, limit, hint = DIMENSIONS[weak]
        got = chosen["scores"][weak]
        if got < limit:
            report["weaknesses"] = [f"第 {no} 轮 · {label} {got}/{limit} 分。"]
        report["suggestions"] = [f"第 {no} 轮 · {hint}"]
    if high["total_score"] > low["total_score"]:
        report["strengths"] = [f"第 {high['turn_no']} 轮得分最高，为 {high['total_score']} 分。"]
    if not outside_reference(chosen["question"]):
        report["risky_questions"] = [f"第 {no} 轮 · {chosen['question']}"]
    return report
