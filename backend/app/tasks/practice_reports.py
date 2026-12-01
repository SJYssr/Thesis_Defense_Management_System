"""Process committed practice reports one scoring or summary step at a time.

A FINISHED live session with report_status=pending is a durable queue item.
Workers claim an item in a short transaction, so provider I/O never happens
under the claim lock. A process/broker restart leaves committed work in PostgreSQL.
"""
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.models.ai import AIDefenseSession, AIDefenseTurn
from app.tasks.celery_app import CELERY_ENABLED, celery_app

logger = logging.getLogger("app.tasks.practice_reports")
TASK_NAME = "app.tasks.practice_reports.process_one"
ATTEMPT_LIMIT = 3
HARD_LIMIT_SECONDS = 600
LEASE_SECONDS = HARD_LIMIT_SECONDS + 60


def _pending():
    row = AIDefenseSession
    return (row.status == "FINISHED", row.live_request_id.is_not(None), row.report_status == "pending")


def claim_one(db: Session, now: datetime, session_id: int | None = None) -> tuple[int, str] | None:
    row = AIDefenseSession
    due = or_(row.report_lease_until.is_(None), row.report_lease_until <= now)
    stmt = select(row.id, row.report_attempts).where(*_pending(), due)
    if session_id is not None:
        stmt = stmt.where(row.id == session_id)
    candidate = db.execute(stmt.order_by(row.finished_at, row.id).limit(1)
                           .with_for_update(skip_locked=True)).one_or_none()
    if candidate is None:
        db.rollback()
        return None

    session_id, attempts = candidate
    # Compare-and-set on one primary key; concurrent scans may select the same row,
    # but a loser cannot steal an active lease or hold locks across unrelated reports.
    current = update(row).where(row.id == session_id, *_pending(), due, row.report_attempts == attempts)
    if attempts >= ATTEMPT_LIMIT:
        db.execute(current.values(report_status="failed", report_claim=None, report_lease_until=None))
        db.commit()
        return None

    token = str(uuid4())
    claimed = db.execute(current.values(report_claim=token, report_lease_until=now + timedelta(seconds=LEASE_SECONDS),
                                        report_attempts=attempts + 1)).rowcount
    db.commit()
    return (session_id, token) if claimed == 1 else None


def _release(db: Session, session_id: int, token: str, now: datetime, *, failed: bool) -> None:
    row = AIDefenseSession
    # End any read transaction before inspecting the claim (including under snapshot isolation).
    db.rollback()
    owns = (row.id == session_id, *_pending(), row.report_claim == token, row.report_lease_until > now)
    attempts = db.scalar(select(row.report_attempts).where(*owns))
    if attempts is None:
        db.rollback()
        return
    if failed:
        final_failure = attempts >= ATTEMPT_LIMIT
        retry_at = None if final_failure else now + timedelta(seconds=15 * (2 ** (attempts - 1)))
        values = {"report_status": "failed" if final_failure else "pending", "report_lease_until": retry_at}
    else:
        values = {"report_attempts": 0, "report_lease_until": None}
    db.execute(update(row).where(*owns).values(report_claim=None, **values))
    db.commit()


def notify_pending_report(session_id: int) -> None:
    """Wake a worker after commit. The pending row survives a failed publication."""
    if not CELERY_ENABLED or process_due_task is None:
        return
    try:
        process_due_task.apply_async(args=(session_id,), retry=False, ignore_result=True)
    except Exception as exc:
        logger.warning("答辩报告通知未投递，等待定时补发 session_id=%s error=%s", session_id, type(exc).__name__)


def process_one(session_factory: Callable[[], Session], clock: Callable[[], datetime] = datetime.now,
                *, session_id: int | None = None) -> bool:
    from app.ai.defense.service import DefenseService

    with session_factory() as db:
        job = claim_one(db, clock(), session_id)
        if job is None:
            return False
        session_id, token = job
        turn_id = None
        try:
            turn = AIDefenseTurn
            turn_id = db.scalar(select(turn.id).where(turn.session_id == session_id, turn.student_answer.is_not(None),
                                                       turn.total_score.is_(None)).order_by(turn.turn_no, turn.id).limit(1))
            db.rollback()
            service = DefenseService(db)
            if turn_id is not None:
                scored = service.score_live_turn(session_id, token, turn_id)
                if scored:
                    # The score and release of this exact claim committed atomically.
                    notify_pending_report(session_id)
                else:
                    _release(db, session_id, token, clock(), failed=False)
            else:
                service.build_live_report(session_id, token)
        except Exception as exc:  # Failed or uncommitted work is retried, without disclosing student content.
            logger.warning("模拟答辩后台报告失败 session_id=%s turn_id=%s error=%s",
                           session_id, turn_id, type(exc).__name__)
            _release(db, session_id, token, clock(), failed=True)
        return True


def dispatch_due_reports() -> int:
    from app.db.session import SessionLocal

    row = AIDefenseSession
    from app.tasks.celery_app import queue_has_backlog

    if queue_has_backlog("reports"):
        return 0
    with SessionLocal() as db:
        ids = list(db.scalars(select(row.id).where(*_pending(), or_(row.report_lease_until.is_(None),
                                 row.report_lease_until <= datetime.now())).order_by(row.finished_at, row.id).limit(32)))
    for session_id in ids:
        process_due_task.apply_async(args=(session_id,), expires=5)
    return len(ids)


def process_due_practice_report(session_id: int | None = None) -> bool:
    from app.db.session import SessionLocal

    return process_one(SessionLocal, session_id=session_id)


process_due_task = (celery_app.task(process_due_practice_report, name=TASK_NAME,
                                    time_limit=HARD_LIMIT_SECONDS, ignore_result=True, max_retries=0)
                    if celery_app is not None else None)


dispatch_reports_task = (celery_app.task(dispatch_due_reports, name="tasks.dispatch_due_reports", ignore_result=True)
                         if celery_app is not None else None)
