"""Recovery of a half-written or retired vector index from committed SQL data."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.rag.vector_projection import apply_projection, record_projection
from app.ai.vector.store import VectorStore, vec_to_b64
from app.db.base import Base
from app.models import all as _models  # noqa: F401
from app.models.ai import AIDocument, AIDocumentChunk, VectorProjectionJob


class ProjectionTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.db.close)
        self.doc = AIDocument(id=31, student_id=1, document_type="THESIS", scope="STUDENT",
                              index_status="PARTIAL", document_name="报告", chunk_count=2)
        self.db.add(self.doc)
        self.db.add_all([self.chunk(71), self.chunk(72)])
        self.job_id = record_projection(self.db, 31, [63])
        self.db.commit()

    def chunk(self, pk):
        return AIDocumentChunk(id=pk, document_id=31, student_id=1, document_type="THESIS", chunk_index=pk,
                               content="课题资料", embedding=vec_to_b64([1.0, 0.5]))

    def test_interrupted_hset_then_recovery_and_redelivery(self):
        cache = MagicMock()
        cache.upsert_chunk.side_effect = [None, ConnectionError()]
        self.assertFalse(apply_projection(self.db, self.job_id, cache))
        self.db.expire_all()
        job = self.db.get(VectorProjectionJob, self.job_id)
        self.assertEqual((1, [63]), (job.attempts, job.retired_ids))
        self.assertGreater(job.due_at, datetime.now())
        self.assertEqual("PARTIAL", self.doc.index_status)
        cache.reset_mock(side_effect=True)
        self.assertTrue(apply_projection(self.db, self.job_id, cache))
        self.assertEqual([71, 72], [args.args[0] for args in cache.upsert_chunk.call_args_list])
        cache.delete_chunks.assert_called_once_with([63])
        self.assertIsNone(self.db.get(VectorProjectionJob, self.job_id))
        self.assertEqual("SUCCESS", self.doc.index_status)
        self.assertTrue(apply_projection(self.db, self.job_id, cache))
        self.assertEqual(cache.upsert_chunk.call_count, 2)

    def test_rebuild_then_delete_before_stale_worker(self):
        cache = MagicMock()
        for row in self.db.scalars(select(AIDocumentChunk)):
            self.db.delete(row)
        self.db.delete(self.doc)
        tombstone = record_projection(self.db, 31, [71, 72])
        self.db.commit()
        cache.delete_chunks.side_effect = ConnectionError()
        self.assertFalse(apply_projection(self.db, tombstone, cache))
        self.assertTrue(self.db.get(VectorProjectionJob, tombstone))
        cache.reset_mock(side_effect=True)
        self.assertTrue(apply_projection(self.db, tombstone, cache))
        self.assertTrue(apply_projection(self.db, self.job_id, cache))
        self.assertEqual([[71, 72], [63]], [args.args[0] for args in cache.delete_chunks.call_args_list])
        cache.upsert_chunk.assert_not_called()

    def test_schema_mismatch_is_not_acknowledged(self):
        cache = VectorStore()
        with patch("app.ai.vector.store.redis_client") as redis:
            redis.execute_command.return_value = [b"attributes", [[b"identifier", b"embedding", b"type",
                                                                    b"VECTOR", b"dim", 4]]]
            self.assertFalse(apply_projection(self.db, self.job_id, cache))
            redis.hset.assert_not_called()
            self.assertEqual("PARTIAL", self.doc.index_status)
            redis.execute_command.return_value[-1][0][-1] = 2
            redis.hset.side_effect = ConnectionError()
            self.assertFalse(apply_projection(self.db, self.job_id, cache))
            self.assertEqual(2, self.db.get(VectorProjectionJob, self.job_id).attempts)

    def test_projection_input_and_job_rollback_together(self):
        self.db.delete(self.doc)
        next_job = record_projection(self.db, 31, [71, 72])
        self.db.rollback()
        self.assertIsNotNone(self.db.get(AIDocument, 31))
        self.assertIsNone(self.db.get(VectorProjectionJob, next_job))

    def test_cold_restore_uses_saved_dimension_and_checks_schema_even_when_creation_races(self):
        from redis.exceptions import ResponseError

        store = VectorStore()
        info = [b"attributes", [[b"identifier", b"embedding", b"type", b"VECTOR", b"dim", 2]]]
        for created in (b"OK", ResponseError("Index already exists")):
            with self.subTest(created=created), patch("app.ai.vector.store.EmbeddingFactory.get") as embed, \
                    patch("app.ai.vector.store.redis_client") as redis:
                embed.side_effect = AssertionError("恢复不应读取模型供应商")
                redis.execute_command.side_effect = [ResponseError("Unknown Index name"), created, info]
                store.check_dimension(2)
                calls = redis.execute_command.call_args_list
                self.assertEqual(["FT.INFO", "FT.CREATE", "FT.INFO"], [c.args[0] for c in calls])
                create = calls[1].args
                self.assertEqual(2, create[create.index("DIM") + 1])
                embed.assert_not_called()

    def _repair_dependencies(self):
        cache = MagicMock()
        self.enterContext(patch("app.tasks.vector_repair.SessionLocal", sessionmaker(self.engine)))
        self.enterContext(patch("app.tasks.vector_repair.BATCH_SIZE", 2))
        self.enterContext(patch("app.tasks.vector_repair.apply_projection",
                                side_effect=lambda db, job: apply_projection(db, job, cache)))
        publish = self.enterContext(patch("app.tasks.vector_repair.repair_task"))
        return cache, publish

    def test_full_successful_batch_notifies_once_only_while_more_work_is_due(self):
        from app.tasks.vector_repair import repair_due_projections

        record_projection(self.db, 201, [88])
        record_projection(self.db, 202, [89])
        self.db.commit()
        _, publish = self._repair_dependencies()
        self.assertEqual(2, repair_due_projections())
        publish.apply_async.assert_called_once_with(retry=False, ignore_result=True)
        self.assertEqual(1, repair_due_projections())
        self.assertEqual(0, repair_due_projections())
        publish.apply_async.assert_called_once()

    def test_all_failed_batch_and_full_batch_with_only_delayed_work_do_not_notify(self):
        from app.tasks.vector_repair import repair_due_projections

        for i in (1, 2):
            record_projection(self.db, 200 + i, [88 + i])
        self.db.commit()
        cache, publish = self._repair_dependencies()
        cache.delete_chunks.side_effect = ConnectionError
        self.assertEqual(0, repair_due_projections())
        publish.apply_async.assert_not_called()
        self.db.expire_all()
        jobs = self.db.scalars(select(VectorProjectionJob).order_by(VectorProjectionJob.id)).all()
        self.assertEqual([1, 1, 0], [job.attempts for job in jobs])
        jobs[0].due_at = datetime.now() - timedelta(seconds=1)
        jobs[1].due_at = datetime.now() + timedelta(hours=1)
        self.db.commit()
        cache.reset_mock(side_effect=True)
        self.assertEqual(2, repair_due_projections())
        publish.apply_async.assert_not_called()

    def test_retry_worker_skips_permanent_failures_and_recovers_stale_claims(self):
        from app.ai.llm.factory import AIServiceUnavailable
        from app.ai.rag.rag_service import RAGService
        from app.core.exceptions import FileException
        from app.tasks.dispatcher import index_due
        now = datetime.now()
        self.doc.index_status = "WAITING"
        self.db.commit()
        service = RAGService(self.db)
        with patch.object(service, "_replace_chunks", side_effect=AIServiceUnavailable("模型暂时不可用")) as work:
            with self.assertRaises(AIServiceUnavailable):
                service.index_document(31, only_due=True)
            self.assertIsNotNone(self.doc.index_retry_at)
            self.assertEqual("SKIPPED", service.index_document(31, only_due=True)["status"])
            work.assert_called_once()
        self.doc.index_status = "PROCESSING"
        self.doc.index_retry_at = now - timedelta(seconds=1)
        self.db.commit()
        self.assertEqual(31, self.db.scalar(select(AIDocument.id).where(index_due(now))))
        with patch.object(service, "_replace_chunks", side_effect=FileException("无效文件")):
            with self.assertRaises(FileException):
                service.index_document(31, only_due=True)
        self.assertEqual("FAILED", self.doc.index_status)
        self.assertIsNone(self.doc.index_retry_at)
        self.assertIsNone(self.db.scalar(select(AIDocument.id).where(index_due(now))))

    def test_lost_initial_message_is_dispatched_but_backed_up_queue_is_not_flooded(self):
        from app.tasks.dispatcher import dispatch_due_indexes

        self.doc.index_status = "WAITING"
        self.db.commit()
        with patch("app.db.session.SessionLocal", sessionmaker(self.engine)), \
                patch("app.tasks.celery_app.queue_has_backlog", side_effect=[False, True]), \
                patch("app.tasks.dispatcher.index_document_task") as task:
            self.assertEqual(1, dispatch_due_indexes())
            self.assertEqual(0, dispatch_due_indexes())
            task.apply_async.assert_called_once_with(args=(31,), expires=15)

    def test_keyword_only_rows_need_embedding_retry_not_a_projection(self):
        from app.tasks.vector_repair import schedule_full_rebuild

        self.doc.index_retry_at = datetime.now() + timedelta(minutes=1)
        for chunk in self.db.scalars(select(AIDocumentChunk)):
            chunk.embedding = None
        self.db.commit()
        cache = MagicMock()
        self.assertTrue(apply_projection(self.db, self.job_id, cache))
        cache.delete_chunks.assert_called_once_with([63])
        cache.upsert_chunk.assert_not_called()
        self.assertEqual("PARTIAL", self.doc.index_status)
        with patch("app.tasks.vector_repair.SessionLocal", sessionmaker(self.engine)):
            self.assertEqual(0, schedule_full_rebuild())
        self.assertIsNone(self.db.scalar(select(VectorProjectionJob)))

    def test_full_rebuild_reuses_pending_jobs(self):
        from app.tasks.vector_repair import schedule_full_rebuild

        self.db.delete(self.db.get(VectorProjectionJob, self.job_id))
        self.doc.index_status = "SUCCESS"
        self.db.commit()
        with patch("app.tasks.vector_repair.SessionLocal", sessionmaker(self.engine)):
            self.assertEqual(1, schedule_full_rebuild())
            self.assertEqual(0, schedule_full_rebuild())
        self.db.expire_all()
        self.assertEqual("PARTIAL", self.doc.index_status)
        self.assertEqual(1, len(self.db.scalars(select(VectorProjectionJob)).all()))
