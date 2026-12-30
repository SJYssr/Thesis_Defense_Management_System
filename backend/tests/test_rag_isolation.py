"""RAG 隔离/降级单测(D42/D43/D44/D45).

覆盖:
1. D42: 索引时无条件写 PostgreSQL embedding 降级副本(即使当前走 Redis 模式);
2. D43: 全局知识库(student_id IS NULL)在 PostgreSQL 降级路径与关键词路径都能命中;
3. D44: 向量命中他人 chunk 时, 回表 student 过滤必须把它挡掉(索引残留不串学生);
4. D45: 阶段报告按当前 cycle 取, 历史脏数据不再触发 MultipleResultsFound。
"""
import unittest
from typing import ClassVar
from unittest import mock

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.embedding.factory import EmbeddingFactory
from app.ai.llm.factory import LLMFactory, reset_ollama_probe_cache
from app.ai.rag.rag_service import RAGService
from app.ai.rag.retriever import HybridRetriever
from app.ai.vector.store import VectorStore, b64_to_vec, safe_document_types, vec_to_b64, vector_store
from app.core.config import settings
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIDocument, AIDocumentChunk
from app.models.business import GraduationCycle, OpeningReport

OWN, GLOBAL, OTHER = 21, None, 99

# 保留多句正文，覆盖真实索引和向量投影。
FILLER = ("本报告围绕毕业设计答辩管理系统的边界可信性展开论述, 覆盖提示注入防护、检索隔离、"
          "向量降级可用与计费完整四个维度, 并给出可复现的验收证据。")

class _NoCacheRedis:
    """断掉配置缓存, 让 get_all 每次落到本次测试的 sqlite 配置行(默认值)."""

    def get(self, *args, **kwargs):
        return None

    def setex(self, *args, **kwargs):
        return True

    def delete(self, *args, **kwargs):
        return 0


_AUTOINCREMENT_READY: set[type] = set()
_ID_SEQ: dict[type, int] = {}


def _enable_sqlite_autoincrement(model) -> None:
    """SQLite 下 BigInteger 主键不自增(PostgreSQL 侧由数据库序列生成), 这里补上 PostgreSQL 语义.

    被测服务代码在 PostgreSQL 里允许不传 id 建 AIDocument, 测试要跑在内存库上就必须还原这一点。
    """
    if model in _AUTOINCREMENT_READY:
        return
    _AUTOINCREMENT_READY.add(model)

    @event.listens_for(model, "before_insert")
    def _assign_pk(mapper, connection, target):  # noqa: ANN001
        if getattr(target, "id", None) is None:
            current = connection.execute(select(func.coalesce(func.max(model.id), 0))).scalar()
            # 同一次 flush 里的多行在 DB 侧还看不到彼此, 用内存计数器兜住
            nxt = max(int(current or 0), _ID_SEQ.get(model, 0)) + 1
            _ID_SEQ[model] = nxt
            target.id = nxt


