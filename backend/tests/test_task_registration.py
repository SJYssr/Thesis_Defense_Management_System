"""生产 Worker 独立启动也能识别索引和定时任务。"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.ai import AIDocument, AIDocumentChunk, VectorProjectionJob
from app.tasks import dispatcher


class WorkerRegistrationTest(unittest.TestCase):
    def test_broker_and_results_use_configured_redis_password_and_databases(self):
        for password in ("p@ss:/%?#", ""):
            with self.subTest(protected=bool(password)):
                result = subprocess.run([sys.executable, "-c", """
import os
from app.tasks.celery_app import celery_app
broker = celery_app.connection_for_read()
backend = celery_app.backend.connparams
assert (broker.hostname, broker.port, broker.virtual_host) == ("127.0.0.1", 18183, "4")
assert (backend["host"], backend["port"], backend["db"]) == ("127.0.0.1", 18183, 5)
assert (broker.password or "") == (backend.get("password") or "") == os.environ["REDIS_PASSWORD"]
"""], env={**os.environ, "REDIS_HOST": "127.0.0.1", "REDIS_PORT": "18183", "REDIS_DB": "3",
           "REDIS_PASSWORD": password}, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_fresh_worker_loads_all_production_tasks(self):
        result = subprocess.run([sys.executable, "-c", """
from app.tasks.celery_app import celery_app
from app.db.base import Base
celery_app.loader.import_default_modules()
for name in ('tasks.index_document', 'tasks.repair_vector_projections', 'app.tasks.practice_reports.process_one',
             'tasks.dispatch_due_reports', 'tasks.dispatch_due_indexes', 'app.tasks.risk_scan.daily_scan',
             'app.tasks.file_gc.daily_gc'):
    assert name in celery_app.tasks, name
for table in Base.metadata.tables.values():
    for key in table.foreign_keys:
        assert key.column is not None
print('registered')
"""], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("registered", result.stdout)

    def test_cold_rebuild_cli_commits_a_job_without_importing_web_app(self):
        temp = self.enterContext(TemporaryDirectory())
        engine = create_engine(f"sqlite:///{Path(temp) / 'restore.db'}")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add(AIDocument(id=1, document_name="材料", document_type="THESIS", index_status="SUCCESS", chunk_count=1))
            db.add(AIDocumentChunk(id=2, document_id=1, document_type="THESIS", chunk_index=1, content="依据",
                                   embedding="AACAPw=="))
            db.commit()
        result = subprocess.run([sys.executable, "-c", """
import runpy, sys
from sqlalchemy import create_engine
from app.db.session import SessionLocal
SessionLocal.configure(bind=create_engine(sys.argv[1]))
sys.argv[1:] = ["--rebuild"]
runpy.run_module("app.tasks.vector_repair", run_name="__main__")
""", str(engine.url)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        with Session(engine) as db:
            self.assertEqual("PARTIAL", db.get(AIDocument, 1).index_status)
            self.assertEqual([1], list(db.scalars(select(VectorProjectionJob.document_id))))

    def test_queue_dispatch_uses_registered_task(self):
        with patch.object(dispatcher, "CELERY_ENABLED", True), \
             patch.object(dispatcher, "index_document_task") as task, \
             patch.object(dispatcher, "celery_app") as app:
            app.conf.task_always_eager = False
            self.assertIsNone(dispatcher.dispatch_index_task(42))
            task.delay.assert_called_once_with(42)
