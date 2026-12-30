"""真 BM25 关键词检索: jieba 分词 + rank_bm25 倒排打分.

替换 retriever 里旧的"拉 3000 行到 Python 算中文二元组重叠"实现, 三个理由:
1. 旧实现带 limit(3000), 召回被 id 前 3000 个 chunk 的窗口焊死, 大库直接漏检;
2. 旧打分是二元组重叠计数, 无 TF 饱和、无长度归一、无 IDF —— 常见二元组
   ("的实"/"实现") 与罕见专业词同权, 分数不可解释;
3. 中文按二元字符组切分会产生大量跨词噪声, jieba 搜索引擎模式按词切分才能
   让 "答辩流程" 真正命中 "答辩"; BM25 的 IDF 会自动压低常见词权重。

安全口径与向量侧完全一致(D43/D44): 建索引时套 student_scope_filter() 与
safe_document_types() 白名单, 学生 A 的索引里物理上不存在学生 B 的 chunk,
不存在 "召回越权 + 后置过滤" 的窗口期。

缓存: 索引按 (数据库绑定, student_id, document_types) 维度进程内 LRU; 每次检索
先用一条 COUNT/MAX 聚合探测指纹 (chunk 总数, max(id)), 指纹未变直接复用已建好的
倒排, 变了才重新取数建索引。指纹探测是单行聚合(走 id/student_id 索引), 比每次
重新 tokenize 全库便宜两个数量级。
"""
from __future__ import annotations

import logging
import re
import threading
import unicodedata
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass

import jieba
from rank_bm25 import BM25Okapi
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.vector.store import safe_document_types, student_scope_filter
from app.models.ai import AIDocumentChunk

# jieba 首次分词会往 stderr 打 "Building prefix dict ...", 库模块里统一压到 WARNING
jieba.setLogLevel(logging.WARNING)

logger = logging.getLogger("app.ai.rag.bm25")

_MAX_TOKEN_CHARS = 64
# rank_bm25 的小语料缺陷: 词普遍出现在多数文档时 IDF 为负(avg_idf<0 时它用
# eps*avg_idf 兜底, 兜出来还是负的), 整条查询的总分变负, 若按 "分数<=0 即未命中"
# 过滤, 词面明明命中的 chunk 会被全部丢掉(实测 3 篇语料查 "毕业设计状态机 阶段"
# 返回空, 直接违背 D43 的全局 chunk 可见性)。把非正 IDF 钳到正下限: 分数仍是
# BM25 量纲(TF 饱和 + 长度归一保留), 只保证"命中就不判负"。
_IDF_FLOOR = 1e-3
# 至少含一个中英文/数字字符才算有效词条, 纯标点与空白丢弃
_WORD_CHAR = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    """jieba 搜索引擎模式切词并归一(小写 + 去标点).

    用 lcut_for_search 而不是 lcut: 搜索引擎模式会把长词再切出子词
    ("毕业设计" -> "毕业"/"设计"/"毕业设计"), 查询侧与文档侧同时切, 中文短查询
    的召回明显好于精确模式。
    """
    if not text:
        return []
    tokens: list[str] = []
    for raw in jieba.lcut_for_search(unicodedata.normalize("NFKC", str(text))):
        token = raw.strip().lower()
        if not token or len(token) > _MAX_TOKEN_CHARS:
            continue
        if not _WORD_CHAR.search(token):
            continue
        tokens.append(token)
    return tokens


# 问句中的虚词、礼貌用语不应独自构成命中。保留否定词、单字技术词、数值和英文缩写。
_QUERY_FILLERS = frozenset(
    "的 了 是 为 和 与 或 在 有 着 过 也 都 而 及 吗 呢 吧 啊 我 你 他 她 这 那 其 该 它 请 能 从 到 中 对 "
    "如何 怎么 为什么 什么 哪些 哪个 这个 那个 还是 以及 哪里 是否 多少 有没有 是不是 怎么样 "
    "你们 我们 你能 能否 一下 帮忙 请问 帮我 我的 这些 可以 这篇 关于 什么样 "
    "what how which is are was were the of for an and or this that my your please".split()
)


def query_terms(query: str) -> list[str]:
    """只在查询侧过滤。重复提问或历史改写重复原词时，单个检索词只计一次。"""
    return list(dict.fromkeys(t for t in tokenize(query) if t not in _QUERY_FILLERS))


def _with_positive_idf(bm25: BM25Okapi) -> BM25Okapi:
    """把非正 IDF 钳到 _IDF_FLOOR(见 _IDF_FLOOR 注释), 就地修改后返回同一对象."""
    for word, value in list(bm25.idf.items()):
        if value <= 0:
            bm25.idf[word] = _IDF_FLOOR
    return bm25


@dataclass
class _IndexEntry:
    """一份已建好的倒排: chunk_id 顺序与 BM25 语料行下标一一对应."""

    chunk_ids: list[int]
    bm25: BM25Okapi | None
    fingerprint: tuple[int, int]
    document_count: int


# 完成的索引按容量淘汰，进行中的构建只在请求结束前占用登记项。
_CACHE: OrderedDict[tuple, _IndexEntry] = OrderedDict()
_BUILDS: dict[tuple, Future[_IndexEntry]] = {}
_CACHE_LOCK = threading.Lock()


def clear_cache() -> None:
    """清空进程内索引缓存(单测/索引重建后手工失效用)."""
    with _CACHE_LOCK:
        _CACHE.clear()
        _BUILDS.clear()  # 失效前开始的构建仍可完成，但不得写回缓存。


def cache_size() -> int:
    with _CACHE_LOCK:
        return len(_CACHE)