class RagIsolationTest(unittest.TestCase):
    # 本类只验证检索/隔离口径, 不该依赖任何真实模型服务: 用 AI_TEST_MODE 把
    # 会话与向量一起钉成离线替身(P11 起 AI 配置只读数据库, 测试替身是唯一的环境开关)。
    OFFLINE_SETTINGS: ClassVar[dict[str, str]] = {"ai_test_mode": "mock"}

    def setUp(self):
        self._saved_settings = {k: getattr(settings, k) for k in self.OFFLINE_SETTINGS}
        for key, value in self.OFFLINE_SETTINGS.items():
            setattr(settings, key, value)
        # 断掉 system_config 的 Redis 缓存: 否则会读到这台机器上别的进程留下的旧配置
        patcher = mock.patch("app.shared.sysconfig.redis_client", _NoCacheRedis())
        patcher.start()
        self.addCleanup(patcher.stop)
        LLMFactory.reset()
        EmbeddingFactory.reset()
        reset_ollama_probe_cache()
        # StaticPool: 让 _search_postgresql 内部新建的 Session 与测试共用同一条内存库连接
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                                    poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        _enable_sqlite_autoincrement(AIDocument)
        _enable_sqlite_autoincrement(AIDocumentChunk)
        self.SessionFactory = sessionmaker(bind=self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        for key, value in self._saved_settings.items():
            setattr(settings, key, value)
        LLMFactory.reset()
        EmbeddingFactory.reset()
        reset_ollama_probe_cache()

    # ---------- 造数据 ----------

    def _add_chunk(self, cid: int, student_id: int | None, content: str, embedding: list[float] | None = None):
        emb = embedding or EmbeddingFactory.get().embed_one(content)
        scope = "GLOBAL" if student_id is None else "STUDENT"
        kind = "DEFENSE_RULE" if student_id is None else "THESIS"
        self.db.add(AIDocument(id=cid, student_id=student_id, scope=scope, document_type=kind, document_name=f"材料{cid}"))
        row = AIDocumentChunk(id=cid, document_id=cid, student_id=student_id, topic_id=None,
                              scope=scope, document_type=kind,
                              chunk_index=cid, section_title=f"章节{cid}", content=content,
                              token_count=len(content), embedding=vec_to_b64(emb))
        self.db.add(row)
        self.db.commit()
        return emb

    # ---------- D43 ----------

    def test_global_chunk_retrievable_in_postgresql_fallback(self):
        """全局 chunk(student_id IS NULL) 必须在 PostgreSQL 降级路径被检索到."""
        emb = EmbeddingFactory.get().embed_one("毕业设计状态机包含选题开题中期终期四个阶段")
        self._add_chunk(1, OWN, "本系统状态机包含选题开题中期终期四个阶段", emb)
        self._add_chunk(2, GLOBAL, "毕业设计答辩通用规范 迟到十分钟视为缺席", emb)
        self._add_chunk(3, OTHER, "他人私有论文 预算预测模型", emb)

        with mock.patch.object(VectorStore, "_probe_redis", return_value=False), \
                mock.patch("app.db.session.SessionLocal", self.SessionFactory):
            hits = [cid for cid, _ in vector_store.search(emb, OWN, None, top_k=5)]

        self.assertIn(1, hits, "本人 chunk 应命中")
        self.assertIn(2, hits, "D43: 全局 chunk 必须在降级路径命中")
        self.assertNotIn(3, hits, "他人 chunk 必须被过滤")

    def test_keyword_search_includes_global_chunk(self):
        self._add_chunk(1, OWN, "本系统的毕业设计状态机包含选题开题中期终期毕业材料五个阶段")
        self._add_chunk(2, GLOBAL, "毕业设计状态机与阶段流转的通用规范说明")
        self._add_chunk(3, OTHER, "无关内容 他人论文私有章节")

        retriever = HybridRetriever(self.db)
        hits = [cid for cid, _ in retriever.keyword_search("毕业设计状态机 阶段", OWN, None, top_k=10)]

        self.assertIn(2, hits, "D43: 关键词路径同样要覆盖全局 chunk")
        self.assertNotIn(3, hits)

    def test_inconsistent_scope_and_owner_are_excluded_from_both_indices(self):
        emb = self._add_chunk(1, OWN, "设计材料")
        self._add_chunk(2, GLOBAL, "设计材料", emb)
        self._add_chunk(3, OWN, "设计材料", emb)
        self.db.get(AIDocumentChunk, 1).scope = "GLOBAL"
        self.db.get(AIDocumentChunk, 2).scope = "STUDENT"
        self.db.commit()
        with mock.patch.object(VectorStore, "_probe_redis", return_value=False), \
                mock.patch("app.db.session.SessionLocal", self.SessionFactory):
            self.assertEqual([i for i, _ in vector_store.search(emb, OWN, None, 5)], [3])
            self.assertEqual(vector_store.search(emb, OWN, [], 5), [])
            self.assertEqual(vector_store.search(emb, OWN, None, 5, document_ids=[]), [])
            self.assertEqual(vector_store.search(emb, None, None, 5, document_ids=[1]), [])
        hits = HybridRetriever(self.db).keyword_search("设计材料", OWN, None, 5)
        self.assertEqual([i for i, _ in hits], [3])

    def test_parent_document_controls_general_recall_before_reranking(self):
        emb = self._add_chunk(1, OWN, "设计材料")
        self._add_chunk(2, GLOBAL, "设计材料", emb)
        self._add_chunk(3, OWN, "设计材料", emb)
        self._add_chunk(4, GLOBAL, "设计材料", emb)
        self.db.get(AIDocument, 1).student_id = OTHER
        self.db.get(AIDocument, 2).scope = "STUDENT"
        self.db.commit()
        with mock.patch.object(VectorStore, "_probe_redis", return_value=False), \
                mock.patch("app.db.session.SessionLocal", self.SessionFactory):
            self.assertEqual({i for i, _ in vector_store.search(emb, OWN, None)}, {3, 4})
        retriever = HybridRetriever(self.db)
        self.assertEqual({i for i, _ in retriever.keyword_search("设计材料", OWN, None)}, {3, 4})
        with mock.patch.object(vector_store, "search", return_value=[(i, 1) for i in range(1, 5)]), \
                mock.patch.object(retriever, "_apply_rerank", return_value=None) as rerank:
            self.assertEqual({hit.chunk_id for hit in retriever.retrieve("设计材料", OWN, None)}, {3, 4})
            self.assertEqual(set(rerank.call_args.args[2]), {3, 4})
            self.assertEqual([hit.chunk_id for hit in retriever.retrieve("设计材料", None, None)], [4])

    def test_redis_recall_requests_only_scores_and_parses_both_reply_shapes(self):
        store = VectorStore()
        for rows in ([1, b"rag:chunk:31", [b"__score", b"0.25"]],
                     [1, [b"rag:chunk:31", [b"__score", b"0.25"]]]):
            with self.subTest(rows=rows), mock.patch.object(store, "_probe_redis", return_value=True), \
                    mock.patch("app.ai.vector.store.redis_client.execute_command", return_value=rows) as search:
                self.assertEqual(store.search([1, 0], OWN, ["THESIS"], 1, document_ids=[9]), [(31, 0.75)])
                args = search.call_args.args
                pos = args.index("RETURN")
                self.assertEqual(args[pos + 1:pos + 3], ("1", "__score"))
                self.assertIn("@scope:{STUDENT}", args[2])

    def test_embedding_failure_preserves_keyword_and_provenance(self):
        self._add_chunk(1, OWN, "技术路线使用文本向量和混合检索。")
        self._add_chunk(2, OTHER, "技术路线使用文本向量和混合检索。")
        retriever = HybridRetriever(self.db)
        with mock.patch.object(EmbeddingFactory, "get", side_effect=RuntimeError("provider unavailable")):
            rows = retriever.retrieve("文本向量和混合检索", OWN, rerank=False)
            self.assertEqual([r.chunk_id for r in rows], [1])
            self.assertEqual(rows[0].extra["document_name"], "材料1")
            self.assertEqual(rows[0].extra["chunk_index"], 1)
            self.assertIn("keyword", rows[0].extra["channels"])
            self.assertNotIn("vector", rows[0].extra["channels"])
            self.assertEqual(retriever.details["vector"], "unavailable")
            with self.assertRaises(RuntimeError):
                retriever.retrieve("技术路线", OWN, strategy="vector")

    def test_intent_recall_stays_inside_explicit_material_selection(self):
        self._add_chunk(1, OWN, "测试结果和性能指标为每秒五千次。")
        self._add_chunk(2, OWN, "测试结果和性能指标为每秒四千次。")
        self._add_chunk(3, OTHER, "测试结果和性能指标为每秒三千次。")
        retriever = HybridRetriever(self.db, document_ids=[1])
        with mock.patch.object(vector_store, "search", return_value=[]):
            rows = retriever.retrieve("检索命中率是多少", OWN, rerank=False)
            self.assertEqual([r.chunk_id for r in rows], [1])
            self.assertIn("intent", rows[0].extra["channels"])
            self.assertEqual(retriever.details["analysis"]["intents"], ["实验数据"])
            self.assertEqual(retriever.retrieve("检索命中率是多少", OWN, strategy="keyword", rerank=False), [])

    def test_keyword_failure_keeps_only_valid_vector_hits(self):
        self._add_chunk(1, OWN, "中期程序")
        self._add_chunk(2, OTHER, "私有内容")
        retriever = HybridRetriever(self.db)
        with mock.patch.object(HybridRetriever, "keyword_search", side_effect=RuntimeError("keyword down")), \
                mock.patch.object(vector_store, "search", return_value=[(2, 1), (1, float("nan")), (1, .78), (1, .78)]):
            hits = retriever.retrieve("中期程序", OWN, rerank=False)
        self.assertEqual([r.chunk_id for r in hits], [1])
        self.assertEqual(retriever.details["keyword"], "unavailable")
        self.assertEqual(retriever.details["vector"], "hash")

    def test_regulations_are_global_even_for_student(self):
        from app.ai.agent.tools import AgentContext, _search_regulations

        self._add_chunk(1, OWN, "论文提交要求 个人内容")
        self._add_chunk(2, GLOBAL, "论文提交要求 校内规范")
        self._add_chunk(3, GLOBAL, "论文提交要求 待重新索引的旧片段")
        self.db.get(AIDocument, 2).index_status = "SUCCESS"
        self.db.get(AIDocument, 1).document_type = self.db.get(AIDocumentChunk, 1).document_type = "DEFENSE_RULE"
        self.db.commit()
        with mock.patch.object(vector_store, "search", return_value=[(1, 1.0), (2, .8), (3, .9)]):
            hits = _search_regulations(self.db, AgentContext(student_id=OWN), query="论文提交要求")
        self.assertEqual([r["chunk_id"] for r in hits], [2])

    # ---------- D44 ----------

    def test_other_students_chunk_never_leaks_on_vector_hit(self):
        self._add_chunk(1, OWN, "自己的论文 状态机设计说明")
        self._add_chunk(2, OTHER, "他人的私有论文 预算预测模型机密内容")

        retriever = HybridRetriever(self.db)
        with mock.patch.object(vector_store, "search", return_value=[(2, 0.91)]), \
                mock.patch.object(HybridRetriever, "keyword_search", return_value=[]):
            results = retriever.retrieve("状态机", OWN, None, top_k=5)

        self.assertEqual(results, [], "D44: 他人 chunk 的向量命中必须被回表过滤")

    def test_ranked_trimmed_to_rows_actually_fetched(self):
        self._add_chunk(1, OWN, "自己的论文 状态机设计说明")
        self._add_chunk(2, OTHER, "他人的私有论文 预算预测模型")

        retriever = HybridRetriever(self.db)
        with mock.patch.object(vector_store, "search", return_value=[(1, 0.9), (2, 0.5)]), \
                mock.patch.object(HybridRetriever, "keyword_search", return_value=[]):
            results = retriever.retrieve("状态机", OWN, None, top_k=5)

        self.assertEqual([r.chunk_id for r in results], [1], "ranked 必须裁剪为实际取到的行")
        self.assertTrue(all(r.chunk_id != 2 for r in results))

    # ---------- D42 ----------

    def test_index_always_writes_postgresql_embedding_copy(self):
        doc = AIDocument(id=1, student_id=OWN, document_type="THESIS", document_name="毕业论文",
                         scope="STUDENT", index_status="WAITING", version=1,
                         content_text=f"# 第一章 系统概述\n本系统采用分层架构实现答辩管理, {FILLER}\n\n"
                                      f"# 第二章 数据库设计\n核心表包括用户表、题目表与答辩轮次表, {FILLER}")
        self.db.add(doc)
        self.db.commit()

        stub = mock.Mock()
        stub.mode = "redis"  # 模拟当前走 Redis 模式
        with mock.patch("app.ai.rag.rag_service.vector_store", stub):
            RAGService(self.db).index_document(doc.id)

        rows = self.db.execute(
            select(AIDocumentChunk).where(AIDocumentChunk.document_id == doc.id)
        ).scalars().all()
        self.assertTrue(rows, "文档应被切分为若干 chunk")
        for row in rows:
            self.assertIsNotNone(row.embedding, "D42: Redis 模式下也必须写 PostgreSQL 降级副本")
            self.assertGreater(len(b64_to_vec(row.embedding)), 0)
        stub.upsert_chunk.assert_called()

    # ---------- D45 ----------

    _next_id = 100

    def _opening(self, student_id: int, cycle_id: int | None, title: str) -> OpeningReport:
        type(self)._next_id += 1  # BigInteger 主键在 SQLite 下不自增, 显式赋值
        return OpeningReport(id=type(self)._next_id, student_id=student_id, cycle_id=cycle_id,
                             topic_id=1, teacher_id=1, title=title,
                             research_background=f"{title}的背景说明。{FILLER}",
                             research_content=f"{title}的研究内容。{FILLER}",
                             technical_route=f"{title}的技术路线。{FILLER}",
                             status="APPROVED")

    def test_stage_reports_filtered_by_active_cycle(self):
        cycle = GraduationCycle(id=1, academic_year="2024-2025", student_id=OWN, status="ACTIVE")
        self.db.add(cycle)
        self.db.flush()

        self.db.add_all([
            self._opening(OWN, None, "旧学年开题报告"),          # 历史脏数据: cycle_id 为空
            self._opening(OWN, cycle.id, "当前学年开题报告"),
        ])
        self.db.commit()

        stub = mock.Mock()
        stub.mode = "postgresql"
        with mock.patch("app.ai.rag.rag_service.vector_store", stub):
            RAGService(self.db).index_stage_reports(OWN)  # 旧实现: MultipleResultsFound

        docs = self.db.execute(
            select(AIDocument).where(AIDocument.document_type == "OPENING_REPORT")
        ).scalars().all()
        self.assertEqual(len(docs), 1, "只索引当前 cycle 的报告")
        self.assertIn("当前学年开题报告", docs[0].content_text or "")

    def test_stage_reports_without_active_cycle_does_not_raise(self):
        """无 ACTIVE cycle 且存在多条同学年 APPROVED(cycle_id 为 NULL)时不得 500."""
        self.db.add_all([self._opening(OWN, None, "第一份开题"), self._opening(OWN, None, "第二份开题")])
        self.db.commit()

        stub = mock.Mock()
        stub.mode = "postgresql"
        with mock.patch("app.ai.rag.rag_service.vector_store", stub):
            RAGService(self.db).index_stage_reports(OWN)  # 不得抛 MultipleResultsFound

        docs = self.db.execute(
            select(AIDocument).where(AIDocument.document_type == "OPENING_REPORT")
        ).scalars().all()
        self.assertEqual(len(docs), 1)
        self.assertIn("第二份开题", docs[0].content_text or "", "取 id 最大的一条, 不静默 500")

    # ---------- D50(检索侧白名单) ----------

    def test_document_type_tag_whitelist(self):
        self.assertEqual(safe_document_types(["THESIS"]), ["THESIS"])
        self.assertEqual(safe_document_types(["THESIS", "THESIS"]), ["THESIS"])
        self.assertEqual(safe_document_types(["THESIS}}) @content:*"]), [])
        self.assertEqual(safe_document_types(["{THESIS}"]), [])
        self.assertEqual(safe_document_types(None), [])


if __name__ == "__main__":
    unittest.main()
