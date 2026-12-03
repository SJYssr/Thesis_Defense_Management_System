"""PPT 大纲与教师 AI 进度分析 SSE 流式接口单测."""
import json
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.llm.factory import LLMFactory
from app.ai.rag.retriever import HybridRetriever
from app.core.permissions import CurrentUser, require_student, require_teacher_or_admin
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIUsageLog
from app.models.business import (
    GraduationCycle,
    GraduationProcess,
    GraduationTopic,
    TopicSelection,
)
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.ai import router as ai_router_module
from app.shared.cycle import academic_year_for

_SEQ: dict[type, int] = {}


def _auto_pk(model) -> None:
    @event.listens_for(model, "before_insert")
    def _assign(mapper, connection, target):  # noqa: ANN001
        if getattr(target, "id", None) is None:
            cur = connection.execute(select(func.coalesce(func.max(model.id), 0))).scalar()
            nxt = max(int(cur or 0), _SEQ.get(model, 0)) + 1
            _SEQ[model] = nxt
            target.id = nxt


_auto_pk(AIUsageLog)


class FakeStreamLLM:
    name = "fake-stream"

    def __init__(self, text: str):
        self.text = text

    def stream(self, system: str, user: str, history=None, temperature: float = 0.5):
        for i in range(0, len(self.text), 12):
            yield self.text[i:i + 12]


def _parse_sse(raw: str) -> list[dict]:
    out = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        ev, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                ev = line[7:].strip()
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if ev is not None:
            out.append({"event": ev, "data": data})
    return out


class AIStreamingEndpointsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self.db: Session = self.Session()
        year = academic_year_for(self.db)
        self.db.add_all([
            SysUser(id=1, username="t1", password_hash="x", real_name="张导师", role="TEACHER"),
            SysUser(id=2, username="s1", password_hash="x", real_name="王小明", role="STUDENT"),
            TeacherProfile(id=101, user_id=1, teacher_no="T101"),
            StudentProfile(id=201, user_id=2, student_no="20260001"),
            GraduationCycle(id=301, student_id=201, academic_year=year, status="ACTIVE"),
            GraduationTopic(id=401, teacher_id=101, title="基于 Agent-RAG 的答辩系统", status="OPEN", max_students=2),
            TopicSelection(id=501, student_id=201, topic_id=401, teacher_id=101, cycle_id=301,
                           status="APPROVED", active_flag=1),
            GraduationProcess(id=601, student_id=201, teacher_id=101, topic_id=401, cycle_id=301,
                              current_stage="MIDTERM", progress_percent=45, risk_level="HIGH",
                              risk_reason="中期逾期"),
        ])
        self.db.commit()

        self.app = FastAPI()
        self.app.include_router(ai_router_module.router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.app.dependency_overrides[require_student] = lambda: CurrentUser(
            id=2, username="s1", real_name="王小明", role="STUDENT", profile_id=201)
        self.app.dependency_overrides[require_teacher_or_admin] = lambda: CurrentUser(
            id=1, username="t1", real_name="张导师", role="TEACHER", profile_id=101)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_ppt_outline_stream_emits_stage_delta_result_done(self):
        payload = json.dumps({
            "title": "基于 Agent-RAG 的答辩系统",
            "pages": [
                {"page": 1, "title": "选题背景", "goal": "说明意义",
                 "key_points": ["痛点", "目标"], "speaker_notes": "开场", "recommended_visual": "对比图"}
            ],
        }, ensure_ascii=False)
        with mock.patch.object(ai_router_module, "_check_ai_rate"), \
                mock.patch("app.db.session.SessionLocal", side_effect=lambda: self.Session()), \
                mock.patch.object(HybridRetriever, "retrieve", return_value=[]), \
                mock.patch.object(LLMFactory, "get", return_value=FakeStreamLLM(payload)):
            resp = self.client.post("/api/v1/ai/ppt-outline/stream")
        self.assertEqual(resp.status_code, 200)
        events = _parse_sse(resp.text)
        names = [e["event"] for e in events]
        self.assertEqual(names[0], "stage")
        self.assertIn("delta", names)
        self.assertEqual(names[-2:], ["result", "done"])
        result = events[-2]["data"]
        self.assertEqual(result["title"], "基于 Agent-RAG 的答辩系统")
        self.assertEqual(len(result["pages"]), 1)
        self.assertEqual(events[-1]["data"]["status"], "SUCCESS")

    def test_ppt_outline_stream_non_json_falls_back_cleanly(self):
        with mock.patch.object(ai_router_module, "_check_ai_rate"), \
                mock.patch("app.db.session.SessionLocal", side_effect=lambda: self.Session()), \
                mock.patch.object(HybridRetriever, "retrieve", return_value=[]), \
                mock.patch.object(LLMFactory, "get", return_value=FakeStreamLLM("不是合法 JSON 输出")):
            resp = self.client.post("/api/v1/ai/ppt-outline/stream")
        self.assertEqual(resp.status_code, 200)
        events = _parse_sse(resp.text)
        result = next(e["data"] for e in events if e["event"] == "result")
        self.assertGreaterEqual(len(result["pages"]), 6)

    def test_progress_analyse_stream_emits_snapshot_delta_result_done(self):
        payload = json.dumps({
            "risk_level": "NORMAL",
            "summary": "进度偏慢，需加快中期提交。",
            "problems": ["中期未交"],
            "suggestions": ["本周补齐实验结果"],
            "recommended_reminder": "请尽快提交中期报告。",
        }, ensure_ascii=False)
        with mock.patch.object(ai_router_module, "_check_ai_rate"), \
                mock.patch("app.db.session.SessionLocal", side_effect=lambda: self.Session()), \
                mock.patch.object(LLMFactory, "get", return_value=FakeStreamLLM(payload)):
            resp = self.client.post("/api/v1/ai/progress/student/201/analyse/stream")
        self.assertEqual(resp.status_code, 200)
        events = _parse_sse(resp.text)
        names = [e["event"] for e in events]
        self.assertIn("snapshot", names)
        self.assertIn("delta", names)
        self.assertEqual(names[-2:], ["result", "done"])
        result = events[-2]["data"]
        self.assertIn("rule_snapshot", result)
        self.assertEqual(result["summary"], "进度偏慢，需加快中期提交。")
        self.assertEqual(events[-1]["data"]["status"], "SUCCESS")


if __name__ == "__main__":
    unittest.main()