class BM25Index:
    """按 (student_id, document_types) 维度构建的 BM25 索引.

    student_id/document_types 在构造时确定(即索引维度), search 只吃查询与 top_k。
    """

    def __init__(self, db: Session, student_id: int | None = None,
                 document_types: list[str] | None = None, *, document_ids: list[int] | None = None, include_global=False):
        self.db = db
        self.student_id = student_id
        self.document_types = None if document_types is None else tuple(sorted(set(safe_document_types(document_types))))
        # 可观测性: 建索引(全量取数)的次数, 单测据此断言缓存是否真的命中
        self.build_count = 0
        self.include_global = include_global
        self.document_ids = None if document_ids is None else tuple(sorted(set(document_ids)))

    # ---------- 维度与过滤 ----------

    @property
    def key(self) -> tuple:
        sid = int(self.student_id) if self.student_id is not None else None
        return (self.db.get_bind(), sid, self.document_types, self.document_ids, self.include_global)

    def _conds(self) -> list:
        conds = [student_scope_filter(self.student_id, document_ids=self.document_ids, include_global=self.include_global)]
        if self.document_types is not None:
            conds.append(AIDocumentChunk.document_type.in_(self.document_types))
        return conds

    def _probe(self, conds: list) -> tuple[int, int]:
        """失效指纹: (chunk 总数, max(id)) —— 新增/删除/重建索引都会改变它."""
        row = self.db.execute(
            select(func.count(AIDocumentChunk.id), func.coalesce(func.max(AIDocumentChunk.id), 0)).where(*conds)
        ).one()
        return (int(row[0] or 0), int(row[1] or 0))

    def _load_rows(self, conds: list):
        """索引构建期唯一的一次全量取数(只取必要列, 单测 monkeypatch 计数)."""
        return self.db.execute(
            select(AIDocumentChunk.id, AIDocumentChunk.content)
            .where(*conds)
            .order_by(AIDocumentChunk.id)
        ).all()

    # ---------- 构建与缓存 ----------

    def _build(self, conds: list) -> _IndexEntry:
        rows = self._load_rows(conds)
        self.build_count += 1
        chunk_ids: list[int] = []
        corpus: list[list[str]] = []
        total_tokens = 0
        for cid, content in rows:
            tokens = tokenize(content or "")
            total_tokens += len(tokens)
            chunk_ids.append(int(cid))
            corpus.append(tokens)
        # rank_bm25 在 avgdl=0(全空语料)时会除零, 空语料直接留 None
        bm25 = _with_positive_idf(BM25Okapi(corpus)) if corpus and total_tokens > 0 else None
        logger.info("BM25 索引重建: scope=%s types=%s chunks=%d tokens=%d",
                    self.student_id, self.document_types or "*", len(chunk_ids), total_tokens)
        # 探测与读取之间可能有新提交，缓存指纹应取自实际建索引的行。
        fingerprint = (len(chunk_ids), chunk_ids[-1] if chunk_ids else 0)
        return _IndexEntry(chunk_ids=chunk_ids, bm25=bm25, fingerprint=fingerprint,
                           document_count=len(chunk_ids))

    def _get_entry(self) -> _IndexEntry | None:
        from app.core.config import settings

        conds = self._conds()
        key = self.key
        limit = max(1, int(getattr(settings, "bm25_cache_size", 8) or 1))
        while True:
            fingerprint = self._probe(conds)
            with _CACHE_LOCK:
                cached = _CACHE.get(key)
                if cached is not None and cached.fingerprint == fingerprint:
                    _CACHE.move_to_end(key)
                    return cached
                pending = _BUILDS.get(key)
                if pending is None:
                    pending = Future()
                    _BUILDS[key] = pending
                    break
            # 即使并发请求使成品被 LRU 淘汰，等待同一构建的调用仍可直接取回结果。
            entry = pending.result()
            if entry.fingerprint == fingerprint:
                return entry

        try:
            entry = self._build(conds)
            with _CACHE_LOCK:
                if _BUILDS.get(key) is pending:
                    _CACHE[key] = entry
                    _CACHE.move_to_end(key)
                    while len(_CACHE) > limit:
                        _CACHE.popitem(last=False)
            pending.set_result(entry)
            return entry
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        finally:
            with _CACHE_LOCK:
                if _BUILDS.get(key) is pending:
                    del _BUILDS[key]

    # ---------- 检索 ----------

    def search(self, query: str, top_k: int | None = None) -> list[tuple[int, float]]:
        """返回 [(chunk_id, BM25 原始分)], 按分数降序; 未命中(分数<=0)不返回."""
        from app.core.config import settings

        if not getattr(settings, "bm25_enabled", True):
            return []
        text = (query or "").strip()
        if not text:
            return []
        limit = int(top_k if top_k is not None else getattr(settings, "bm25_top_k", 20))
        if limit <= 0:
            return []
        tokens = query_terms(text)
        if not tokens:
            return []
        entry = self._get_entry()
        if entry is None or entry.bm25 is None:
            return []
        scores = entry.bm25.get_scores(tokens)
        hits = [(cid, float(score)) for cid, score in zip(entry.chunk_ids, scores) if float(score) > 0.0]
        # 分数降序, 同分按 id 升序保证跨进程/跨批次可复现
        hits.sort(key=lambda item: (-item[1], item[0]))
        return hits[:limit]


def bm25_search(db: Session, query: str, student_id: int | None = None,
                document_types: list[str] | None = None, top_k: int | None = None) -> list[tuple[int, float]]:
    """一次性检索入口(便于不持有索引对象的调用点使用)."""
    return BM25Index(db, student_id, document_types).search(query, top_k)
