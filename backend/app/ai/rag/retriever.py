"""校内检索。原问题 BM25、向量和意图扩展词分别召回，回表核权后融合并按配置精排。"""
import logging
import math
from dataclasses import dataclass, field

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session, defer

from app.ai.document.splitter import FRAGMENT_SUFFIX, intact_body, search_preview
from app.ai.embedding.factory import EmbeddingFactory
from app.ai.llm.factory import LLMFactory, extract_json
from app.ai.prompts import resolve_system_prompt
from app.ai.rag.bm25 import BM25Index
from app.ai.rag.question import analyze_query, mentioned_groups, schema_evidence
from app.ai.rerank.factory import get_reranker
from app.ai.vector.store import safe_document_types, student_scope_filter, vector_store
from app.models.ai import AIDocument, AIDocumentChunk
from app.models.system import SysFile

logger = logging.getLogger("app.ai.rag")

# 降级原因只记一次(每进程/每种原因), 避免每个请求都刷一条 info
_LOGGED_FALLBACK: set[str] = set()


def _log_fallback_once(reason: str, message: str, *args) -> None:
    if reason in _LOGGED_FALLBACK:
        return
    _LOGGED_FALLBACK.add(reason)
    logger.info(message, *args)


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: int
    document_type: str
    section_title: str | None
    content: str
    score: float                       # 该路原始分 / RRF 融合分(保持既有语义)
    source: str = "vector"             # vector / keyword / vector+keyword
    extra: dict = field(default_factory=dict)
    rerank_score: float | None = None  # cross-encoder 相关性分, 未精排为 None
    stage: str = "fused"               # fused(默认占位) / reranked / fallback


def _valid_hits(hits, limit):
    """归一化各路返回。重复 ID 不得重复投票，异常分数不能参与排序。"""
    seen = set()
    rows = []
    for cid, value in hits:
        if cid in seen or not isinstance(cid, int) or not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        seen.add(cid)
        rows.append((cid, float(value)))
        if len(rows) >= limit:
            break
    return rows


def _fuse(routes, chunks, names, analysis, vector_kind):
    """分路计算加权倒数排名。词项强度仅在同一路归一，不把 BM25 与余弦相似度直接相加。"""
    scores = {}
    votes = {}
    for route, hits in routes.items():
        valid = [(cid, score) for cid, score in hits if cid in chunks and score > 0]
        if not valid:
            continue
        peak = max(score for _, score in valid)
        # 同一批向量高度接近时，微小的相似度差异不足以推翻有区分度的原词命中。
        spread = peak - min(score for _, score in valid)
        separation = min(1.0, 0.25 + 3 * spread) if len(valid) > 1 else 1.0
        for rank, (cid, raw) in enumerate(valid, 1):
            if route == "vector":
                # 模型没有明显相似信号时，不能让尾部向量挤掉原词精确匹配。
                weight = (0.65 if vector_kind == "hash" else 1.0) * separation * (0.4 + 0.6 * min(raw, 1.0))
            else:
                weight = (1.25 if route == "keyword" else 0.3) * (0.35 + 0.65 * raw / peak)
            scores[cid] = scores.get(cid, 0) + weight / (12 + rank)
            votes.setdefault(cid, []).append(route)
    for cid in scores:
        if votes[cid] == ["vector"]:
            continue  # 关键词服务关闭或未命中时保持单路向量顺序。
        heading = ((chunks[cid].section_title or "") + " " + names[cid]).lower()
        matches = sum(term in heading for term in analysis.keywords)
        content = chunks[cid].content.lower()
        exact = sum(phrase in content or phrase in heading for phrase in analysis.phrases)
        scores[cid] *= 1.0 + min(matches, 3) * 0.06 + min(exact, 2) * 0.2
        if analysis.schema and schema_evidence(content + " " + heading):
            scores[cid] *= 1.5
        if analysis.groups and analysis.groups.intersection(mentioned_groups(heading + " " + content)):
            scores[cid] *= 1.4
        if exact:
            votes[cid].append("phrase")
    return sorted(scores.items(), key=lambda row: (-row[1], row[0])), votes


