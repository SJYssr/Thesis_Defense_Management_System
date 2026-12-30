"""检索前的问题分类器。只在进程内执行，不连接模型服务，不存储用户输入。"""
import logging
import re
import unicodedata
import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.ai.rag.bm25 import query_terms

MODEL = Path(__file__).with_name("question_intents.npz")
DIM = 16384
INTENTS = {
    "layout": ("排版规范", "正文 字体 字号 行距 页边距 标题"),
    "deadline": ("时间安排", "提交 截止日期 期限 时间安排 进度计划"),
    "progress": ("流程进度", "进度 任务 当前状态 审核 提交"),
    "rules": ("流程要求", "要求 规定 条件 资格 评分标准"),
    "revision": ("审核反馈", "审核意见 修改建议 退回 原因 评语"),
    "design": ("技术方案", "研究方法 技术路线 实现 设计 架构"),
    "metrics": ("实验数据", "实验结果 测试结果 指标 性能 对比"),
    "motivation": ("选题与创新", "研究背景 研究意义 创新点 主要贡献"),
    "limits": ("不足与展望", "局限性 不足 问题 展望 改进"),
    "other": ("综合检索", ""),
}
# 仅提取检索词。不得把扩展词当作来源，或根据分类器结果授权文件与工具。
_STOP = frozenset("的 了 如何 怎么 为什么 什么 哪些 哪个 这个 那个 还是 以及 哪里 是否 多少 有人 知道 有没有 是不是 "
                  "怎么样 你们 我们 你能 能否 介绍 一下 帮忙 请问 帮我 帮助 我的 具体 内容 根据 这些 可以 给出 "
                  "这篇 关于 进行 需要 回答 里面 提到 什么样".split())
# 只扩大搜索范围。原文核验仍逐字保留材料里的说法，不做替换。
_EQUIVALENTS = (
    ("指导老师", "指导教师", "导师"), ("老师", "教师"), ("厂商", "供应商", "服务商"),
    ("时延", "延迟"), ("耗时", "用时"), ("并发量", "并发数"), ("响应时长", "响应时间"),
    ("页码", "页号"), ("开题材料", "开题报告"), ("查询权限", "查看权限", "可见范围"),
    ("接下来", "后续", "下一步", "今后", "未来"),
)
_ALIASES = {word: tuple(t for t in group if t != word) for group in _EQUIVALENTS for word in group}
_ALIASES["指导老师"] += ("教师",)
_FUTURE = re.compile(r"计划|下一步|准备如何|打算|接下来|后续|今后|未来|展望|将要|待改进")
_COORDINATOR = re.compile(r"以及|还有|另外|同时|[、和与及]")
_CONFIDENCE = 0.43
_MARGIN = 0.12
# 对象限定是检索线索，不能从中推断业务数据、表名或权限。
_SCHEMA_QUESTION = re.compile(
    r"数据库表|数据表(?!明|现|格|示|达)|库表|表结构|表名|建表语句|主键|外键|字段名|哪些表(?:中|里|[?？]|$)|"
    r"(?:存到|存入|存放|保存|存储|存在|写入|落在|关联).{0,10}(?:哪张表|哪个表|哪些表|表中|表里|字段)"
)
_SCHEMA_VALUE = re.compile(
    r"字段|表名|表结构|主键|外键|数据表(?!明|现|格|示|达)|表包括|表存储|表保存|"
    r"(?:存入|存放|保存在|写入|存储在).{1,30}表|\bcreate\s+table\b|(?<![a-z0-9_])[a-z][a-z0-9]*_[a-z0-9_]+", re.I,
)
_GROUP = re.compile(
    r"(?:第([零一二三四五六七八九十百两\d]+)|([甲乙丙丁戊己庚辛壬癸]|(?<![a-z0-9])[a-z]|\d+)|"
    r"(实验|对照|试验|控制))组(?!件|装|成|合|织|建)", re.I,
)
_DIGITS = "零一二三四五六七八九"


def mentioned_groups(text: str) -> set[str]:
    """统一常见分组写法，如第三组、第３组、3组。保留不同实验组的边界。"""
    groups = set()
    for ordinal, letter, name in _GROUP.findall(unicodedata.normalize("NFKC", text.lower())):
        value = (ordinal or letter or name).replace("两", "二")
        if len(value) == 1 and value in _DIGITS:
            value = str(_DIGITS.index(value))
        elif re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", value):
            tens, ones = value.split("十")
            value = str(10 * _DIGITS.index(tens or "一") + _DIGITS.index(ones or "零"))
        groups.add(value)
    return groups


def schema_evidence(text: str) -> bool:
    return bool(_SCHEMA_VALUE.search(text))


