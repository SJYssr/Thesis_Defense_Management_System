"""R3.2 测试: RAG 知识库文档切片(Chunk)透视与严格跨学生隔离."""
import json
import unittest
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.exceptions import ResourceNotFoundException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIDocument, AIDocumentChunk
from app.modules.ai.router import list_document_chunks


def _body(resp) -> dict:
    return json.loads(resp.body)


class AiDocumentChunksTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        now = datetime.now()
        self.db.add_all([
            AIDocument(
                id=1, student_id=20, document_type="THESIS", document_name="学生甲论文.pdf",
                scope="STUDENT", index_status="SUCCESS", chunk_count=2, indexed_at=now,
            ),
            AIDocument(
                id=2, student_id=None, document_type="DEFENSE_RULE", document_name="学院答辩规范.md",
                scope="GLOBAL", index_status="SUCCESS", chunk_count=1, indexed_at=now,
            ),
        ])
        self.db.add_all([
            AIDocumentChunk(
                id=10, document_id=1, student_id=20, scope="STUDENT", document_type="THESIS",
                chunk_index=0, section_title="第一章 绪论", content="本文研究基于 Redis HNSW 的混合检索架构。",
                token_count=24, vector_key="chunk:10", created_at=now,
            ),
            AIDocumentChunk(
                id=11, document_id=1, student_id=20, scope="STUDENT", document_type="THESIS",
                chunk_index=1, section_title="第三章 系统设计", content="采用 PostgreSQL 作为事务主库并保证强一致。",
                token_count=26, vector_key=None, created_at=now,
            ),
            AIDocumentChunk(
                id=12, document_id=2, student_id=None, scope="GLOBAL", document_type="DEFENSE_RULE",
                chunk_index=0, section_title="查重规范", content="本科毕业论文查重率原则上不超过 20%。",
                token_count=20, vector_key="chunk:12", created_at=now,
            ),
        ])
        self.db.commit()

        self.stu_a = CurrentUser(id=1, username="sa", real_name="甲同学", role="STUDENT", profile_id=20)
        self.stu_b = CurrentUser(id=2, username="sb", real_name="乙同学", role="STUDENT", profile_id=21)
        self.teacher = CurrentUser(id=3, username="t1", real_name="李导师", role="TEACHER", profile_id=10)
        self.admin = CurrentUser(id=4, username="admin", real_name="教务员", role="ADMIN", profile_id=None)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_chunks_pagination_search_and_isolation(self):
        # 1. 学生甲查看本人文档切片 + 关键词搜索
        res_all = _body(list_document_chunks(1, page=1, size=20, keyword=None, user=self.stu_a, db=self.db))["data"]
        self.assertEqual(res_all["total"], 2)
        self.assertEqual(res_all["items"][0]["section_title"], "第一章 绪论")
        self.assertTrue(res_all["items"][0]["vector_indexed"])
        self.assertFalse(res_all["items"][1]["vector_indexed"])

        res_kw = _body(list_document_chunks(1, page=1, size=20, keyword="PostgreSQL", user=self.stu_a, db=self.db))["data"]
        self.assertEqual(res_kw["total"], 1)
        self.assertEqual(res_kw["items"][0]["chunk_index"], 1)

        # 2. 跨学生越权与教师查看学生私有切片均返回 404
        with self.assertRaises(ResourceNotFoundException):
            list_document_chunks(1, page=1, size=20, keyword=None, user=self.stu_b, db=self.db)
        with self.assertRaises(ResourceNotFoundException):
            list_document_chunks(1, page=1, size=20, keyword=None, user=self.teacher, db=self.db)

        # 3. 教师与管理员均可查看全局规范文档切片
        res_global = _body(list_document_chunks(2, page=1, size=20, keyword=None, user=self.teacher, db=self.db))["data"]
        self.assertEqual(res_global["total"], 1)
        self.assertIn("20%", res_global["items"][0]["content"])
        res_admin = _body(list_document_chunks(1, page=1, size=20, keyword=None, user=self.admin, db=self.db))["data"]
        self.assertEqual(res_admin["total"], 2)


if __name__ == "__main__":
    unittest.main()