def fetch_chunk_rows(db, candidate_ids, student_id, *, document_ids=None, document_types=None, current_only=True):
    """召回后、发送前都从数据库读取原句并核对归属。Redis 只提供候选编号。"""
    if not candidate_ids:
        return []
    if current_only and student_id is not None:
        from app.ai.rag.practice_sources import question_document_ids

        # 等待向量或回答时可能已更换论文、撤回报告或切换学年。只缩小本次候选范围。
        current = set(question_document_ids(db, student_id))
        document_ids = current if document_ids is None else current.intersection(document_ids)
    conds = [student_scope_filter(student_id, document_ids=document_ids, include_global=current_only)]
    if document_types is not None:
        conds.append(AIDocumentChunk.document_type.in_(safe_document_types(document_types)))
    records = db.execute(
        select(AIDocumentChunk, AIDocument.document_name, AIDocument.version)
        .join(AIDocument, AIDocument.id == AIDocumentChunk.document_id)
        .options(defer(AIDocumentChunk.embedding)).execution_options(populate_existing=True)
        .where(AIDocumentChunk.id.in_(candidate_ids), *conds, AIDocument.index_status != "FAILED",
               AIDocument.file_id.is_(None) | select(SysFile.id).where(
                   SysFile.id == AIDocument.file_id, SysFile.deleted_at.is_(None)).exists())
    )
    rows = [r for r in records if (r[0].content or "").strip()]
    if not current_only:
        return rows
    public = {c.document_id for c, _, _ in rows if c.scope == "GLOBAL"}
    if not public:
        return rows
    from app.ai.rag.practice_sources import indexable_file

    files = db.execute(select(AIDocument, SysFile).join(SysFile, SysFile.id == AIDocument.file_id)
                       .options(defer(AIDocument.content_text)).where(AIDocument.id.in_(public))
                       .execution_options(populate_existing=True))
    excluded = {d.id for d, file in files if not indexable_file(db, d, file)}
    return [r for r in rows if r[0].document_id not in excluded]


def readable_previews(db, chunks, student_id):
    """兼容固定字数重叠的既有索引。只读取同一授权文档、同一章节的相邻位置。"""
    previews, bodies, neighbors = {}, {}, set()
    for c in chunks:
        previews[c.id] = search_preview(c.content)
        title = c.section_title or ""
        body = c.content.removeprefix(f"[{title}] ")
        if c.chunk_index is None or title.endswith(FRAGMENT_SUFFIX) or len(body) < 16:
            continue
        bodies[c.id] = (c.document_id, c.chunk_index, title, body)
        if c.chunk_index > 0:
            neighbors.add((c.document_id, c.chunk_index - 1))
        if not body.endswith(("。", "！", "？", "；", "!", "?", ";")):
            neighbors.add((c.document_id, c.chunk_index + 1))
    if not neighbors:
        return previews

    model = AIDocumentChunk
    rows = db.execute(select(model.document_id, model.chunk_index, model.section_title, model.content).where(
        tuple_(model.document_id, model.chunk_index).in_(neighbors), student_scope_filter(student_id),
    ))
    nearby = {(doc, i, title or ""): text.removeprefix(f"[{title or ''}] ") for doc, i, title, text in rows}
    for cid, (doc, i, title, body) in bodies.items():
        safe = intact_body(body, nearby.get((doc, i - 1, title), ""), nearby.get((doc, i + 1, title), ""))
        if safe != body:
            previews[cid] = search_preview(safe)
    return previews