@dataclass(frozen=True)
class QueryAnalysis:
    intents: tuple[str, ...]
    keywords: tuple[str, ...]
    terms: tuple[str, ...]
    phrases: tuple[str, ...]
    schema: bool
    groups: frozenset[str]
    comparison_terms: frozenset[str]
    aspects: tuple[frozenset[str], ...]
    future: bool

    @staticmethod
    def matched(keys, text: str) -> set[str]:
        return {k for k in keys if k in text or any(alias in text for alias in _ALIASES.get(k, ()))}

    def planned(self, text: str) -> bool:
        return self.future and bool(_FUTURE.search(text))

    def public(self):
        return {"intents": [INTENTS[x][0] for x in self.intents], "keywords": list(self.keywords)}


def features(text: str):
    """短中文问句用字符 1～3 元组，数字字母另外保留整词。训练和推理共用。"""
    clean = unicodedata.normalize("NFKC", text[:600]).lower()
    words = re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", clean)
    values = {}
    for word in words:
        if word.isascii():
            values[zlib.crc32(word.encode()) % DIM] = 1.25
            continue
        for n, weight in ((1, 0.75), (2, 1.0), (3, 0.7)):
            for i in range(len(word) - n + 1):
                values[zlib.crc32(word[i:i+n].encode()) % DIM] = weight
    idx = np.fromiter(values, dtype=np.int32)
    x = np.fromiter(values.values(), dtype=np.float32)
    return idx, x / max(float(np.linalg.norm(x)), 1e-8)


@lru_cache(maxsize=1)
def _weights():
    try:
        with np.load(MODEL, allow_pickle=False) as f:
            w = f["weights"].astype(np.float32)
            if list(f["classes"]) != list(INTENTS) or w.shape != (DIM, len(INTENTS)) or not np.isfinite(w).all():
                raise ValueError
            return w
    except (OSError, ValueError, KeyError):
        logging.getLogger(__name__).warning("问题分类器不可用，仍使用原问题检索")
        return None


def predict(text: str, weights: np.ndarray):
    idx, x = features(text)
    logits = np.einsum("i,ij->j", x, weights[idx])
    probs = np.exp(logits - logits.max())
    probs /= probs.sum()
    best, second = np.argsort(-probs)[:2]
    return list(INTENTS)[best], float(probs[best]), float(probs[best] - probs[second])


def confident(score, margin):
    return score >= _CONFIDENCE and margin >= _MARGIN


def analyze_query(query: str) -> QueryAnalysis:
    raw = unicodedata.normalize("NFKC", query[:600]).strip()
    weights = _weights()
    chosen = []
    if weights is not None:
        parts = [s.strip() for s in re.split(r"[。!?;，,\n]|同时|以及|另外", raw) if len(s.strip()) >= 3]
        for part in (parts or [raw])[:4]:
            label, score, margin = predict(part, weights)
            if label != "other" and confident(score, margin) and label not in chosen:
                chosen.append(label)
    keywords = tuple(t for t in query_terms(raw) if (len(t) > 1 or t.isdigit()) and t not in _STOP)[:12]
    schema = bool(_SCHEMA_QUESTION.search(raw))
    focus = "数据库 数据表 表结构 字段 表名".split() if schema else []
    focus.extend(t for word in keywords for t in _ALIASES.get(word, ()))
    future = bool(_FUTURE.search(raw))
    if future:
        focus.extend(("计划", "下一步", "展望"))
    focus.extend(t for label in chosen for t in INTENTS[label][1].split())
    expansion = tuple(dict.fromkeys(t for t in focus if t not in keywords))[:10]
    # 对拆词后容易丢掉限定字的短语（如“创新点”“平均时长”）保留原始连续表述。
    groups = re.split(r"什么|哪些|为什么|怎么|如何|多少|是否|根据|关于|有哪些|请问|[的了是在有和与或]|[^\w.+-]", raw.lower())
    phrases = tuple(dict.fromkeys(x for x in groups if 3 <= len(x) <= 32 and x not in _STOP))[:8]
    # “甲和乙分别采用什么技术”只把甲、乙作为并列要点，不能靠“技术”再补一段泛泛的介绍。
    comparison = re.split(r"分别|各为|各是", raw.lower(), maxsplit=1)
    topics = comparison[0] if _COORDINATOR.search(comparison[0]) else raw.lower()
    parts = _COORDINATOR.split(topics)[:5]
    aspects = tuple(frozenset(t for t in keywords if t in part and t not in ("分别", "对比", "比较"))
                    for part in parts)
    aspects = tuple(a for a in aspects if a)
    targets = frozenset()
    if len(comparison) > 1 or re.search(r"对比|比较", raw):
        targets = frozenset().union(*aspects)
    return QueryAnalysis(tuple(chosen), keywords, expansion, phrases, schema, frozenset(mentioned_groups(raw)),
                         targets, aspects if len(aspects) > 1 else (), future)
