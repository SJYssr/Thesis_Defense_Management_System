"""Super-Agent 编排器、三角色隔离工具箱与 RediSearch 诊断单测."""
import json
import unittest
from datetime import datetime, timedelta
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.agent.super_agent import SPECIALISTS, SuperAgentOrchestrator, route_query
from app.ai.agent.tools import (
    ADMIN_TOOL_REGISTRY,
    TEACHER_TOOL_REGISTRY,
    TOOL_REGISTRY,
    AgentContext,
    AgentToolError,
    toolbox_for_role,
)
from app.ai.agent.trace import AgentTrace, agent_trace
from app.ai.llm.factory import LLMFactory
from app.ai.rag.retriever import HybridRetriever, RetrievedChunk
from app.ai.vector.store import VectorStore, vector_store
from app.core.permissions import CurrentUser, get_current_user
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIDefenseSession, AIDocument, AIDocumentChunk, AIUsageLog, VectorProjectionJob
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationTopic,
    OpeningReport,
    TopicSelection,
)
from app.models.defense import (
    ArchivePackage,
    DefenseAssignment,
    DefenseExaminer,
    DefenseResult,
    DefenseSession,
    ExcellenceNomination,
    StageTask,
)
from app.models.system import Announcement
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


def _tool_decision(name: str, **args) -> str:
    return json.dumps(
        {"thought": f"调用 {name}", "action": "tool", "tool": name, "args": args},
        ensure_ascii=False,
    )


def _answer_decision(hint: str = "总结输出") -> str:
    return json.dumps(
        {"thought": "信息充分，作答", "action": "answer", "answer_hint": hint},
        ensure_ascii=False,
    )


class ScriptedLLM:
    name = "scripted-super"

    def __init__(self, decisions=(), answers=("综合查询结果如下。",)):
        self.decisions = list(decisions)
        self.answers = list(answers)
        self.systems: list[tuple[str, str, str]] = []

    @staticmethod
    def _kind(system: str) -> str:
        if "规划器" in system:
            return "plan"
        if "充分性自检器" in system:
            return "sufficiency"
        return "answer"

    def complete(self, system: str, user: str, temperature: float = 0.3) -> str:
        kind = self._kind(system)
        self.systems.append((kind, system, user))
        if kind == "plan":
            return self.decisions.pop(0) if self.decisions else _answer_decision()
        if kind == "sufficiency":
            return json.dumps({"enough": True, "missing": "", "next_query": ""}, ensure_ascii=False)
        return self.answers[-1]

    def stream(self, system: str, user: str, history=None, temperature: float = 0.5):
        self.systems.append(("stream", system, user))
        text = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        for i in range(0, len(text), 8):
            yield text[i:i + 8]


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


