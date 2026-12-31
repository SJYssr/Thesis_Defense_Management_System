"""对齐原文行，并标出行内受影响的字符。只比较传入的两个授权快照。"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from difflib import SequenceMatcher
from itertools import zip_longest

from app.models.system import SysFile
from app.shared.report_files import comparison_text
from app.shared.report_preview import TEXT_LIMIT

# 避免大篇幅改写或重复字符让精对齐退化为不受限的二次计算。
_MAX_LINE_PAIRS = 4096
_MAX_CHARACTER_PAIRS = 250_000
_MAX_LINES = 12000


def _line_features(line: str) -> set[str]:
    text = "".join(line.split())
    if len(text) > 320:
        text = text[:160] + text[-160:]
    return {text[i:i + 2] for i in range(len(text) - 1)} or {text}


def _aligned_pairs(old: list[str], new: list[str]) -> Iterator[tuple[str | None, str | None]]:
    """在两处相同行之间按相似度顺序配对，避免插入一段后整篇错位。"""
    m, n = len(old), len(new)
    if min(m, n) == 0 or m == n == 1 or m * n > _MAX_LINE_PAIRS:
        yield from zip_longest(old, new)
        return
    left, right = list(map(_line_features, old)), list(map(_line_features, new))
    # 仅让有足够共同片段的两行配对，选择顺序不交叉且总分最高的组合。
    scores = [[0.0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            a, b = left[i], right[j]
            similarity = 2 * len(a & b) / (len(a) + len(b))
            best = max(scores[i + 1][j], scores[i][j + 1])
            if similarity >= 0.30:
                best = max(best, similarity + scores[i + 1][j + 1])
            scores[i][j] = best
    if m == n and scores[0][0] == 0:
        # 相邻的几个短字段可能没有共同的双字词，如表格中的日期和数值。
        yield from zip(old, new)
        return
    i = j = 0
    while i < m or j < n:
        if i < m and (j == n or scores[i][j] == scores[i + 1][j]):
            yield old[i], None
            i += 1
        elif j < n and (i == m or scores[i][j] == scores[i][j + 1]):
            yield None, new[j]
            j += 1
        else:
            yield old[i], new[j]
            i += 1
            j += 1


def _edges(old: Sequence, new: Sequence) -> tuple[int, int, int]:
    """先固定相同首尾，防止大量重复行被 SequenceMatcher 当作噪声后整段错位。"""
    start, a, b = 0, len(old), len(new)
    while start < min(a, b) and old[start] == new[start]:
        start += 1
    while a > start and b > start and old[a - 1] == new[b - 1]:
        a -= 1
        b -= 1
    return start, a, b


def _edits(old: str, new: str, budget: int) -> tuple[list[tuple[int, int, int, int]], int]:
    """两侧各一对左闭右开字符下标。空区间分别表示行内插入、删除。"""
    start, a, b = _edges(old, new)
    cost = (a - start) * (b - start)
    if not cost or cost > min(_MAX_CHARACTER_PAIRS, budget):
        return [(start, a, start, b)], budget
    match = SequenceMatcher(None, old[start:a], new[start:b], autojunk=False)
    return [(i + start, k + start, j + start, l + start)
            for op, i, k, j, l in match.get_opcodes() if op != "equal"], budget - cost


def _lines(text: str, body: bool) -> list[str]:
    # Word 提取器在各段间加空行，不能把这些分隔符计为新增/删除的正文。
    lines = [line for line in text.splitlines() if not body or line.strip()]
    if len(lines) <= _MAX_LINES:
        return lines
    # 极端碎片化的文档分组保留所有内容，限制返回行数。
    step = (len(lines) + _MAX_LINES - 1) // _MAX_LINES
    return ["\n".join(lines[i:i + step]) for i in range(0, len(lines), step)]


def _compare(old: list[str], new: list[str], aligned: bool) -> Iterator[dict]:
    start, end_a, end_b = _edges(old, new)
    for line in old[:start]:
        yield {"op": "equal", "text": line}
    tail = old[end_a:]
    old, new = old[start:end_a], new[start:end_b]
    # 整篇重复字符也有上限。超过预算后仍返回两侧全文和去掉相同首尾的变动范围。
    budget = 4_000_000
    for op, i, k, j, l in SequenceMatcher(None, old, new).get_opcodes():
        if op == "equal":
            for line in old[i:k]:
                yield {"op": "equal", "text": line}
        elif aligned and op == "replace":
            for a, b in _aligned_pairs(old[i:k], new[j:l]):
                if a is None:
                    yield {"op": "add", "text": b}
                elif b is None:
                    yield {"op": "remove", "text": a}
                elif a == b:
                    yield {"op": "equal", "text": b}
                else:
                    edits, budget = _edits(a, b, budget)
                    yield {"op": "modify", "before": a, "text": b, "edits": edits}
        else:
            for line in old[i:k]:
                yield {"op": "remove", "text": line}
            for line in new[j:l]:
                yield {"op": "add", "text": line}
    for line in tail:
        yield {"op": "equal", "text": line}


def compare_fields(old: dict, new: dict, *, labels: dict[str, str] | None = None,
                   fields: Sequence[str] = (), aligned: bool = True, truncated: bool | None = None) -> dict:
    """常规模式返回对齐数据。保留既有客户端需要的逐行增删格式。"""
    result = []
    warnings = []
    labels = {"file_name": "原件名称", "file_text": "原件正文", **(labels or {})}
    if aligned and (("file_text" in old) != ("file_text" in new)):
        # 从历史在线表单改为上传文件时，保留两边原文，不能将整个旧表单误标为删除。
        def body_only(data):
            if "file_text" in data:
                return {"file_text": data["file_text"]}
            return {"file_text": "\n".join(str(data[k]) for k in dict.fromkeys([*fields, *data]) if data.get(k))}

        old, new = body_only(old), body_only(new)
        fields = ()
        labels["file_text"] = "报告正文"
        warnings.append("在线表单已按栏目顺序合并，与上传文件的文字对比。")
    for key in dict.fromkeys([*fields, *old, *new]):
        before, after = str(old.get(key) or ""), str(new.get(key) or "")
        body = key == "file_text" and aligned
        if body and not (before.strip() and after.strip()):
            warnings.append("至少一版没有可提取的正文，无法核对文字变化。请预览或下载原件。")
            continue
        if body and (truncated or (truncated is None and max(len(before), len(after)) >= TEXT_LIMIT - 1)):
            warnings.append("仅比较已提取的内容。请打开原件核对全文。")
        a, b = _lines(before, body), _lines(after, body)
        result.append({
            "field": key, "label": labels.get(key, key), "changed": a != b if aligned else before != after,
            "lines": list(_compare(a, b, aligned)),
        })
    return {
        "fields": result, "changed_fields_count": sum(f["changed"] for f in result),
        "warning": "".join(warnings) or None, "truncated": bool(truncated),
    }


def compare_files(old: SysFile, new: SysFile) -> dict:
    """调用方已核对两份原件的归属，正文与文件名一同返回。"""
    before, first_limited = comparison_text(old)
    after, second_limited = comparison_text(new)
    return compare_fields(
        {"file_text": before, "file_name": old.original_name},
        {"file_text": after, "file_name": new.original_name},
        truncated=first_limited or second_limited,
    )
