"""学生知识库文档删除接口单测."""
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.vector.store import vector_store
from app.core.exceptions import BusinessException
from app.core.permissions import CurrentUser, require_student
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIDocument, AIDocumentChunk, VectorProjectionJob
from app.models.system import SysFile
from app.modules.ai import router as ai_router_module
from fastapi.responses import JSONResponse


class AIDocumentDeleteTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self.db: Session = self.Session()
        self.db.add_all([
            SysFile(id=10, original_name="draft.md", stored_name="draft.md", storage_path="2026/12/draft.md", size=1024,
                    mime_type="text/markdown", business_type="AI_PRACTICE", business_id=1),
            SysFile(id=11, original_name="formal_thesis.pdf", stored_name="formal.pdf", storage_path="2026/12/formal.pdf", size=2048,
                    mime_type="application/pdf", business_type="GRADUATION_MATERIAL", business_id=99),
            AIDocument(id=1, student_id=201, document_name="练习草稿.md", document_type="PRACTICE_REPORT",
                       file_id=10, scope="STUDENT", index_status="SUCCESS", chunk_count=2),
            AIDocument(id=2, student_id=201, document_name="正式论文.pdf", document_type="THESIS",
                       file_id=11, scope="STUDENT", index_status="SUCCESS", chunk_count=1),
            AIDocument(id=3, student_id=202, document_name="他人论文.pdf", document_type="THESIS",
                       scope="STUDENT", index_status="SUCCESS", chunk_count=1),
            AIDocument(id=4, student_id=None, document_name="答辩规范.pdf", document_type="DEFENSE_RULE",
                       scope="GLOBAL", index_status="SUCCESS", chunk_count=1),
            AIDocument(id=5, student_id=201, document_name="索引中文档.md", document_type="PRACTICE_REPORT",
                       scope="STUDENT", index_status="PROCESSING", chunk_count=0),
            AIDocumentChunk(id=101, document_id=1, student_id=201, scope="STUDENT",
                            document_type="PRACTICE_REPORT", chunk_index=0, content="片段一"),
            AIDocumentChunk(id=102, document_id=1, student_id=201, scope="STUDENT",
                            document_type="PRACTICE_REPORT", chunk_index=1, content="片段二"),
            AIDocumentChunk(id=103, document_id=2, student_id=201, scope="STUDENT",
                            document_type="THESIS", chunk_index=0, content="正式论文片段"),
        ])
        self.db.commit()

        self.app = FastAPI()

        @self.app.exception_handler(BusinessException)
        async def _biz_handler(_, exc: BusinessException):
            return JSONResponse(status_code=400, content={"code": exc.code, "message": exc.message, "data": None})

        self.app.include_router(ai_router_module.router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.app.dependency_overrides[require_student] = lambda: CurrentUser(
            id=2, username="s1", real_name="王小明", role="STUDENT", profile_id=201)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_delete_own_practice_document_cleans_chunks_vectors_and_practice_file_owner(self):
        deleted_vecs: list[list[int]] = []
        with mock.patch.object(vector_store, "delete_chunks", side_effect=lambda ids: deleted_vecs.append(list(ids))):
            resp = self.client.delete("/api/v1/ai/documents/1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["deleted_chunks"], 2)
        self.assertIsNone(self.db.get(AIDocument, 1))
        self.assertEqual(self.db.scalars(select(AIDocumentChunk).where(AIDocumentChunk.document_id == 1)).all(), [])
        self.assertEqual(deleted_vecs, [[101, 102]])
        # AI_PRACTICE 文件解除归属以便 GC，投影任务已核销
        sf = self.db.get(SysFile, 10)
        self.assertIsNone(sf.business_type)
        self.assertEqual(self.db.scalars(select(VectorProjectionJob)).all(), [])

    def test_delete_own_formal_thesis_doc_preserves_formal_sysfile_owner(self):
        with mock.patch.object(vector_store, "delete_chunks"):
            resp = self.client.delete("/api/v1/ai/documents/2")
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self.db.get(AIDocument, 2))
        # 正式毕业材料文件的 business_type 不得被修改
        sf = self.db.get(SysFile, 11)
        self.assertEqual(sf.business_type, "GRADUATION_MATERIAL")

    def test_reject_other_student_global_and_processing_documents(self):
        r_other = self.client.delete("/api/v1/ai/documents/3")
        self.assertEqual(r_other.status_code, 400)
        self.assertIsNotNone(self.db.get(AIDocument, 3))

        r_global = self.client.delete("/api/v1/ai/documents/4")
        self.assertEqual(r_global.status_code, 400)
        self.assertIsNotNone(self.db.get(AIDocument, 4))

        r_busy = self.client.delete("/api/v1/ai/documents/5")
        self.assertEqual(r_busy.status_code, 400)
        self.assertEqual(r_busy.json()["code"], 40900)
        self.assertIsNotNone(self.db.get(AIDocument, 5))


if __name__ == "__main__":
    unittest.main()