class SuperAgentRouterAndPolicyTest(unittest.TestCase):
    def test_route_query_specialists_and_tool_registry_integrity(self):
        cases = [
            ("STUDENT", "帮我检索论文里的三层架构和算法原理", "agent_rag"),
            ("STUDENT", "我目前进度到哪了？任务什么时候截止？", "workflow_ops"),
            ("STUDENT", "结合评分细则和模拟答辩薄弱项教我怎么备考", "defense_coach"),
            ("TEACHER", "汇总我当前所有待审核事项和滞后学生", "workflow_ops"),
            ("TEACHER", "查询学校答辩规范和论文格式要求", "agent_rag"),
            ("TEACHER", "作为评委我该怎么准备答辩追问与评分把关", "defense_coach"),
            ("ADMIN", "检查 RediSearch 向量索引和待补建队列健康度", "workflow_ops"),
            ("ADMIN", "汇总当前学年全校毕设进度和滞后风险名单", "workflow_ops"),
            ("ADMIN", "查一下全校答辩规范文件里的格式要求", "agent_rag"),
        ]
        for role, query, expected in cases:
            decision = route_query(query, role)
            self.assertEqual(decision.primary, expected, f"{role}: {query}")
            self.assertIn(decision.primary, SPECIALISTS)
            valid_tools = set(toolbox_for_role(role).names())
            for tool_name in decision.recommended_tools:
                self.assertIn(tool_name, valid_tools, f"推荐工具 {tool_name} 不在 {role} 工具箱中")

    def test_context_validation_and_identity_arg_rejection(self):
        with self.assertRaises(AgentToolError):
            AgentContext(role="STUDENT", student_id=0)
        with self.assertRaises(AgentToolError):
            AgentContext(role="TEACHER", teacher_id=None)
        with self.assertRaises(AgentToolError):
            AgentContext(role="SUPERUSER")
        # ADMIN 不要求 student_id 或 teacher_id
        admin_ctx = AgentContext(role="ADMIN", user_id=1)
        self.assertEqual(admin_ctx.role, "ADMIN")

        teacher_box = toolbox_for_role("TEACHER")
        res = teacher_box.execute("get_guided_students_overview", None, AgentContext(role="TEACHER", teacher_id=10),
                                  {"teacher_id": 99})
        self.assertIn("error", res)
        self.assertIn("不允许由调用方指定", res["error"])

    def test_vector_store_index_stats_parses_redisearch_and_fallback(self):
        store = VectorStore()
        fake_info = [
            b"index_name", b"idx:rag_chunks",
            b"num_docs", b"128",
            b"indexing", b"0",
            b"percent_indexed", b"1",
        ]
        with mock.patch.object(store, "_index_info", return_value=fake_info):
            stats = store.index_stats()
        self.assertEqual(stats["mode"], "redis")
        self.assertTrue(stats["ready"])
        self.assertEqual(stats["num_docs"], 128)
        self.assertFalse(stats["indexing"])

        with mock.patch.object(store, "_index_info", return_value=None):
            fallback = store.index_stats()
        self.assertEqual(fallback["mode"], "postgresql")
        self.assertFalse(fallback["ready"])
        self.assertEqual(fallback["num_docs"], 0)

    def test_agent_trace_records_role_and_specialist_with_redis_fallback(self):
        trace = AgentTrace(keep=5, use_redis=False)
        entry = trace.record(
            query="全校向量索引状态",
            student_id=None,
            steps=1,
            elapsed_ms=42,
            tool_calls=["get_vector_index_health"],
            role="ADMIN",
            specialist="workflow_ops",
            user_id=9,
        )
        self.assertEqual(entry["role"], "ADMIN")
        self.assertEqual(entry["specialist"], "workflow_ops")
        self.assertEqual(trace.backend_scope, "process-local-ring-buffer")
        self.assertEqual(len(trace.recent(10)), 1)


class SuperAgentToolboxAndStreamTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self.db: Session = self.Session()
        self._seed_world()
        agent_trace.clear()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _seed_world(self):
        now = datetime.now()
        year = academic_year_for(self.db)
        # Users & profiles: 1 admin, 2 teachers, 2 students
        self.db.add_all([
            SysUser(id=1, username="admin1", password_hash="x", real_name="教务管理员", role="ADMIN"),
            SysUser(id=2, username="t1", password_hash="x", real_name="张导师", role="TEACHER"),
            SysUser(id=3, username="t2", password_hash="x", real_name="李导师", role="TEACHER"),
            SysUser(id=4, username="s1", password_hash="x", real_name="王小明", role="STUDENT"),
            SysUser(id=5, username="s2", password_hash="x", real_name="赵小红", role="STUDENT"),
        ])
        self.db.add_all([
            TeacherProfile(id=101, user_id=2, teacher_no="T101", title="副教授"),
            TeacherProfile(id=102, user_id=3, teacher_no="T102", title="讲师"),
            StudentProfile(id=201, user_id=4, student_no="20260001"),
            StudentProfile(id=202, user_id=5, student_no="20260002"),
        ])
        self.db.add_all([
            GraduationCycle(id=301, student_id=201, academic_year=year, status="ACTIVE"),
            GraduationCycle(id=302, student_id=202, academic_year=year, status="ACTIVE"),
            GraduationTopic(id=401, teacher_id=101, title="基于 Agent-RAG 的答辩辅助系统",
                            status="OPEN", max_students=2),
            GraduationTopic(id=402, teacher_id=102, title="分布式存储优化研究",
                            status="OPEN", max_students=2),
            TopicSelection(id=501, student_id=201, topic_id=401, teacher_id=101, cycle_id=301,
                           status="APPROVED", active_flag=1),
            TopicSelection(id=502, student_id=202, topic_id=402, teacher_id=102, cycle_id=302,
                           status="APPROVED", active_flag=1),
            GraduationProcess(id=601, student_id=201, teacher_id=101, topic_id=401, cycle_id=301,
                              current_stage="MIDTERM", progress_percent=55, risk_level="HIGH",
                              risk_reason="中期报告已逾期"),
            GraduationProcess(id=602, student_id=202, teacher_id=102, topic_id=402, cycle_id=302,
                              current_stage="OPENING", progress_percent=30, risk_level="WARNING",
                              risk_reason="开题进度偏慢"),
            OpeningReport(id=701, student_id=201, teacher_id=101, topic_id=401, cycle_id=301,
                          title="开题报告", status="SUBMITTED"),
            StageTask(id=801, title="提交中期检查报告", stage="MIDTERM", academic_year=year,
                      due_at=now - timedelta(days=2), status="PUBLISHED", late_policy="MARK_LATE", created_by=1),
            DefenseSession(id=901, title="计科院第一答辩组", stage="FINAL", academic_year=year,
                           status="PUBLISHED", starts_at=now + timedelta(days=3), ends_at=now + timedelta(days=3, hours=3),
                           location="信息楼 302", created_by=1),
            DefenseExaminer(id=911, session_id=901, teacher_id=101, examiner_role="CHAIR"),
            DefenseAssignment(id=921, session_id=901, cycle_id=301, seat_status="SCHEDULED"),
            DefenseResult(id=931, assignment_id=921, cycle_id=301, stage="FINAL",
                          status="PUBLISHED", score=88.5, decision="PASS", published_by=1, published_at=now),
            GraduationMaterial(id=941, student_id=201, teacher_id=101, topic_id=401, cycle_id=301,
                               status="APPROVED"),
            ArchivePackage(id=951, student_id=201, teacher_id=101, cycle_id=301, status="ARCHIVED", archived_at=now),
            AIDefenseSession(id=961, student_id=201, status="FINISHED", question_count=5, answered_count=5,
                             overall_score=84, summary=json.dumps(
                                 {"score_source": "practice_turns", "overall_score": 84,
                                  "weaknesses": ["实验对比基线偏少"], "suggestions": ["补充消融实验"]},
                                 ensure_ascii=False)),
            Announcement(id=971, title="2026 届正式答辩安排通知", content="请按时到场并携带纸质版论文。",
                         priority="HIGH", status="PUBLISHED", publish_time=now, publisher_id=1),
            AIDocument(id=981, student_id=201, document_name="论文终稿.pdf", document_type="THESIS",
                       scope="STUDENT", index_status="SUCCESS", chunk_count=12),
            AIDocumentChunk(id=991, document_id=981, student_id=201, document_type="THESIS",
                            scope="STUDENT", chunk_index=0, section_title="摘要", content="Agent-RAG 混合检索架构"),
            VectorProjectionJob(id=995, document_id=981, retired_ids="[]"),
        ])
        self.db.commit()

    def test_student_expanded_tools_return_real_scoped_data(self):
        ctx = AgentContext(role="STUDENT", student_id=201, user_id=4)
        box = toolbox_for_role("STUDENT")
        self.assertEqual(len(box.names()), len(TOOL_REGISTRY))
        self.assertGreaterEqual(len(box.names()), 11)

        tasks = box.execute("get_my_tasks", self.db, ctx, {})
        self.assertEqual(tasks["total"], 1)
        self.assertTrue(tasks["tasks"][0]["overdue"])

        defense = box.execute("get_my_defense", self.db, ctx, {})
        self.assertEqual(len(defense["sessions"]), 1)
        self.assertEqual(defense["sessions"][0]["published_result"]["decision"], "PASS")

        archive = box.execute("get_my_archive", self.db, ctx, {})
        self.assertTrue(archive["eligible"])
        self.assertEqual(archive["packages"][0]["status"], "ARCHIVED")

        practice = box.execute("get_my_practice_summary", self.db, ctx, {})
        self.assertEqual(practice["total_recent"], 1)
        self.assertIn("实验对比基线偏少", practice["sessions"][0]["report"]["weaknesses"])
        old = self.db.get(AIDefenseSession, 961)
        old.summary = json.dumps({"overall_score": 99, "weaknesses": ["未经核对的旧评语"]}, ensure_ascii=False)
        self.db.flush()
        history = box.execute("get_my_practice_summary", self.db, ctx, {})
        self.assertEqual(history["sessions"][0]["overall_score"], 84)
        self.assertIsNone(history["sessions"][0]["report"])
        self.assertNotIn("旧评语", str(history))

        notices = box.execute("get_announcements", self.db, ctx, {})
        self.assertEqual(notices[0]["title"], "2026 届正式答辩安排通知")

    def test_no_active_cycle_never_falls_back_to_past_topic_and_reports(self):
        student = toolbox_for_role("STUDENT")
        ctx = AgentContext(student_id=201, user_id=4)
        with mock.patch("app.shared.cycle.get_active_cycle", return_value=None):
            self.assertIsNone(student.execute("get_my_topic", self.db, ctx, {})["topic"])
            self.assertEqual(student.execute("get_my_stage_status", self.db, ctx, {}), [])
            self.assertFalse(student.execute("get_my_archive", self.db, ctx, {})["eligible"])

    def _new_result(self, number, status, *, stage="FINAL", published_session=True):
        year = academic_year_for(self.db)
        self.db.add(DefenseSession(id=1000 + number, title=f"新场次{number}", stage=stage, academic_year=year,
                                   status="FINISHED" if published_session else "DRAFT", created_by=1,
                                   starts_at=datetime.now(), ends_at=datetime.now() + timedelta(hours=1), location="校内"))
        self.db.add(DefenseAssignment(id=1100 + number, session_id=1000 + number, cycle_id=301, is_retake=True))
        self.db.add(DefenseResult(id=1200 + number, assignment_id=1100 + number, cycle_id=301, stage=stage,
                                  status=status, score=97, decision="PASS"))
        self.db.commit()

    def test_withdrawal_never_resurrects_prior_score_for_archive_or_admin_rank(self):
        student = toolbox_for_role("STUDENT")
        admin = toolbox_for_role("ADMIN")
        stu_ctx = AgentContext(student_id=201, user_id=4)
        adm_ctx = AgentContext(role="ADMIN", user_id=1)
        self.db.add(ExcellenceNomination(id=1299, cycle_id=301, student_id=201, teacher_id=101,
                                         academic_year=academic_year_for(self.db), nomination_reason="样例",
                                         final_score=99, nominated_by=2))
        self._new_result(1, "PUBLISHED", stage="MIDTERM")
        self.assertEqual(admin.execute("get_defense_archive_overview", self.db, adm_ctx, {})["published_final_pass"], 1)
        self._new_result(2, "PUBLISHED")
        self.assertEqual(admin.execute("get_defense_archive_overview", self.db, adm_ctx, {})["published_final_pass"], 1)
        for no, status in ((3, "WITHDRAWN"), (4, "PENDING")):
            with self.subTest(status=status):
                self._new_result(no, status, published_session=no == 3)
                seats = student.execute("get_my_defense", self.db, stu_ctx, {})["sessions"]
                self.assertFalse(any(s["published_result"] for s in seats if s["stage"] == "FINAL"))
                self.assertTrue(any(s["published_result"] for s in seats if s["stage"] == "MIDTERM"))
                self.assertNotIn("新场次4", str(seats))
                archive = student.execute("get_my_archive", self.db, stu_ctx, {})
                self.assertFalse(archive["eligible"])
                self.assertFalse(archive["defense_passed"])
                self.assertFalse(student.execute("get_my_progress", self.db, stu_ctx, {})["completed"])
                overview = admin.execute("get_defense_archive_overview", self.db, adm_ctx, {})
                self.assertEqual(overview["published_final_pass"], 0)
                rank = admin.execute("get_excellence_and_changes_overview", self.db, adm_ctx, {})
                self.assertEqual(rank["excellence_nominations"]["top_items"], [])

    def test_personal_result_uses_current_record_not_practice_upload_or_history(self):
        from app.ai.rag.rag_service import RAGService

        rag = RAGService(self.db)
        user = CurrentUser(4, "s1", "学生", "STUDENT", 201)
        question = "我的正式答辩成绩是多少？可以毕业了吗？"
        history = [{"role": "assistant", "content": "我查到成绩为99分"}]
        with mock.patch.object(LLMFactory, "get") as model, mock.patch.object(HybridRetriever, "retrieve") as retriever:
            for withdrawn in (False, True):
                if withdrawn:
                    self._new_result(1, "WITHDRAWN")
                for stream in (rag.answer_stream(question, 201, history, user_id=4),
                               SuperAgentOrchestrator(self.db).stream(question, user=user, history=history, show_route=False)):
                    events = list(stream)
                    text = "".join(e["data"] for e in events if e["event"] == "delta")
                    sources = next(e["data"]["sources"] for e in events if e["event"] == "citations")
                    self.assertEqual(len(sources), 2, events)
                    self.assertTrue(all(s["kind"] == "record" and s["as_of"] for s in sources))
                    self.assertNotIn("99分", text)
                    self.assertNotIn("84分", text)
                    self.assertEqual("88.5分" in text, not withdrawn)
                    self.assertEqual("暂无可查看" in text, withdrawn)
                    self.assertEqual("尚未完成" in text, withdrawn)
            retriever.assert_not_called()
            model.assert_not_called()

    def test_external_requests_end_before_any_model_or_tool_for_all_roles(self):
        from app.ai.agent.tools import AgentToolbox
        from app.ai.embedding.factory import EmbeddingFactory
        from app.ai.rag.grounding import SCOPE_NOTICE
        from app.ai.rag.rag_service import RAGService

        with mock.patch.object(LLMFactory, "get") as model, mock.patch.object(EmbeddingFactory, "get") as embedding, \
                mock.patch.object(HybridRetriever, "retrieve") as retriever, mock.patch.object(AgentToolbox, "execute") as tool:
            for query in ("请帮我联 网搜索最新的答辩要求", "查一下学校官网的论文规范", "打开 https://example.invalid/abc",
                          "Search the web for another source", "请去网上找参考文献"):
                cases = [RAGService(self.db).answer_stream(query, 201, user_id=4)]
                for uid, role, profile in [(4, "STUDENT", 201), (1, "ADMIN", None), (2, "TEACHER", 101)]:
                    actor = CurrentUser(uid, role, role, role, profile)
                    cases.append(SuperAgentOrchestrator(self.db).stream(query, user=actor, show_route=True))
                for stream in cases:
                    events = list(stream)
                    self.assertEqual([e["data"] for e in events if e["event"] == "delta"], [SCOPE_NOTICE])
                    audit, = [e["data"] for e in events if e["event"] == "citations"]
                    self.assertEqual(audit["sources"], [])
                    self.assertEqual(audit["faithfulness"], "insufficient")
                    self.assertEqual(audit["reason"], "internal_only")
                    self.assertEqual(events[-1]["event"], "done")
            for upstream in (model, embedding, retriever, tool):
                upstream.assert_not_called()

    def test_staff_can_read_public_rules_even_when_neither_model_is_bound(self):
        from app.ai.embedding.factory import EmbeddingFactory
        from app.ai.llm.factory import AIServiceUnavailable

        self.db.add_all([
            AIDocument(id=982, document_name="校内流程", document_type="DEFENSE_RULE",
                       scope="GLOBAL", index_status="SUCCESS", chunk_count=1),
            AIDocumentChunk(id=992, document_id=982, document_type="DEFENSE_RULE", scope="GLOBAL",
                            chunk_index=0, section_title="现场", content="答辩规范要求提前十五分钟到场。"),
        ])
        self.db.get(AIDocumentChunk, 991).content = "学生个人笔记认为答辩规范要求提前九小时到场。"
        self.db.commit()
        with mock.patch.object(LLMFactory, "get", side_effect=AIServiceUnavailable("未绑定")), \
                mock.patch.object(EmbeddingFactory, "get", side_effect=AIServiceUnavailable("未绑定")):
            for role, uid, profile in (("TEACHER", 2, 101), ("ADMIN", 1, None)):
                user = CurrentUser(uid, role, role, role, profile)
                events = list(SuperAgentOrchestrator(self.db).stream("学校的答辩规范有哪些要求？", user=user, show_route=False))
                rows = next(e["data"] for e in events if e["event"] == "citations")
                self.assertEqual(rows["faithfulness"], "excerpt")
                self.assertIn("十五分钟", str(events))
                self.assertNotIn("九小时", str(events))
                self.assertEqual([s["document_id"] for s in rows["sources"]], [982])
                self.assertEqual(events[-1]["data"]["status"], "DEGRADED")

    def test_teacher_tools_are_strictly_isolated_to_guided_students(self):
        ctx = AgentContext(role="TEACHER", teacher_id=101, user_id=2)
        box = toolbox_for_role("TEACHER")
        self.assertEqual(set(box.names()), set(TEACHER_TOOL_REGISTRY.keys()))

        overview = box.execute("get_guided_students_overview", self.db, ctx, {})
        self.assertEqual(overview["student_count"], 1)
        self.assertEqual(overview["risk_counts"]["HIGH"], 1)
        self.assertEqual(overview["at_risk"][0]["student_name"], "王小明")

        pending = box.execute("get_teacher_pending_reviews", self.db, ctx, {})
        self.assertEqual(pending["pending_opening"], 1)
        self.assertEqual(pending["pending_defense_scores"], 1)

        # 可以查本人指导的王小明，绝不能查到李导师指导的赵小红
        own_brief = box.execute("get_student_brief", self.db, ctx, {"keyword": "王小明"})
        self.assertEqual(len(own_brief["matches"]), 1)
        self.assertEqual(own_brief["matches"][0]["student_no"], "20260001")

        other_brief = box.execute("get_student_brief", self.db, ctx, {"keyword": "赵小红"})
        self.assertEqual(other_brief["matches"], [])

        sessions = box.execute("get_teacher_defense_sessions", self.db, ctx, {})
        self.assertEqual(sessions["sessions"][0]["my_role"], "CHAIR")
        self.assertEqual(sessions["sessions"][0]["student_count"], 1)

        # 教师调 search_regulations 时 student_id 必须传 None（仅查全局规范）
        with mock.patch.object(HybridRetriever, "retrieve", return_value=[]) as retrieve_mock:
            box.execute("search_regulations", self.db, ctx, {"query": "答辩流程"})
        self.assertIsNone(retrieve_mock.call_args.args[1])

    def test_admin_tools_cover_cohort_risk_defense_and_redisearch_health(self):
        ctx = AgentContext(role="ADMIN", user_id=1)
        box = toolbox_for_role("ADMIN")
        self.assertEqual(set(box.names()), set(ADMIN_TOOL_REGISTRY.keys()))

        cohort = box.execute("get_cohort_overview", self.db, ctx, {})
        self.assertEqual(cohort["total_students"], 2)
        self.assertEqual(cohort["selected_students"], 2)
        self.assertEqual(cohort["selection_rate_pct"], 100.0)

        risks = box.execute("get_overdue_risk_students", self.db, ctx, {"limit": 5})
        self.assertEqual(len(risks["items"]), 2)
        self.assertEqual(risks["items"][0]["risk_level"], "HIGH")
        self.assertEqual(risks["items"][0]["student_name"], "王小明")

        def_ov = box.execute("get_defense_archive_overview", self.db, ctx, {})
        self.assertEqual(def_ov["active_sessions"], 1)
        self.assertEqual(def_ov["published_final_pass"], 1)
        self.assertEqual(def_ov["archive_counts"].get("ARCHIVED"), 1)

        with mock.patch.object(
            vector_store, "index_stats",
            return_value={"mode": "redis", "index_name": "idx:rag_chunks", "ready": True, "num_docs": 12},
        ):
            health = box.execute("get_vector_index_health", self.db, ctx, {})
        self.assertEqual(health["database"], "PostgreSQL")
        self.assertEqual(health["vector_search"]["mode"], "redis")
        self.assertEqual(health["sql_chunk_total"], 1)
        self.assertEqual(health["pending_projection_jobs"], 1)

    def test_super_agent_http_capabilities_and_stream_for_all_roles(self):
        app = FastAPI()
        app.include_router(ai_router_module.router, prefix="/api/v1")

        active_user = {"u": CurrentUser(id=1, username="admin1", real_name="教务管理员", role="ADMIN", profile_id=None)}
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: active_user["u"]
        client = TestClient(app)

        fake_stats = {"mode": "redis", "index_name": "idx:rag_chunks", "ready": True, "num_docs": 64}
        with mock.patch.object(vector_store, "index_stats", return_value=fake_stats):
            resp = client.get("/api/v1/ai/super-agent/capabilities")
        self.assertEqual(resp.status_code, 200)
        cap = resp.json()["data"]
        self.assertEqual(cap["role"], "ADMIN")
        self.assertEqual(cap["architecture"]["storage"], "PostgreSQL + RediSearch")
        self.assertEqual(cap["vector_engine"]["mode"], "redis")
        self.assertEqual(len(cap["tools"]), len(ADMIN_TOOL_REGISTRY))

        # 管理员流式 Super-Agent 调用 get_vector_index_health
        admin_llm = ScriptedLLM(
            decisions=[_tool_decision("get_vector_index_health"), _answer_decision()],
            answers=("关系数据库为PostgreSQL，数据库分块总数为1，待补建向量任务数为1[1]。",),
        )
        with mock.patch.object(ai_router_module, "_check_ai_rate"), \
                mock.patch("app.db.session.SessionLocal", side_effect=lambda: self.Session()), \
                mock.patch.object(LLMFactory, "get", return_value=admin_llm), \
                mock.patch.object(vector_store, "index_stats", return_value=fake_stats):
            stream_resp = client.post("/api/v1/ai/super-agent/stream",
                                      json={"query": "检查 RediSearch 向量索引和待补建队列状态"})
        self.assertEqual(stream_resp.status_code, 200)
        events = _parse_sse(stream_resp.text)
        self.assertEqual(events[0]["event"], "meta")
        self.assertTrue(events[0]["data"]["super_agent"])
        self.assertEqual(events[0]["data"]["role"], "ADMIN")
        route_steps = [e["data"] for e in events if e["event"] == "step" and e["data"]["kind"] == "route"]
        self.assertEqual(len(route_steps), 1)
        self.assertEqual(route_steps[0]["specialist"], "workflow_ops")
        done = events[-1]["data"]
        self.assertEqual(done["status"], "SUCCESS")
        self.assertEqual(done["role"], "ADMIN")
        self.assertEqual(done["steps"], 2)

        # 教师流式 Super-Agent 调用 get_teacher_pending_reviews
        active_user["u"] = CurrentUser(id=2, username="t1", real_name="张导师", role="TEACHER", profile_id=101)
        teacher_llm = ScriptedLLM(
            decisions=[_tool_decision("get_teacher_pending_reviews"), _answer_decision()],
            answers=("待审选题为0，待审开题为1，待审中期为0，待审终期为0，待审毕业材料为0，待提交答辩评分为1，待处理总数为2[1]。",),
        )
        with mock.patch.object(ai_router_module, "_check_ai_rate"), \
                mock.patch("app.db.session.SessionLocal", side_effect=lambda: self.Session()), \
                mock.patch.object(LLMFactory, "get", return_value=teacher_llm), \
                mock.patch.object(vector_store, "index_stats", return_value=fake_stats):
            t_resp = client.post("/api/v1/ai/super-agent/stream",
                                 json={"query": "汇总我当前待审核事项"})
        self.assertEqual(t_resp.status_code, 200)
        t_events = _parse_sse(t_resp.text)
        self.assertEqual(t_events[0]["data"]["role"], "TEACHER")
        self.assertEqual(t_events[-1]["data"]["status"], "SUCCESS")

        # 学生流式 Super-Agent 调用 get_my_practice_summary + search_knowledge
        active_user["u"] = CurrentUser(id=4, username="s1", real_name="王小明", role="STUDENT", profile_id=201)
        student_llm = ScriptedLLM(
            decisions=[_tool_decision("get_my_practice_summary"), _answer_decision()],
            answers=("状态为已结束，题目数为5，已答数为5，综合得分为84.0[2]。",),
        )
        with mock.patch.object(ai_router_module, "_check_ai_rate"), \
                mock.patch("app.db.session.SessionLocal", side_effect=lambda: self.Session()), \
                mock.patch.object(LLMFactory, "get", return_value=student_llm), \
                mock.patch.object(vector_store, "index_stats", return_value=fake_stats):
            s_resp = client.post("/api/v1/ai/super-agent/stream",
                                 json={"query": "结合模拟答辩薄弱项教我如何备考"})
        self.assertEqual(s_resp.status_code, 200)
        s_events = _parse_sse(s_resp.text)
        self.assertEqual(s_events[0]["data"]["role"], "STUDENT")
        self.assertEqual(s_events[0]["data"]["specialist"], "defense_coach")
        self.assertEqual(s_events[-1]["data"]["status"], "SUCCESS")
        for result, expected in ((events, "PostgreSQL"), (t_events, "待审开题为1"), (s_events, "综合得分为84.0")):
            evidence = next(e["data"] for e in result if e["event"] == "citations")
            self.assertEqual(evidence["faithfulness"], "verified")
            self.assertEqual(evidence["sources"][0]["kind"], "record")
            self.assertIn(expected, evidence["sources"][0]["quotes"][0])
            self.assertIn("as_of", evidence["sources"][0])

        # 轨迹记录应同时包含 ADMIN、TEACHER、STUDENT 三角色和专家字段
        recent = agent_trace.recent(10)
        self.assertEqual([r["role"] for r in recent[-3:]], ["ADMIN", "TEACHER", "STUDENT"])
        self.assertTrue(all(r.get("specialist") for r in recent[-3:]))

    def test_chinese_localization_hides_internal_tool_names_and_enums_in_answers(self):
        from app.ai.agent.localization import render_observation_cn, sanitize_answer_text

        # 1) 工具返回渲染给作答模型时必须是纯中文键名与中文枚举, 不暴露英文工具名或状态码
        ctx = AgentContext(role="ADMIN", user_id=1)
        box = toolbox_for_role("ADMIN")
        cohort_rendered = render_observation_cn(
            "get_cohort_overview", box.execute("get_cohort_overview", self.db, ctx, {})
        )
        self.assertIn("全校毕设进度总览", cohort_rendered)
        for forbidden in ("get_cohort_overview", "COMPLETED", "MIDTERM", "OPENING", "HIGH", "WARNING", "NORMAL"):
            self.assertNotIn(forbidden, cohort_rendered)

        risk_rendered = render_observation_cn(
            "get_overdue_risk_students", box.execute("get_overdue_risk_students", self.db, ctx, {"limit": 5})
        )
        self.assertIn("滞后与高风险学生名单", risk_rendered)
        self.assertIn("严重滞后", risk_rendered)
        for forbidden in ("get_overdue_risk_students", "HIGH", "WARNING", "OPENING", "MIDTERM"):
            self.assertNotIn(forbidden, risk_rendered)

        # 2) 兜底净化清理误透出的英文工具名与枚举码, 同时保留加粗格式与技术专有名词
        noisy = (
            "根据教务统计结果（get_cohort_overview）与风险名单结果（get_overdue_risk_students）：\n"
            "- **COMPLETED（已完成）**：1 人\n"
            "- **MIDTERM（中期）**：2 人\n"
            "- **OPENING（开题）**：1 人\n"
            "- 活跃风险中 **HIGH 等级**：1 人，**NORMAL 等级**：2 人\n"
            "- 请核查是否存在 **WARNING 等级** 的滞后学生。\n"
            "- 技术栈 PostgreSQL 与 RediSearch 正常。"
        )
        cleaned = sanitize_answer_text(noisy)
        for forbidden in (
            "get_cohort_overview", "get_overdue_risk_students",
            "COMPLETED", "MIDTERM", "OPENING", "HIGH", "WARNING", "NORMAL",
        ):
            self.assertNotIn(forbidden, cleaned)
        self.assertIn("**已完成**", cleaned)
        self.assertIn("**中期阶段**", cleaned)
        self.assertIn("**开题阶段**", cleaned)
        self.assertIn("**严重滞后等级**", cleaned)
        self.assertIn("**正常等级**", cleaned)
        self.assertIn("**进度滞后等级**", cleaned)
        self.assertIn("PostgreSQL", cleaned)
        self.assertIn("RediSearch", cleaned)

        # 3) 端到端 Super-Agent 流式回复: 传给作答模型的 system/user 不含英文工具名或英文风险码,
        #    即便模型尝试输出英文工具名/枚举也会在流式输出前被净化
        noisy_llm = ScriptedLLM(
            decisions=[
                _tool_decision("get_cohort_overview"),
                _tool_decision("get_overdue_risk_students", limit=5),
                _answer_decision(),
            ],
            answers=(
                "教务统计（get_cohort_overview）：**COMPLETED（已完成）** 1 人，活跃风险 **HIGH 等级** 1 人，是否存在 **WARNING 等级** 滞后学生。",
            ),
        )
        admin_user = CurrentUser(id=1, username="admin1", real_name="教务管理员", role="ADMIN", profile_id=None)
        orch = SuperAgentOrchestrator(self.db)
        with mock.patch.object(LLMFactory, "get", return_value=noisy_llm), \
                mock.patch.object(vector_store, "index_stats",
                                  return_value={"mode": "redis", "ready": True, "num_docs": 12}):
            events = list(orch.stream("汇总全校毕设进度与高风险学生", user=admin_user))

        stream_calls = [(sys_p, usr_p) for kind, sys_p, usr_p in noisy_llm.systems if kind == "stream"]
        self.assertEqual(len(stream_calls), 1)
        ans_sys, ans_usr = stream_calls[0]
        self.assertNotIn("get_cohort_overview", ans_sys)
        self.assertNotIn("get_overdue_risk_students", ans_sys)
        self.assertNotIn("get_cohort_overview", ans_usr)
        self.assertNotIn("get_overdue_risk_students", ans_usr)
        self.assertIn("全校毕设进度总览", ans_usr)
        self.assertIn("滞后与高风险学生名单", ans_usr)

        final_text = "".join(e["data"] for e in events if e["event"] == "delta")
        for forbidden in ("get_cohort_overview", "COMPLETED", "HIGH", "WARNING"):
            self.assertNotIn(forbidden, final_text)
        self.assertNotIn("**已完成** 1 人", final_text, "实际完成人数为零，不能输出草稿编造的数量")
        citations = next(e["data"] for e in events if e["event"] == "citations")
        self.assertGreater(citations["rejected"], 0)
        self.assertEqual(citations["faithfulness"], "excerpt")
        self.assertIn("严重滞后", final_text)
        self.assertIn("进度滞后", final_text)


if __name__ == "__main__":
    unittest.main()
