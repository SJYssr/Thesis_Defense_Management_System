"""AI 模拟答辩与 RAG 检索跨学生材料严格隔离单测."""
import json
import unittest
from unittest import mock

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.defense.service import DefenseService
from app.ai.embedding.factory import EmbeddingFactory
from app.ai.llm.factory import LLMFactory
from app.ai.rag.bm25 import clear_cache as clear_bm25_cache
from app.ai.rag.rag_service import RAGService
from app.ai.vector.store import vec_to_b64, vector_store
from app.core.exceptions import BusinessException, ResourceNotFoundException
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIDefenseSession, AIDefenseTurn, AIDocument, AIDocumentChunk
from app.models.business import GraduationCycle, GraduationTopic, TopicSelection
from app.models.system import SysFile
from app.models.user import StudentProfile, SysUser, TeacherProfile


class _DummyEmbedder:
    dim = 4

    def embed_one(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.0, 0.0]


class AIDefenseCrossStudentIsolationTest(unittest.TestCase):
    def setUp(self):
        clear_bm25_cache()
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        for model in (AIDefenseSession, AIDefenseTurn):
            @event.listens_for(model, "before_insert")
            def _assign_pk(mapper, connection, target, _m=model):
                if getattr(target, "id", None) is None:
                    cur = connection.execute(select(func.coalesce(func.max(_m.id), 0))).scalar()
                    target.id = int(cur or 0) + 1

        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self.db: Session = self.Session()

        vec = vec_to_b64([1.0, 0.0, 0.0, 0.0])
        self.db.add_all([
            SysUser(id=1, username="t1", password_hash="x", real_name="张老师", role="TEACHER"),
            SysUser(id=2, username="s1", password_hash="x", real_name="学生甲", role="STUDENT"),
            SysUser(id=3, username="s2", password_hash="x", real_name="学生乙", role="STUDENT"),
            TeacherProfile(id=101, user_id=1, teacher_no="T001"),
            StudentProfile(id=201, user_id=2, student_no="S2026001"),
            StudentProfile(id=202, user_id=3, student_no="S2026002"),
            GraduationTopic(id=301, title="学生甲的分布式缓存系统", teacher_id=101, status="PUBLISHED"),
            GraduationTopic(id=302, title="学生乙的图像分割算法研究", teacher_id=101, status="PUBLISHED"),
            GraduationCycle(id=401, academic_year="2025-2026", student_id=201, topic_id=301, teacher_id=101, status="ACTIVE"),
            GraduationCycle(id=402, academic_year="2025-2026", student_id=202, topic_id=302, teacher_id=101, status="ACTIVE"),
            TopicSelection(id=501, student_id=201, topic_id=301, teacher_id=101, cycle_id=401, status="APPROVED", active_flag=1),
            TopicSelection(id=502, student_id=202, topic_id=302, teacher_id=101, cycle_id=402, status="APPROVED", active_flag=1),
            SysFile(id=601, original_name="甲的论文.md", stored_name="a.md", storage_path="a.md", size=512,
                    mime_type="text/markdown", uploader_id=2, business_type="AI_PRACTICE", business_id=401),
            SysFile(id=602, original_name="乙的论文.md", stored_name="b.md", storage_path="b.md", size=512,
                    mime_type="text/markdown", uploader_id=3, business_type="AI_PRACTICE", business_id=402),
            AIDocument(id=701, student_id=201, topic_id=301, cycle_id=401, document_type="PRACTICE_REPORT",
                       document_name="甲的论文.md", file_id=601, scope="STUDENT", index_status="SUCCESS", chunk_count=1),
            AIDocument(id=702, student_id=202, topic_id=302, cycle_id=402, document_type="PRACTICE_REPORT",
                       document_name="乙的论文.md", file_id=602, scope="STUDENT", index_status="SUCCESS", chunk_count=1),
            AIDocumentChunk(id=801, document_id=701, student_id=201, topic_id=301, scope="STUDENT",
                            document_type="PRACTICE_REPORT", chunk_index=0, section_title="核心架构",
                            content="本系统采用 ALPHA_REDIS_RING 一致性哈希分片实现高可用缓存，经压测吞吐量提升三倍，且在节点下线时通过虚拟节点自动重平衡流量。",
                            embedding=vec),
            AIDocumentChunk(id=802, document_id=702, student_id=202, topic_id=302, scope="STUDENT",
                            document_type="PRACTICE_REPORT", chunk_index=0, section_title="网络结构",
                            content="本文提出 BETA_UNET_ATTENTION 多尺度编码器用于医学影像肿瘤边缘分割，在公开临床数据集上的 Dice 系数稳定达到零点九一。",
                            embedding=vec),
        ])
        self.db.commit()

    def tearDown(self):
        clear_bm25_cache()
        self.db.close()
        self.engine.dispose()

    def test_practice_documents_and_retrieval_strictly_isolated_between_students(self):
        rag = RAGService(self.db)
        docs_s1 = rag.practice_documents(201)
        docs_s2 = rag.practice_documents(202)
        self.assertEqual([d.id for d in docs_s1], [701])
        self.assertEqual([d.id for d in docs_s2], [702])

        # 即使模拟向量库"越权/污染"把学生乙的 chunk 802 混进了学生甲的候选集，回表必须彻底拦截
        with mock.patch.object(EmbeddingFactory, "get", return_value=_DummyEmbedder()), \
                mock.patch.object(vector_store, "search", return_value=[(802, 0.99), (801, 0.85)]):
            hits_s1 = rag.retrieve_practice("BETA_UNET_ATTENTION 一致性哈希", 201, top_k=6)
        self.assertEqual([h.chunk_id for h in hits_s1], [801])
        self.assertTrue(all(h.document_id == 701 for h in hits_s1))

        # 学生乙用学生甲的专属关键词检索，绝不能召回学生甲的片段
        with mock.patch.object(EmbeddingFactory, "get", return_value=_DummyEmbedder()), \
                mock.patch.object(vector_store, "search", return_value=[(801, 0.99)]):
            hits_s2 = rag.retrieve_practice("ALPHA_REDIS_RING", 202, top_k=6)
        self.assertEqual(hits_s2, [])

    def test_student_cannot_generate_questions_using_another_students_document(self):
        svc = DefenseService(self.db)
        with self.assertRaisesRegex(BusinessException, "所选材料不可用于本次答辩"):
            svc._generation_sources(201, [702])

    def test_start_live_uses_only_own_materials_and_blocks_cross_student_session_access(self):
        svc = DefenseService(self.db)

        class _StudentBoundLLM:
            name = "fake-bound"

            def live_complete(self, system: str, prompt: str, **kwargs) -> str:
                # 若 prompt 中出现学生甲的内容则出甲的题，出现学生乙的则出乙的题；绝不交叉
                assert not ("ALPHA_REDIS_RING" in prompt and "BETA_UNET_ATTENTION" in prompt)
                if "ALPHA_REDIS_RING" in prompt:
                    return json.dumps({
                        "action": "next",
                        "id": 801,
                        "topic": "一致性哈希分片",
                        "quote": "一致性哈希分片实现高可用缓存，经压测吞吐量提升三倍，且在节点下线时通过虚拟节点自动重平衡流量。",
                        "question": "你在项目里为什么采用一致性哈希分片来实现高可用缓存？",
                    }, ensure_ascii=False)
                if "BETA_UNET_ATTENTION" in prompt:
                    return json.dumps({
                        "action": "next",
                        "id": 802,
                        "topic": "多尺度编码器",
                        "quote": "多尺度编码器用于医学影像肿瘤边缘分割，在公开临床数据集上的 Dice 系数稳定达到零点九一。",
                        "question": "你提出的多尺度编码器是怎样提升肿瘤边缘分割效果的？",
                    }, ensure_ascii=False)
                return json.dumps({}, ensure_ascii=False)

            complete = live_complete

        with mock.patch.object(LLMFactory, "get", return_value=_StudentBoundLLM()):
            res_s1 = svc.start_live(201, "req-s1-001", 3)
            res_s2 = svc.start_live(202, "req-s2-001", 3)

        self.assertTrue(res_s1["sources"])
        self.assertIn("一致性哈希分片", res_s1["question"])
        self.assertNotIn("多尺度编码器", res_s1["question"])
        self.assertTrue(all(s["document_id"] == 701 and s["chunk_id"] == 801 for s in res_s1["sources"]))

        self.assertTrue(res_s2["sources"])
        self.assertIn("多尺度编码器", res_s2["question"])
        self.assertNotIn("一致性哈希分片", res_s2["question"])
        self.assertTrue(all(s["document_id"] == 702 and s["chunk_id"] == 802 for s in res_s2["sources"]))

        # 学生甲不能读取或操作学生乙的答辩会话
        with self.assertRaises(ResourceNotFoundException):
            svc.session_detail(201, res_s2["session_id"])
        with self.assertRaises(ResourceNotFoundException):
            svc.get_report(201, res_s2["session_id"])

        # 无任何个人材料的新学生开答辩时应明确报错，绝不串用他人材料
        self.db.add_all([
            SysUser(id=4, username="s3", password_hash="x", real_name="学生丙", role="STUDENT"),
            StudentProfile(id=203, user_id=4, student_no="S2026003"),
            GraduationTopic(id=303, title="学生丙的课题", teacher_id=101, status="PUBLISHED"),
            GraduationCycle(id=403, academic_year="2025-2026", student_id=203, topic_id=303, teacher_id=101, status="ACTIVE"),
            TopicSelection(id=503, student_id=203, topic_id=303, teacher_id=101, cycle_id=403, status="APPROVED", active_flag=1),
        ])
        self.db.commit()
        with self.assertRaisesRegex(BusinessException, "尚无可读取的本人材料"):
            svc.start_live(203, "req-s3-001", 3)


if __name__ == "__main__":
    unittest.main()
