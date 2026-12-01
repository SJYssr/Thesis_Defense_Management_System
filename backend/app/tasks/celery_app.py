"""Celery 任务定义: 文档索引等重任务由 Worker 执行(roadmap 三十二章).

开发模式(CELERY_ENABLED=false)时 dispatcher 直接同步执行, 无需启动 Worker.
"""
import logging

logger = logging.getLogger("app.tasks")

try:
    from celery import Celery
    from celery.schedules import crontab
    from celery.signals import worker_process_init
    from kombu import Queue
    from kombu.utils.url import as_url

    from app.core.config import settings

    def _redis_url(db: int) -> str:
        return as_url("redis", settings.redis_host, settings.redis_port,
                      password=settings.redis_password, path=str(db))

    celery_app = Celery(
        "graduation",
        broker=_redis_url(settings.redis_db + 1),
        backend=_redis_url(settings.redis_db + 2),
    )
    celery_app.conf.update(
        task_track_started=True, task_time_limit=1800, timezone="Asia/Shanghai",
        worker_prefetch_multiplier=1,
        task_queues=(Queue("index"), Queue("reports"), Queue("maintenance")),
        task_default_queue="maintenance",
        task_routes={
            "tasks.index_document": {"queue": "index"},
            "tasks.repair_vector_projections": {"queue": "index"},
            "app.tasks.practice_reports.process_one": {"queue": "reports"},
        },
        imports=("app.tasks.dispatcher", "app.tasks.risk_scan", "app.tasks.file_gc", "app.tasks.practice_reports",
                 "app.tasks.vector_repair"),
    )
    # 每日 01:00 逾期风险扫描(roadmap 八十六章); 由唯一的 beat 进程调度
    celery_app.conf.beat_schedule = {
        "practice-report-queue": {
            "task": "tasks.dispatch_due_reports",
            "schedule": 5.0,
            "options": {"expires": 5},
        },
        "retry-document-indexing": {
            "task": "tasks.dispatch_due_indexes",
            "schedule": 15.0,
            "options": {"expires": 15},
        },
        "repair-vector-projections": {
            "task": "tasks.repair_vector_projections",
            "schedule": 15.0,
            "options": {"expires": 15},
        },
        "daily-overdue-risk-scan": {
            "task": "app.tasks.risk_scan.daily_scan",
            "schedule": crontab(hour=1, minute=0),
        },
        # 每日 02:30 孤儿文件清理(P9-B), 错开 01:00 的逾期扫描; 实删(dry_run=False)
        "daily-file-gc": {
            "task": "app.tasks.file_gc.daily_gc",
            "schedule": crontab(hour=2, minute=30),
        },
    }

    @worker_process_init.connect
    def _reset_forked_pools(**_kwargs):
        """prefork 子进程启动后重置父进程继承的数据库与 Redis 连接池, 避免跨进程套接字串流."""
        try:
            from app.db.session import engine

            engine.dispose()
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker_process_init 重置数据库池失败: %s", exc)
        try:
            from app.db.redis import redis_client

            redis_client.connection_pool.disconnect()
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker_process_init 重置 Redis 池失败: %s", exc)

    CELERY_AVAILABLE = True
except Exception:  # celery 未安装或 Redis 不可用
    celery_app = None
    CELERY_AVAILABLE = False

# 开发模式默认同步执行, 避免本地必须起 Worker
import os

CELERY_ENABLED = os.getenv("CELERY_ENABLED", "false").lower() == "true"


def queue_has_backlog(name: str) -> bool:
    """Redis broker does not remove expired Celery messages until consumption.
    Avoid republishing the same durable SQL backlog while its worker is offline.
    """
    with celery_app.connection_for_write() as connection:
        with connection.channel() as channel:
            queue = celery_app.amqp.queues[name].bind(channel)
            return queue.queue_declare().message_count > 0
