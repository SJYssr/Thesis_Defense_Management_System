"""Durable Redis projection of SQL-owned document chunks."""
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.vector.store import VectorStore, b64_to_vec, vector_store
from app.models.ai import AIDocument, AIDocumentChunk, VectorProjectionJob

logger = logging.getLogger("app.ai.rag.projection")


def record_projection(db: Session, document_id: int, retired_ids: list[int]) -> int:
    job = VectorProjectionJob(document_id=document_id, retired_ids=retired_ids)
    db.add(job)
    db.flush()
    return job.id


def apply_projection(db: Session, job_id: int, store: VectorStore = vector_store) -> bool:
    # SQL owns both the input and the tombstones. Re-read after taking the document
    # lock: an old or redelivered job must project the latest committed chunk set.
    job = db.get(VectorProjectionJob, job_id, with_for_update=True, populate_existing=True)
    if job is None:
        db.commit()
        return True
    doc = db.get(AIDocument, job.document_id, with_for_update=True, populate_existing=True)
    try:
        if job.retired_ids:
            still_in_use = set(db.scalars(select(AIDocumentChunk.id).where(AIDocumentChunk.id.in_(job.retired_ids))))
            retired = [cid for cid in job.retired_ids if cid not in still_in_use]
            if retired:
                store.delete_chunks(retired)
        if doc is not None:
            chunks = db.scalars(select(AIDocumentChunk).where(AIDocumentChunk.document_id == doc.id)
                                .order_by(AIDocumentChunk.id).execution_options(yield_per=64))
            dimension = None
            batch: list[tuple[int, dict, list[float]]] = []
            batch_upsert = getattr(store, "upsert_chunks", None)
            for chunk in chunks:
                embedding = b64_to_vec(chunk.embedding)
                if dimension is None:
                    dimension = len(embedding)
                    store.check_dimension(dimension)
                elif dimension != len(embedding):
                    raise ValueError("同一文档的向量维度不一致")
                metadata = {"document_id": doc.id, "student_id": chunk.student_id, "topic_id": chunk.topic_id,
                            "document_type": chunk.document_type, "scope": chunk.scope,
                            "section_title": chunk.section_title, "content": chunk.content}
                if callable(batch_upsert):
                    batch.append((chunk.id, metadata, embedding))
                    if len(batch) >= 64:
                        batch_upsert(batch)
                        batch.clear()
                else:
                    store.upsert_chunk(chunk.id, metadata, embedding)
            if batch and callable(batch_upsert):
                batch_upsert(batch)
    except Exception as exc:
        job.attempts += 1
        delay = min(300, 5 * (2 ** min(job.attempts - 1, 6)))
        job.due_at = datetime.now() + timedelta(seconds=delay)
        db.commit()
        logger.warning("向量投影等待重试 job_id=%d error=%s", job_id, type(exc).__name__)
        return False
    if doc is not None and doc.index_status == "PARTIAL":
        doc.index_status = "SUCCESS"
    db.delete(job)
    db.commit()
    return True