class HybridRetriever:
    """学生私有库 + 全局知识库双路检索(roadmap 三十一章)."""

    def __init__(self, db: Session, *, document_ids: list[int] | None = None, current_only: bool = False):
        self.db = db
        if current_only and document_ids is not None:
            raise ValueError("练习材料范围与当前课题问答不能混用")
        self.current_only = current_only
        self.document_ids = [] if current_only else document_ids
        self.details = {}

    # ---------- 查询重写 ----------

    def rewrite_query(self, query: str, history: list[dict] | None) -> str:
        if not history:
            return query
        try:
            recent = [
                {"role": str(h.get("role", "user"))[:16], "content": str(h.get("content", ""))[:300]}
                for h in history[-6:]
                if isinstance(h, dict) and h.get("content")
            ]
            if not recent:
                return query
            system = resolve_system_prompt(self.db, "QUERY_REWRITE")
            user = f"【历史对话】{recent}\n【最新问题】{query}\n请输出改写后的独立问题。"
            data = extract_json(LLMFactory.get().complete(system, user))
            rewritten = data.get("standalone_query")
            return rewritten.strip()[:500] if isinstance(rewritten, str) and rewritten.strip() else query
        except Exception:
            return query

    # ---------- 关键词检索(BM25 倒排) ----------

    def keyword_search(self, query: str, student_id: int | None, document_types: list[str] | None,
                       top_k: int = 10) -> list[tuple[int, float]]:
        """返回 [(chunk_id, BM25 分)], 分数降序.

        范围(student/全局 + 文档类型白名单)在索引构建时下推 SQL, 与向量侧同口径
        (D43/D44); settings.bm25_enabled=False 时返回空, 由调用方退化到单路召回。
        """
        if not query or not query.strip():
            return []
        index = BM25Index(self.db, student_id, document_types, document_ids=self.document_ids,
                          include_global=self.current_only)
        hits = index.search(query, top_k)
        if not hits:
            _log_fallback_once("keyword-empty", "BM25 关键词召回为空(索引为空或词面不匹配), 本查询退化为向量单路")
        return hits

    # ---------- 融合检索 ----------

    def retrieve(self, query: str, student_id: int | None, document_types: list[str] | None = None,
                 top_k: int = 6, rewrite: bool = False, history: list[dict] | None = None,
                 strategy: str = "hybrid", rerank: bool = True) -> list[RetrievedChunk]:
        """strategy: hybrid(RRF 融合) / vector(仅向量) / keyword(仅关键词), 供评测实验对比(roadmap 九十二章).

        rerank=True(默认)时三条策略都要过精排 —— 只精排 hybrid 会让
        "rerank 前后对照"混入策略差异, 评测结果不可比。
        """
        from app.core.config import settings

        self.details = {"vector": "disabled", "keyword": "disabled", "analysis": {"intents": [], "keywords": []}}
        if strategy not in ("hybrid", "vector", "keyword"):
            raise ValueError(f"未知检索策略: {strategy}")
        if not self.current_only and self.document_ids is not None and (not self.document_ids or student_id is None):
            return []
        if document_types is not None and not safe_document_types(document_types):
            return []
        query = query.strip()
        if not query or top_k < 1:
            return []
        if self.current_only:
            from app.ai.rag.practice_sources import question_document_ids

            self.document_ids = question_document_ids(self.db, student_id) if student_id is not None else []
        analysis = analyze_query(query)
        self.details["analysis"] = analysis.public()
        standalone = self.rewrite_query(query, history) if rewrite else query
        search_query = query if standalone == query else f"{query}\n{standalone}"
        recall = max(int(getattr(settings, "rerank_recall", 20) or 0), int(top_k))
        routes = {}
        if strategy in ("hybrid", "vector"):
            try:
                embedder = EmbeddingFactory.get()
                embedding = embedder.embed_one(search_query)
                if not len(embedding) or not all(math.isfinite(v) for v in embedding):
                    raise ValueError("无效向量")
                vector = vector_store.search(embedding, student_id, document_types, top_k=recall,
                                             document_ids=self.document_ids, include_global=self.current_only)
                routes["vector"] = _valid_hits(vector, recall)
                self.details["vector"] = "hash" if getattr(embedder, "name", "") == "local-hash" else "semantic"
            except Exception:
                if strategy == "vector":
                    raise
                self.details["vector"] = "unavailable"
                _log_fallback_once("vector-error", "向量召回不可用，本次保留校内关键词检索")
        if strategy in ("hybrid", "keyword") and settings.bm25_enabled:
            try:
                keyword = self.keyword_search(search_query, student_id, document_types, top_k=recall)
                routes["keyword"] = _valid_hits(keyword, recall)
                self.details["keyword"] = "enabled"
                if strategy == "hybrid" and analysis.terms:
                    extra = self.keyword_search(" ".join(analysis.terms), student_id, document_types, top_k=recall)
                    routes["intent"] = _valid_hits(extra, recall)
            except Exception:
                if strategy == "keyword" or not routes:
                    raise
                if "keyword" not in routes:
                    self.details["keyword"] = "unavailable"
                _log_fallback_once("keyword-error", "关键词或扩展词召回失败，保留其他校内检索结果")
        candidate_ids = {cid for hits in routes.values() for cid, _ in hits}
        if not candidate_ids:
            return []

        rows = fetch_chunk_rows(self.db, candidate_ids, student_id, document_ids=self.document_ids,
                                document_types=document_types, current_only=self.current_only)
        chunk_map = {row.id: row for row, _, _ in rows}
        names = {row.id: name for row, name, _ in rows}
        versions = {row.id: version for row, _, version in rows}
        if strategy == "hybrid":
            ranked, votes = _fuse(routes, chunk_map, names, analysis, self.details["vector"])
        else:
            ranked = [(cid, score) for cid, score in routes.get(strategy, []) if cid in chunk_map]
            votes = {cid: [strategy] for cid, _ in ranked}
        pool = ranked[:recall]
        if not pool:
            return []

        reranked = self._apply_rerank(search_query, pool, chunk_map, top_k) if rerank else None
        if reranked is None:
            keep = int(getattr(settings, "rerank_keep", 6) or 0)
            limit = top_k if keep <= 0 else min(keep, top_k)
            rows, stage, rerank_scores = pool[:max(limit, 1)], "fallback", {}
            if rerank:
                _log_fallback_once(
                    "rerank-unavailable",
                    "rerank 不可用(缺模型/缺依赖/显式关闭), 本进程检索按 RRF 顺序降级, 最终保留 %d 条",
                    limit,
                )
        else:
            # 精排仅改变顺序，保留原始融合分，便于独立核对两个阶段。
            fused_scores = dict(pool)
            rows = [(cid, fused_scores[cid]) for cid, _ in reranked]
            stage, rerank_scores = "reranked", dict(reranked)

        previews = readable_previews(self.db, [chunk_map[cid] for cid, _ in rows if cid in chunk_map], student_id)
        results = []
        for cid, fused in rows:
            c = chunk_map.get(cid)
            if c is None or not previews[cid]:
                continue
            results.append(RetrievedChunk(
                chunk_id=cid, document_id=c.document_id, document_type=c.document_type,
                section_title=c.section_title, content=previews[cid],
                score=round(fused, 6), source="+".join(votes[cid]),
                extra={"document_name": names[cid], "document_version": versions[cid],
                       "chunk_index": c.chunk_index, "channels": votes[cid],
                       "vector_kind": self.details["vector"]},
                rerank_score=(None if cid not in rerank_scores else round(rerank_scores[cid], 6)),
                stage=stage,
            ))
        return results

    # ---------- 精排 ----------

    def _apply_rerank(self, query: str, pool: list[tuple[int, float]], chunk_map: dict,
                      top_k: int) -> list[tuple[int, float]] | None:
        """对候选池做 cross-encoder 精排, 返回按精排分降序的 [(chunk_id, 精排分)].

        返回 None 表示"没有精排可用", 调用方按 fallback 走 —— 精排失败绝不上抛。
        """
        from app.core.config import settings

        keep = int(getattr(settings, "rerank_keep", 6) or 0)
        limit = min(keep, top_k) if keep > 0 else top_k
        try:
            reranker = get_reranker()
            if not getattr(reranker, "available", False):
                return None
            texts = [(chunk_map[cid].content or "")[:4000] for cid, _ in pool]
            scored = reranker.rerank(query, texts, top_k=limit)
            valid = _valid_hits(((idx, score) for idx, score in scored if isinstance(idx, int) and 0 <= idx < len(pool)), limit)
            if len(valid) < min(limit, len(pool)):
                return None
            return [(pool[idx][0], score) for idx, score in valid] or None
        except Exception:
            _log_fallback_once("rerank-error", "精排调用异常，本次按原召回顺序返回")
            return None
