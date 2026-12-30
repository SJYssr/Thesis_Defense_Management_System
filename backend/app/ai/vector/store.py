"""向量存储: 优先 Redis Search(KNN/HNSW/TAG 过滤), 无 Search 模块时自动降级为 PostgreSQL 暴力余弦.

数据隔离(roadmap 三十/三十一章): 检索强制携带 student_id 过滤,
学生 A 的答辩检索绝不返回学生 B 的论文 Chunk(RAG 安全).
"""
import base64
import logging
import re
import time

import numpy as np
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from app.ai.embedding.factory import EmbeddingFactory
from app.db.redis import RedisKeys, redis_client
from app.models.ai import AIDocument, AIDocumentChunk
from app.models.enums import AIDocumentType

logger = logging.getLogger("app.ai.vector")

_TAG_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_ALLOWED_DOCUMENT_TYPES = frozenset(t.value for t in AIDocumentType)


def student_scope_filter(student_id: int | None, *, document_ids=None, include_global=False):
    """Only return chunks whose ownership, scope and type agree with the parent document."""
    chunk, doc = AIDocumentChunk, AIDocument
    parent = [doc.id == chunk.document_id, doc.scope == chunk.scope, doc.document_type == chunk.document_type,
              doc.student_id.is_not_distinct_from(chunk.student_id)]
    public = chunk.student_id.is_(None) & (chunk.scope == "GLOBAL")
    if include_global:
        public &= chunk.document_type.in_(("DEFENSE_RULE", "REFERENCE")) & chunk.topic_id.is_(None)
        parent.extend([doc.topic_id.is_not_distinct_from(chunk.topic_id), doc.index_status.in_(("SUCCESS", "PARTIAL")),
                       (doc.scope != "GLOBAL") | doc.cycle_id.is_(None)])
    parent_matches = select(doc.id).where(*parent).correlate(chunk).exists()
    if student_id is None:
        if document_ids is not None and not include_global:
            return false()
        return public & parent_matches
    private = (chunk.student_id == student_id) & (chunk.scope == "STUDENT")
    if document_ids is not None:
        private &= chunk.document_id.in_(document_ids)
        if not include_global:
            return private & parent_matches
    return or_(public, private) & parent_matches


def safe_document_types(values) -> list[str]:
    """RediSearch TAG 白名单过滤(D50): 只放行枚举内文档类型, 其余丢弃, 防查询语法注入."""
    out: list[str] = []
    for value in values or []:
        text = str(value)
        if text in _ALLOWED_DOCUMENT_TYPES and _TAG_RE.match(text) and text not in out:
            out.append(text)
    return out


def safe_student_tag(student_id: int | None) -> str:
    """TAG 数值标签白名单化: 非整数一律按全局库(0)处理."""
    if student_id is None:
        return "0"
    try:
        return str(int(student_id))
    except (TypeError, ValueError):
        return "0"


def vec_to_bytes(vec: list[float]) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def _parse_ftsearch_rows(rows: list) -> list[tuple[object, list]]:
    """兼容 FT.SEARCH 两种应答格式(不同 Redis 版本):
    扁平:  [total, key1, [f1, v1, ...], key2, [f2, v2, ...], ...]
    嵌套:  [total, [key1, [f1, v1, ...]], [key2, [f2, v2, ...]], ...]
    """
    entries = rows[1:] if len(rows) > 1 else []
    parsed: list[tuple[object, list]] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        if isinstance(entry, (list, tuple)):
            parsed.append((entry[0] if len(entry) > 0 else None, list(entry[1]) if len(entry) > 1 else []))
            i += 1
        else:
            key = entry
            fields: list = []
            if i + 1 < len(entries) and isinstance(entries[i + 1], (list, tuple)):
                fields = list(entries[i + 1])
            parsed.append((key, fields))
            i += 2
    return parsed


def vec_to_b64(vec: list[float]) -> str:
    return base64.b64encode(vec_to_bytes(vec)).decode()


def b64_to_vec(data: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(data), dtype=np.float32)


