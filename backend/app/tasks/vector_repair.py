"""Redis can be rebuilt from committed SQL chunks without calling the embedding provider."""
import logging
from datetime import datetime

from sqlalchemy import select

from app.ai.rag.vector_projection import apply_projection
from app.db.session import SessionLocal
from app.models.ai import VectorProjectionJob
from app.tasks.celery_app import celery_app

logger = logging.getLogger("app.tasks.vector_repair")
BATCH_SIZE = 16


def repair_due_projections() -> int:
    # Skip jobs already being processed. Each job commits its own attempt before
    # the next one is claimed, so a worker crash cannot acknowledge later work.
    completed = 0
    more_due = False
    candidate = select(VectorProjectionJob.id).where(VectorProjectionJob.due_at <= datetime.now()).order_by(
        VectorProjectionJob.due_at, VectorProjectionJob.id).limit(1).with_for_update(skip_locked=True)
    with SessionLocal() as db:
        for _ in range(BATCH_SIZE):
            job_id = db.scalar(candidate)
            if job_id is None:
                break
            completed += int(apply_projection(db, job_id))
        else:
            # All attempts failed means the dependency may be down: leave retries to Beat.
            more_due = completed > 0 and db.scalar(candidate) is not None
    if more_due and repair_task is not None:
        try:
            repair_task.apply_async(retry=False, ignore_result=True)
        except Exception as exc:
            logger.warning("向量补建续投失败，等待定时重试 error=%s", type(exc).__name__)
    return completed


repair_task = (celery_app.task(repair_due_projections, name="tasks.repair_vector_projections", ignore_result=True)
               if celery_app is not None else None)


def schedule_full_rebuild() -> int:
    """Restore a lost Redis index from existing relational vectors in bounded batches."""
    from app.ai.rag.vector_projection import record_projection
    from app.models.ai import AIDocument

    last_id = 0
    scheduled = 0
    with SessionLocal() as db:
        while True:
            docs = db.scalars(select(AIDocument).where(AIDocument.id > last_id,
                              AIDocument.index_status.in_(("SUCCESS", "PARTIAL")), AIDocument.index_retry_at.is_(None),
                              AIDocument.chunk_count > 0)
                              .order_by(AIDocument.id).limit(64).with_for_update()).all()
            if not docs:
                break
            last_id = docs[-1].id
            pending = set(db.scalars(select(VectorProjectionJob.document_id).where(
                VectorProjectionJob.document_id.in_([doc.id for doc in docs]))))
            for doc in docs:
                doc.index_status = "PARTIAL"
                if doc.id not in pending:
                    record_projection(db, doc.id, [])
                    scheduled += 1
            db.commit()
    return scheduled


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="从已保存的关系库向量恢复 Redis 索引")
    parser.add_argument("--rebuild", action="store_true", required=True)
    parser.parse_args()
    print(f"已登记 {schedule_full_rebuild()} 份文档，等待后台重建")