class VectorStore:
    """统一向量库接口(RediSearch HNSW 为主, PostgreSQL 余弦降级兜底)."""

    _PROBE_OK_TTL_SECONDS = 15.0

    def __init__(self):
        self._mode: str | None = None  # 仅记录最近一次探测结果用于日志
        self._redis_ok_at: float = 0.0

    @property
    def mode(self) -> str:
        """探测 RediSearch 能力, 失败即降级 PostgreSQL(D42); 正常态短时复用探测结果减少 FT.INFO 往返."""
        mode = "redis" if self._probe_redis() else "postgresql"
        if mode != self._mode:
            logger.info("Vector store mode: %s", mode)
        self._mode = mode
        return mode

    def _probe_redis(self) -> bool:
        now = time.monotonic()
        if self._mode == "redis" and (now - self._redis_ok_at) < self._PROBE_OK_TTL_SECONDS:
            return True
        ok = self._index_info() is not None
        if ok:
            self._redis_ok_at = now
        else:
            self._redis_ok_at = 0.0
        return ok

    def index_stats(self) -> dict:
        """读取 RediSearch 索引实时统计, 供 Super-Agent 运维诊断与健康检查使用."""
        info = self._index_info()
        if info is None:
            self._redis_ok_at = 0.0
            return {"mode": "postgresql", "index_name": RedisKeys.RAG_INDEX, "ready": False, "num_docs": 0}
        self._redis_ok_at = time.monotonic()
        parsed: dict[str, object] = {}
        if isinstance(info, (list, tuple)):
            for i in range(0, len(info) - 1, 2):
                k = info[i].decode("utf-8", errors="ignore") if isinstance(info[i], bytes) else str(info[i])
                v = info[i + 1]
                if k in ("num_docs", "num_records", "indexing", "percent_indexed", "hash_indexing_failures"):
                    if isinstance(v, bytes):
                        v = v.decode("utf-8", errors="ignore")
                    parsed[k] = v
        num_docs = int(float(parsed.get("num_docs") or parsed.get("num_records") or 0))
        return {
            "mode": "redis",
            "index_name": RedisKeys.RAG_INDEX,
            "ready": True,
            "num_docs": num_docs,
            "indexing": str(parsed.get("indexing", "0")) == "1",
            "percent_indexed": parsed.get("percent_indexed"),
        }

    def _index_info(self, expected_dimension: int | None = None):
        try:
            return redis_client.execute_command("FT.INFO", RedisKeys.RAG_INDEX)
        except Exception:
            pass
        try:
            dim = EmbeddingFactory.get().dim if expected_dimension is None else expected_dimension
            redis_client.execute_command(
                "FT.CREATE", RedisKeys.RAG_INDEX, "ON", "HASH", "PREFIX", "1", "rag:chunk:",
                "SCHEMA",
                "document_id", "TAG",
                "student_id", "TAG",
                "topic_id", "TAG",
                "document_type", "TAG",
                "scope", "TAG",
                "section", "TEXT",
                "content", "TEXT",
                "embedding", "VECTOR", "HNSW", "6", "TYPE", "FLOAT32", "DIM", dim, "DISTANCE_METRIC", "COSINE",
            )
        except Exception as exc:
            # Redis serializes FT.CREATE. Another cold-starting worker may have
            # won the race between our FT.INFO and FT.CREATE.
            if "index already exists" not in str(exc).lower():
                logger.warning("RediSearch 不可用: %s", exc)
                return None
        try:
            return redis_client.execute_command("FT.INFO", RedisKeys.RAG_INDEX)
        except Exception as exc:
            logger.warning("无法读取 Redis 向量索引结构: %s", exc)
            return None

    # ---------- 写入 ----------

    def check_dimension(self, expected: int) -> None:
        if expected <= 0:
            raise ValueError("数据库中保存的向量为空")
        info = self._index_info(expected)
        if info is None:
            raise RuntimeError("Redis 向量索引尚未就绪")
        # HSET itself succeeds even when RediSearch rejects an incompatible vector.
        attributes = info[info.index(b"attributes") + 1]
        for field in attributes:
            if b"VECTOR" in field and b"embedding" in field and b"dim" in field:
                if int(field[field.index(b"dim") + 1]) == expected:
                    return
        raise RuntimeError("Redis 向量索引维度与已保存向量不一致")

    def upsert_chunk(self, chunk_id: int, metadata: dict, embedding: list[float]) -> None:
        key = RedisKeys.RAG_CHUNK.format(chunk_id=chunk_id)
        redis_client.hset(key, mapping=self._chunk_mapping(metadata, embedding))

    def upsert_chunks(self, items: list[tuple[int, dict, list[float]]]) -> None:
        """批量流水线写入 Redis 向量哈希, 减少持锁期往返次数."""
        if not items:
            return
        import redis as redis_lib

        if not isinstance(redis_client, redis_lib.Redis):
            for chunk_id, metadata, embedding in items:
                self.upsert_chunk(chunk_id, metadata, embedding)
            return
        pipe = redis_client.pipeline(transaction=False)
        for chunk_id, metadata, embedding in items:
            pipe.hset(RedisKeys.RAG_CHUNK.format(chunk_id=chunk_id), mapping=self._chunk_mapping(metadata, embedding))
        pipe.execute()

    @staticmethod
    def _chunk_mapping(metadata: dict, embedding: list[float]) -> dict:
        return {
            "document_id": str(metadata.get("document_id") or 0),
            "student_id": str(metadata.get("student_id") or 0),
            "topic_id": str(metadata.get("topic_id") or 0),
            "document_type": metadata.get("document_type") or "",
            "scope": metadata.get("scope") or "STUDENT",
            "section": (metadata.get("section_title") or "")[:200],
            "content": metadata.get("content") or "",
            "embedding": vec_to_bytes(embedding),
        }

    def delete_chunks(self, chunk_ids: list[int]) -> None:
        if chunk_ids:
            redis_client.delete(*(RedisKeys.RAG_CHUNK.format(chunk_id=cid) for cid in chunk_ids))

    # ---------- 检索 ----------

    def search(self, query_embedding: list[float], student_id: int | None, document_types: list[str] | None,
               top_k: int = 8, *, document_ids: list[int] | None = None, include_global: bool = False) -> list[tuple[int, float]]:
        """返回 [(chunk_id, 相似度分数)], 分数越大越相似."""
        if document_types is not None and not safe_document_types(document_types):
            return []
        if document_ids is not None and (not document_ids or student_id is None):
            if not include_global:
                return []
            student_id, document_ids = None, None
        if self.mode == "redis":
            return self._search_redis(query_embedding, student_id, document_types, top_k, document_ids, include_global)
        return self._search_postgresql(query_embedding, student_id, document_types, top_k, document_ids, include_global)

    def _search_redis(self, query_embedding, student_id, document_types, top_k, document_ids, include_global=False):
        # 全局知识库 chunk 的 student_id 标签存为 0
        sid = safe_student_tag(student_id)
        public = "(@student_id:{0} @scope:{GLOBAL})"
        private = f"(@student_id:{{{sid}}} @scope:{{STUDENT}})"
        filter_parts = [public if student_id is None else f"({public}|{private})"]
        if document_ids is not None:
            docs = "@document_id:{" + "|".join(str(int(i)) for i in document_ids) + "}"
            filter_parts = [f"({public}|({private} {docs}))"] if include_global else [private, docs]
        types = "|".join(safe_document_types(document_types))
        if types:
            filter_parts.append(f"@document_type:{{{types}}}")
        query = "(" + " ".join(filter_parts) + f")=>[KNN {top_k} @embedding $BLOB AS __score]"
        try:
            rows = redis_client.execute_command(
                "FT.SEARCH", RedisKeys.RAG_INDEX, query,
                "PARAMS", "2", "BLOB", vec_to_bytes(query_embedding),
                "SORTBY", "__score", "RETURN", "1", "__score", "LIMIT", "0", str(top_k), "DIALECT", "2",
            )
        except Exception as exc:
            self._redis_ok_at = 0.0
            self._mode = "postgresql"
            logger.warning("Redis KNN 失败, 降级 PostgreSQL: %s", exc)
            return self._search_postgresql(query_embedding, student_id, document_types, top_k, document_ids, include_global)

        results = []
        for chunk_key, fields in _parse_ftsearch_rows(rows):
            if isinstance(chunk_key, bytes):
                chunk_key = chunk_key.decode()
            try:
                cid = int(chunk_key.rsplit(":", 1)[-1])
            except (ValueError, AttributeError):
                continue
            score = 1.0
            if fields:
                for i in range(0, len(fields) - 1, 2):
                    if fields[i] in (b"__score", "__score"):
                        try:
                            score = float(fields[i + 1])
                        except (TypeError, ValueError):
                            score = 1.0
            results.append((cid, 1.0 - score))  # cosine distance → similarity
        return results

    def _search_postgresql(self, query_embedding, student_id, document_types, top_k, document_ids, include_global=False):
        from app.db.session import SessionLocal

        q = np.asarray(query_embedding, dtype=np.float32)
        q_norm = np.linalg.norm(q)
        if q_norm == 0:
            return []
        db: Session = SessionLocal()
        try:
            conds = [AIDocumentChunk.embedding.is_not(None),
                     student_scope_filter(student_id, document_ids=document_ids, include_global=include_global)]
            types = safe_document_types(document_types)
            if types:
                conds.append(AIDocumentChunk.document_type.in_(types))
            rows = db.execute(select(AIDocumentChunk.id, AIDocumentChunk.embedding).where(*conds)).all()
            scored = []
            for cid, emb in rows:
                try:
                    vec = b64_to_vec(emb)
                except Exception:
                    continue
                v_norm = np.linalg.norm(vec)
                if v_norm == 0 or len(vec) != len(q):
                    continue
                similarity = float(np.dot(q, vec) / (q_norm * v_norm))
                scored.append((cid, similarity))
            scored.sort(key=lambda x: x[1], reverse=True)
            return scored[:top_k]
        finally:
            db.close()


vector_store = VectorStore()
