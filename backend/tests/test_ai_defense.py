"""AI 边界可信单测: 限流降级(D41)/结束判定(D46)/计费完整(D47)/解析兜底(D48)/入口校验(D50).

全部用例跑在内存 SQLite 上, 通过依赖覆盖直接驱动真实路由函数与真实服务代码,
不依赖 MySQL/Redis/Celery; Redis 一律用桩替换, 避免污染共享实例。
"""
import json
import unittest
from unittest import mock

import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.defense.service import DefenseService
from app.ai.llm.factory import LLMFactory, MockLLM
from app.ai.rag.rag_service import RAGService
from app.ai.rag.retriever import RetrievedChunk
from app.core.exceptions import BusinessException, register_exception_handlers
from app.core.permissions import CurrentUser, require_student
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _all_models  # noqa: F401
from app.models.ai import (
    AIDefenseQuestion,
    AIDefenseSession,
    AIDefenseTurn,
    AIDocument,
    AIDocumentChunk,
    AIUsageLog,
)
from app.models.business import GraduationCycle, GraduationTopic, TopicSelection
from app.models.system import SystemConfig
from app.modules.ai import router as ai_router
from app.modules.ai.router import RAGQueryRequest, _check_ai_rate

STUDENT = 21
USER_ID = 7

_AUTOINCREMENT_READY: set[type] = set()
_ID_SEQ: dict[type, int] = {}


def _enable_sqlite_autoincrement(model) -> None:
    """SQLite 下 BigInteger 主键不自增(只在 MySQL 侧 AUTO_INCREMENT), 补上 MySQL 语义."""
    if model in _AUTOINCREMENT_READY:
        return
    _AUTOINCREMENT_READY.add(model)

    @event.listens_for(model, "before_insert")
    def _assign_pk(mapper, connection, target):  # noqa: ANN001
        if getattr(target, "id", None) is None:
            current = connection.execute(select(func.coalesce(func.max(model.id), 0))).scalar()
            # 同一次 flush 里的多行在 DB 侧还看不到彼此, 用内存计数器兜住
            nxt = max(int(current or 0), _ID_SEQ.get(model, 0)) + 1
            _ID_SEQ[model] = nxt
            target.id = nxt


class _NoopRedis:
    """静默 Redis 桩: 让被测代码走"缓存未命中 + 写缓存失败被吞"的真实分支."""

    def get(self, *a, **k):
        return None

    def set(self, *a, **k):
        return True

    def setex(self, *a, **k):
        return True

    def incr(self, *a, **k):
        return 1

    def delete(self, *a, **k):
        return 1

    def exists(self, *a, **k):
        return False


class _BoomRedis:
    """Redis 全故障桩: 任何调用都抛 RedisError."""

    def __getattr__(self, name):
        def _boom(*a, **k):
            raise redis.exceptions.RedisError("redis down")
        return _boom


class _RecordingPipe:
    def __init__(self):
        self.calls = []

    def set(self, key, value, **kwargs):
        self.calls.append(("set", dict(key=key, value=value, **kwargs)))
        return self

    def incr(self, key, **kwargs):
        self.calls.append(("incr", dict(key=key, **kwargs)))
        return self

    def ttl(self, key):
        self.calls.append(("ttl", dict(key=key)))
        return self

    def execute(self):
        self.calls.append(("execute", {}))
        return [True, 1, 37]


class _RecordingRedis:
    def __init__(self):
        self.pipe = _RecordingPipe()
        self.pipeline_kwargs = {}

    def pipeline(self, **kwargs):
        self.pipeline_kwargs = kwargs
        return self.pipe


class _FakeLLM:
    """可编程 LLM 桩: 覆盖 complete / stream 两条路径."""

    def __init__(self, payload="{}", pieces=("片段一", "片段二")):
        self.name = "mock"
        self.payload = payload
        self.pieces = tuple(pieces)
        self.streamed = False

    def complete(self, system, user):
        return self.payload

    def stream(self, system, user, history=None):
        self.streamed = True
        yield from self.pieces


def _fake_user():
    return CurrentUser(id=USER_ID, username="stu21", real_name="学生二十一",
                       role="STUDENT", profile_id=STUDENT)


class AiDefenseBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                                    poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        for model in (AIDocument, AIDocumentChunk, AIDefenseQuestion, AIDefenseSession,
                      AIDefenseTurn, AIUsageLog, GraduationTopic, TopicSelection, GraduationCycle):
            _enable_sqlite_autoincrement(model)
        self.SessionFactory = sessionmaker(bind=self.engine)
        self.db = Session(self.engine)
        # 真实 Redis 不参与单测: 提示词缓存与系统配置缓存都换成桩
        for target in ("app.ai.prompts.redis_client", "app.shared.sysconfig.redis_client"):
            patcher = mock.patch(target, _NoopRedis())
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    # ---------- 造数据 ----------

    def _student_context(self):
        """ACTIVE cycle + 通过选题 + 题目 + 一条已索引 chunk(满足 _has_knowledge)."""
        self.db.add(GraduationCycle(id=1, academic_year="2024-2025", student_id=STUDENT, status="ACTIVE"))
        self.db.add(GraduationTopic(id=1, teacher_id=1, title="毕业设计答辩管理系统"))
        self.db.add(TopicSelection(id=1, student_id=STUDENT, cycle_id=1, topic_id=1, teacher_id=1,
                                   status="APPROVED", active_flag=1))
        self.db.add(AIDocumentChunk(id=1, document_id=1, student_id=STUDENT, topic_id=1, scope="STUDENT",
                                    document_type="THESIS", chunk_index=0, section_title="第一章",
                                    content="本系统采用分层架构实现毕业设计答辩全流程管理。", token_count=20))
        self.db.commit()

    @staticmethod
    def _hit():
        return RetrievedChunk(10, 1, "THESIS", "架构", "系统采用分层设计，接口层区分输入和存储。", 1,
                              extra={"document_name": "论文.pdf"})

    def _source(self):
        hit = self._hit()
        return {"chunk_id": hit.chunk_id, "document_id": hit.document_id, "document_type": hit.document_type,
                "document_name": hit.extra["document_name"], "section": hit.section_title, "excerpt": hit.content}

    def _session(self, question_count=3, status="RUNNING"):
        session = AIDefenseSession(student_id=STUDENT, topic_id=1, status=status,
                                   question_count=question_count, answered_count=0)
        self.db.add(session)
        self.db.commit()
        return session

    def test_observations_retry_and_multiple_tabs_leave_scores_unchanged(self):
        service = DefenseService(self.db)
        session = self._session(status="FINISHED")
        session.summary, session.overall_score = "{}", 72
        self.db.commit()
        self.assertIsNone(service.get_report(STUDENT, session.id)["observation_counts"])
        for snapshot in [(0, 0, 0), (3, 1, 2), (3, 1, 2), (1, 0, 0)]:
            service.record_observations(STUDENT, session.id, "first", *snapshot)
        service.record_observations(STUDENT, session.id, "second", 0, 1, 1)
        report = service.get_report(STUDENT, session.id)
        self.assertEqual(report["observation_counts"], {"no_face": 3, "multiple_faces": 2, "tab_hidden": 3})
        self.assertEqual(report["overall_score"], 72)
        self.assertEqual(session.summary, "{}")
        with self.assertRaises(BusinessException) as forbidden:
            service.record_observations(STUDENT + 1, session.id, "foreign", 1, 1, 1)
        self.assertEqual(forbidden.exception.code, 40400)

    def test_observation_contract_rejects_unstarted_session_and_unexpected_media(self):
        from app.modules.ai.router import PracticeObservations

        with self.assertRaises(BusinessException) as unstarted:
            DefenseService(self.db).record_observations(STUDENT, self._session(status="CREATED").id, "run", 0, 0, 0)
        self.assertEqual(unstarted.exception.code, 40900)
        valid = dict(run_id="00000000-0000-4000-8000-000000000001", no_face=0, multiple_faces=1, tab_hidden=2)
        self.assertEqual(PracticeObservations.model_validate(valid).multiple_faces, 1)
        for invalid in ({"frame": "image"}, {"tab_hidden": -1}, {"no_face": True}, {"run_id": "invalid"}):
            with self.assertRaises(ValueError):
                PracticeObservations.model_validate({**valid, **invalid})

    def _question(self, qid, text, qtype, used=0):
        row = AIDefenseQuestion(id=qid, student_id=STUDENT, question=text, question_type=qtype,
                                difficulty="MEDIUM", used=used)
        self.db.add(row)
        self.db.commit()
        return row

    def _client(self):
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(ai_router.router, prefix="/api/v1")
        app.include_router(ai_router.defense, prefix="/api/v1")
        app.dependency_overrides[require_student] = _fake_user
        app.dependency_overrides[get_db] = lambda: self.db
        return TestClient(app, raise_server_exceptions=False)

    # ---------- D41: 限流原子性与 Redis 故障降级 ----------

    def test_rate_limit_uses_atomic_set_nx_then_incr(self):
        """D41: 计数必须先 SET NX EX 打底再 INCR, 且两步在同一事务型 pipeline 提交."""
        recorder = _RecordingRedis()
        with mock.patch("app.modules.ai.router.redis_client", recorder):
            _check_ai_rate(_fake_user(), self.db)

        self.assertEqual(recorder.pipeline_kwargs.get("transaction"), True, "必须用事务型 pipeline")
        names = [name for name, _ in recorder.pipe.calls]
        self.assertEqual(names, ["set", "incr", "ttl", "execute"], "计数和剩余时间在同一事务中获取")
        set_kwargs = recorder.pipe.calls[0][1]
        self.assertIs(set_kwargs.get("nx"), True, "首次写入必须是 NX, 不能覆盖已有 TTL")
        self.assertEqual(set_kwargs.get("ex"), 60, "TTL 必须与限流窗口一致(60s)")
        self.assertEqual(set_kwargs.get("value"), 0,
                         "计数初值必须是 0: 写 1 会让每个窗口少算一次, 阈值实际变成 N-1")

    def test_rate_limit_redis_error_lets_request_through(self):
        """D41: RedisError 时降级放行, 接口返回 200 而不是 500."""
        with mock.patch("app.modules.ai.router.redis_client", _BoomRedis()):
            _check_ai_rate(_fake_user(), self.db)  # 不抛异常
            resp = self._client().post("/api/v1/ai/documents/index-reports")

        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json().get("code"), 0, resp.text)

    def test_rate_limit_threshold_matches_configured_value(self):
        """限流必须严格按填写值放行: limit=2 时第 1、2 次通过, 第 3 次才 429.

        历史 bug: 计数初值写 1, 每个窗口多算一次, 上限填 1 时第一个请求就被 429,
        等于「系统设置 → AI 每分钟上限」没有按填写值生效。
        """
        self.db.add(SystemConfig(key="ai_rate_limit_per_minute", value="2"))
        self.db.commit()

        def _redis_returning(current):
            class _P:
                def set(self, *a, **k):
                    return self

                def incr(self, *a, **k):
                    return self

                def ttl(self, *a):
                    return self

                def execute(self):
                    return [True, current, 37]

            return mock.Mock(pipeline=lambda **k: _P())

        for current in (1, 2):
            with mock.patch("app.modules.ai.router.redis_client", _redis_returning(current)):
                _check_ai_rate(_fake_user(), self.db)  # 未超阈值, 不抛异常
        with mock.patch("app.modules.ai.router.redis_client", _redis_returning(3)):
            with self.assertRaises(BusinessException) as ctx:
                _check_ai_rate(_fake_user(), self.db)
        self.assertEqual(ctx.exception.code, 42901)

    def test_rate_limit_over_threshold_still_429(self):
        """限流本身仍然生效: 超阈值必须是业务码 42901, 不能被降级吃掉."""
        self.db.add(SystemConfig(key="ai_rate_limit_per_minute", value="1"))
        self.db.commit()

        class _Pipe:
            def set(self, *a, **k):
                return self

            def incr(self, *a, **k):
                return self

            def ttl(self, *a):
                return self

            def execute(self):
                return [True, 5, 11]

        with mock.patch("app.modules.ai.router.redis_client", mock.Mock(pipeline=lambda **k: _Pipe())):
            with self.assertRaises(BusinessException) as ctx:
                _check_ai_rate(_fake_user(), self.db)
        self.assertEqual(ctx.exception.code, 42901)
        self.assertEqual(ctx.exception.headers["Retry-After"], "11")

    # ---------- D51: 两轮题型策略 ----------

    def test_next_turn_prefers_uncovered_question_type(self):
        """D51: 第二题必须优先考未覆盖题型(题型来自 question_id 真实回查, 不再是空集合)."""
        session = self._session()
        basic = self._question(1, "请介绍系统整体架构", "BASIC", used=1)
        self._question(2, "为什么选择 FastAPI", "TECHNOLOGY")
        self._question(3, "系统的背景与目标是什么", "BASIC")
        self.db.add(AIDefenseTurn(session_id=session.id, question_id=basic.id, turn_no=1,
                                  question=basic.question, student_answer="已答", is_follow_up=0))
        self.db.commit()

        turn = DefenseService(self.db)._next_turn(self.db, session)
        picked = self.db.get(AIDefenseQuestion, turn.question_id)
        self.assertEqual(picked.question_type, "TECHNOLOGY", "必须优先选未覆盖题型")
        self.assertEqual(picked.used, 1, "选中即置 used, 防止重复出题")

    def test_next_turn_second_round_returns_remaining_question(self):
        """D51: 所有题型都覆盖后, 第二轮仍要回到未问过的题, 不能直接判定无题可出."""
        session = self._session()
        basic = self._question(1, "请介绍系统整体架构", "BASIC", used=1)
        tech = self._question(2, "为什么选择 FastAPI", "TECHNOLOGY", used=1)
        self._question(3, "系统的背景与目标是什么", "BASIC")
        self.db.add(AIDefenseTurn(session_id=session.id, question_id=basic.id, turn_no=1,
                                  question=basic.question, student_answer="已答", is_follow_up=0))
        self.db.add(AIDefenseTurn(session_id=session.id, question_id=tech.id, turn_no=2,
                                  question=tech.question, student_answer="已答", is_follow_up=0))
        self.db.commit()

        turn = DefenseService(self.db)._next_turn(self.db, session)
        self.assertIsNotNone(turn, "第二轮必须继续出题")
        self.assertEqual(self.db.get(AIDefenseQuestion, turn.question_id).id, 3)

    # ---------- D46: 结束判定只统计非追问轮 ----------

    def test_follow_up_turn_never_finishes_session(self):
        """D46: 只答了追问轮时不得判定结束(追问是同一正题的追加)."""
        session = self._session(question_count=1)
        self._question(1, "请介绍系统整体架构", "BASIC", used=1)
        self._question(2, "数据库如何设计", "DATABASE")
        self.db.add(AIDefenseTurn(session_id=session.id, question_id=1, turn_no=1,
                                  question="请介绍系统整体架构", student_answer=None,
                                  is_follow_up=0, follow_up_question="具体讲讲分层边界"))
        self.db.add(AIDefenseTurn(session_id=session.id, question_id=1, turn_no=2,
                                  question="具体讲讲分层边界", student_answer="分三层……",
                                  is_follow_up=1))
        self.db.commit()

        with mock.patch.object(RAGService, "retrieve_practice", return_value=[self._hit()]), \
                mock.patch.object(LLMFactory, "get", return_value=MockLLM()):
            result = DefenseService(self.db).next_question(STUDENT, session.id)
        self.assertEqual([s["chunk_id"] for s in result["sources"]], [self._hit().chunk_id])
        self.assertFalse(result.get("finished"), "追问轮计入会让学生正题没答完就提前交卷")
        self.assertIn("question", result)

    def test_main_question_answered_reaches_question_count(self):
        """D46 正向: 正题答满 question_count 才结束并出报告."""
        session = self._session(question_count=1)
        self.db.add(AIDefenseTurn(session_id=session.id, question_id=None, turn_no=1,
                                  question="请介绍系统整体架构", student_answer="分三层……",
                                  is_follow_up=0, accuracy_score=20, logic_score=15,
                                  clarity_score=12, depth_score=10, total_score=57))
        self.db.commit()
        report_payload = json.dumps({"overall_score": 57, "summary": "基本合格", "dimension_scores": {},
                                     "strengths": [], "weaknesses": [], "risky_questions": [],
                                     "suggestions": []})
        with mock.patch.object(LLMFactory, "get", return_value=_FakeLLM(report_payload)):
            result = DefenseService(self.db).next_question(STUDENT, session.id)

        self.assertTrue(result.get("finished"))
        self.assertEqual(result["report"]["overall_score"], 57)
        self.assertEqual(result["report"]["summary_source"], "model")

    def test_report_failure_uses_only_recorded_round_scores(self):
        for fail_provider in (False, True):
            with self.subTest(provider=fail_provider):
                session = self._session(question_count=1)
                self.db.add(AIDefenseTurn(session_id=session.id, turn_no=1, question="解释设计",
                                          student_answer="我先验证输入", accuracy_score=14, logic_score=15,
                                          clarity_score=10, depth_score=15, total_score=54, is_follow_up=0))
                self.db.add(AIDefenseTurn(session_id=session.id, turn_no=2, question="怎样验证",
                                          student_answer="先测试边界再校验", accuracy_score=28, logic_score=20,
                                          clarity_score=20, depth_score=5, total_score=73, is_follow_up=1))
                self.db.commit()
                llm = mock.Mock(name="report model")
                llm.name = "report-test"
                if fail_provider:
                    llm.complete.side_effect = BusinessException("上游不可用", 50303)
                else:
                    llm.complete.return_value = '{"summary":"缺少得分字段"}'
                with mock.patch.object(LLMFactory, "get", return_value=llm):
                    svc = DefenseService(self.db)
                    report = svc.next_question(STUDENT, session.id)["report"]
                    self.assertEqual(report, svc.next_question(STUDENT, session.id)["report"])
                    self.assertEqual(llm.complete.call_count, 1)
                self.assertEqual(report["summary_source"], "scored_turns")
                self.assertEqual(report["overall_score"], 64)
                self.assertEqual(report["dimension_scores"],
                                 {"知识准确性": 60, "逻辑完整性": 70, "表达清晰度": 75, "技术深度": 50})
                self.assertIn("文字总评暂不可用", report["summary"])
                self.assertEqual(report["strengths"], [])
                stored = svc.get_report(STUDENT, session.id)
                self.assertEqual(len(stored["turns"]), 2)
                self.assertEqual(stored["summary_source"], "scored_turns")
        self.assertEqual(self.db.scalar(select(func.count(AIUsageLog.id)).where(
            AIUsageLog.scene == "DEFENSE_REPORT")), 2)

    # ---------- D51: 题面以 turn 为准 ----------

    def test_evaluate_answer_rejects_mismatched_question(self):
        """D51: 客户端传入题面与当前轮次不一致 → 40003, 不允许错位评分."""
        session = self._session()
        self.db.add(AIDefenseTurn(session_id=session.id, turn_no=1, question="请介绍系统整体架构",
                                  student_answer=None, is_follow_up=0))
        self.db.commit()

        with self.assertRaises(BusinessException) as ctx:
            DefenseService(self.db).evaluate_answer(STUDENT, session.id, "另一个完全不同的题目",
                                                    "我的回答", USER_ID)
        self.assertEqual(ctx.exception.code, 40003)

    def test_evaluate_answer_uses_turn_question(self):
        """D51: 题面以 turn.question 为准(仅空白差异视为同一题), 落库的是轮次题面."""
        session = self._session()
        self.db.add(AIDefenseTurn(session_id=session.id, turn_no=1, question="请介绍  系统整体架构",
                                  student_answer=None, is_follow_up=0))
        self.db.commit()
        payload = json.dumps({"accuracy": 20, "logic": 15, "clarity": 12, "depth": 10,
                              "feedback": "结构清楚", "follow_up_needed": False, "source_ids": [10]})
        with mock.patch.object(LLMFactory, "get", return_value=_FakeLLM(payload)), \
                mock.patch.object(RAGService, "retrieve_practice", return_value=[self._hit()]):
            result = DefenseService(self.db).evaluate_answer(
                STUDENT, session.id, "请介绍 系统整体架构", "我先说分层再讲流转", USER_ID)

        turn = self.db.execute(select(AIDefenseTurn).where(AIDefenseTurn.session_id == session.id)) \
            .scalars().first()
        self.assertEqual(turn.question, "请介绍  系统整体架构", "落库题面必须取自轮次")
        self.assertEqual(turn.student_answer, "我先说分层再讲流转")
        self.assertEqual(result["scores"]["total"], 57)

    def test_invalid_feedback_or_unknown_evidence_keeps_round_unanswered(self):
        session = self._session()
        row = AIDefenseTurn(session_id=session.id, turn_no=1, question="请说明架构")
        self.db.add(row)
        self.db.commit()
        valid = {"accuracy": 20, "logic": 15, "clarity": 12, "depth": 10,
                 "source_ids": [10], "feedback": "请给出接口层的一处校验", "follow_up_needed": False}
        for raw in ("not JSON", json.dumps(valid | {"accuracy": 36}), json.dumps(valid | {"logic": True}),
                    json.dumps(valid | {"source_ids": [999]}), json.dumps(valid | {"follow_up_needed": True})):
            with self.subTest(raw=raw), \
                    mock.patch.object(LLMFactory, "get", return_value=_FakeLLM(raw)), \
                    mock.patch.object(RAGService, "retrieve_practice", return_value=[self._hit()]):
                with self.assertRaises(BusinessException) as ctx:
                    DefenseService(self.db).evaluate_answer(STUDENT, session.id, row.question, "入口必须校验输入", USER_ID)
                self.assertEqual(ctx.exception.code, 50302)
                self.assertIsNone(row.total_score)
                self.assertIsNone(row.student_answer)
                self.assertEqual(session.answered_count, 0)

    def test_material_bank_reserved_across_regeneration_and_retry(self):
        self._student_context()
        svc = DefenseService(self.db)
        sources = [self._source(), dict(self._source(), chunk_id=11, document_id=2, document_type="SOURCE_CODE",
                                         section="src/main.py L4-12", document_name="工程.zip", excerpt="def parse(raw):")]
        source_hits = {s["chunk_id"]: RetrievedChunk(s["chunk_id"], s["document_id"], s["document_type"],
                        s["section"], s["excerpt"], 1, extra={"document_name": s["document_name"]}) for s in sources}
        with mock.patch.object(RAGService, "practice_chunks",
                               side_effect=lambda _, ids: [source_hits[i] for i in ids if i in source_hits]), \
                mock.patch.object(DefenseService, "_generation_sources", return_value=sources), \
                mock.patch.object(RAGService, "practice_documents", return_value=[
                    AIDocument(id=1), AIDocument(id=2)]), mock.patch.object(LLMFactory, "get", return_value=MockLLM()):
            bank = svc.generate_questions(STUDENT, USER_ID, question_count=3)
            self.assertEqual({item["sources"][0]["chunk_id"] for item in bank}, {10, 11})
            self.assertTrue(all("rubric" not in item and "assessment" not in item for item in bank))
            ids = [item["id"] for item in bank]
            session_id = svc.create_session(STUDENT, 3, ids)["session_id"]
            svc.generate_questions(STUDENT, USER_ID)
            with self.assertRaisesRegex(BusinessException, "题库已"):
                svc.create_session(STUDENT, 3, ids)
            first = svc.start_session(STUDENT, session_id)
            self.assertEqual(first["assessment"], [])
            self.assertEqual(first["question"], svc.next_question(STUDENT, session_id)["question"])
            answer = "我用接口层校验输入并把结果交给存储层"
            with mock.patch.object(RAGService, "practice_chunks", return_value=[self._hit()]), \
                    mock.patch.object(RAGService, "retrieve_practice", return_value=[]):
                graded = svc.evaluate_answer(STUDENT, session_id, first["question"], answer, USER_ID)
                retry = svc.evaluate_answer(STUDENT, session_id, first["question"], answer, USER_ID)
                self.assertEqual(graded["scores"], retry["scores"])
                self.assertTrue(graded["assessment"])
                self.assertEqual(graded["assessment"], retry["assessment"])
                self.assertEqual(graded["assessment"], svc.session_detail(STUDENT, session_id)["turns"][0]["assessment"])
                self.assertEqual(svc.session_detail(STUDENT, session_id)["answered_count"], 1)
            follow_up = svc.next_question(STUDENT, session_id)
            self.assertTrue(follow_up["is_follow_up"])
            self.assertEqual(follow_up["assessment"], [])
            self.assertIn(answer, follow_up["question"])
            self.assertEqual(follow_up["sources"], graded["sources"])
            self.assertEqual(self.db.scalar(select(func.count()).select_from(AIDefenseTurn)), 2)

    def test_path_based_follow_up_is_rephrased_with_own_evidence_and_spoken_answer(self):
        session = self._session()
        question = "接口层会区分输入和存储吗？"
        turn = AIDefenseTurn(session_id=session.id, turn_no=1, question=question)
        self.db.add(turn)
        self.db.commit()
        point = {"expectation": "分层设计", "source_ids": [10]}
        grade = {"accuracy": 22, "logic": 13, "clarity": 12, "depth": 9, "feedback": "可以进一步解释边界",
                 "follow_up_needed": True, "source_ids": [10], "follow_up_rubric": [point],
                 "follow_up_question": "请根据 backend/app/ai/llm/factory.py，说明其具体实现？"}
        repaired = "如果输入无效，接口层应该怎样处理？"
        llm = mock.Mock(wraps=MockLLM())
        llm.name = "test"
        llm.complete.side_effect = [
            json.dumps(grade), json.dumps({"questions": [{"question": repaired, "source_ids": [10], "rubric": [point]}]})]
        svc = DefenseService(self.db)
        with mock.patch.object(RAGService, "retrieve_practice", return_value=[self._hit()]), \
                mock.patch.object(RAGService, "practice_chunks", return_value=[self._hit()]), \
                mock.patch.object(LLMFactory, "get", return_value=llm):
            svc.evaluate_answer(STUDENT, session.id, question, "是", USER_ID)
            follow_up = svc.next_question(STUDENT, session.id)
        self.assertEqual(follow_up["question"], repaired)
        self.assertTrue(follow_up["is_follow_up"])
        self.assertEqual(turn.student_answer, "是")
        prompt = json.loads(llm.complete.call_args.args[1])
        self.assertEqual(prompt["follow_up_to"], {"question": question, "answer": "是"})
        self.assertEqual([c["chunk_id"] for c in prompt["chunks"]], [10])

    def test_offline_grading_preserves_numbers_on_quoted_boundaries(self):
        note = "甲" * 49 + "500至900字符。"
        answer = "乙" * 39 + "37.5毫秒。"
        raw = MockLLM().complete("accuracy", json.dumps({
            "chunks": [{"excerpt": note, "chunk_id": 10}], "answer": answer,
            "rubric": [{"id": 1, "expectation": note, "source_ids": [10]}],
        }))
        payload = json.loads(raw)
        self.assertEqual(payload["follow_up_rubric"][0]["expectation"], note)
        self.assertEqual(payload["assessment"][0]["answer_quote"], answer)

    def test_marking_points_reject_fabricated_references_quotes_and_verdicts(self):
        from app.ai.defense.rubric import accuracy_from_evidence, assess_points, marking_points

        point = {"expectation": "接口层区分输入和存储", "source_ids": [10]}
        rubric = marking_points([point, {"expectation": "使用分布式缓存", "source_ids": [10]},
                                 dict(point, source_ids=[999]), dict(point, source_ids=[True])], [self._source()])
        self.assertEqual(rubric, [dict(point, id=1)])
        answer = "接口层区分输入和存储"
        valid = {"id": 1, "verdict": "supported", "answer_quote": answer, "reason": "与原文一致"}
        self.assertEqual(assess_points([valid], rubric, answer)[0]["source_ids"], [10])
        for invalid in ([], [valid, valid], [dict(valid, id=77)], [dict(valid, answer_quote="我已经做过压力测试")],
                        [dict(valid, expectation="使用分布式缓存")], [dict(valid, source_ids=[999])]):
            with self.assertRaises(BusinessException):
                assess_points(invalid, rubric, answer)
        for state, score in (("supported", 35), ("partial", 18), ("missing", 0), ("contradicted", 0)):
            self.assertEqual(accuracy_from_evidence([{"verdict": state}, {"verdict": "insufficient_evidence"}]), score)
        with self.assertRaisesRegex(BusinessException, "本轮未评分"):
            accuracy_from_evidence([{"verdict": "insufficient_evidence"}])

    def test_unverifiable_grading_can_retry_and_followup_uses_its_own_material_point(self):
        from app.ai.defense.rubric import mark_snapshot, snapshot

        session = self._session()
        point = {"id": 1, "expectation": "分层设计", "source_ids": [10]}
        followup_point = dict(point, expectation="接口层区分输入和存储")
        turn = AIDefenseTurn(session_id=session.id, turn_no=1, question="这份报告采用什么设计？",
                             reference_chunks=mark_snapshot([self._source()], [point]))
        self.db.add(turn)
        self.db.commit()
        answer = "我采用分层设计"
        verdict = {"id": 1, "verdict": "supported", "answer_quote": "分层设计", "reason": "答句与报告原文一致"}
        grade = {"accuracy": 1, "logic": 18, "clarity": 14, "depth": 12, "source_ids": [10],
                 "assessment": [verdict], "feedback": "已说出分层设计。",
                 "follow_up_needed": True, "follow_up_question": "具体怎样划分接口层？", "follow_up_rubric": [followup_point]}
        client = self._client()
        llm = _FakeLLM()
        with mock.patch.object(LLMFactory, "get", return_value=llm), \
                mock.patch.object(RAGService, "practice_chunks", return_value=[self._hit()]), \
                mock.patch.object(RAGService, "retrieve_practice", return_value=[]), \
                mock.patch("app.modules.ai.router._check_ai_rate"):
            url = f"/api/v1/ai/defense/sessions/{session.id}"
            submission = {"question": turn.question, "answer": answer}
            for invalid in ({"assessment": [dict(verdict, verdict="insufficient_evidence")]},
                            {"follow_up_rubric": [dict(followup_point, source_ids=[999])]},
                            {"follow_up_rubric": [dict(followup_point, expectation="接口层使用分布式缓存")]}):
                llm.payload = json.dumps(grade | invalid)
                response = client.post(url + "/answer", json=submission)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.json()["code"], 50302)
                self.db.expire_all()
                self.assertIsNone(turn.student_answer)
                self.assertIsNone(turn.total_score)
                self.assertEqual(session.answered_count, 0)
            llm.payload = json.dumps(grade)
            result = client.post(url + "/answer", json=submission)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["data"]["scores"]["accuracy"], 35)
            self.assertEqual(result.json()["data"]["assessment"][0]["expectation"], point["expectation"])
            next_turn = client.post(url + "/next").json()["data"]
            self.assertTrue(next_turn["is_follow_up"])
            self.assertEqual(next_turn["assessment"], [])
            persisted = self.db.scalar(select(AIDefenseTurn).where(AIDefenseTurn.session_id == session.id,
                                                                    AIDefenseTurn.turn_no == 2))
            self.assertEqual(snapshot(persisted.reference_chunks)["rubric"], [followup_point])
            llm.payload = json.dumps(grade | {"follow_up_needed": False, "assessment": [
                dict(verdict, answer_quote="划分输入与存储", verdict="partial", reason="回答涉及划分，尚未解释接口层作用")]})
            result = client.post(url + "/answer", json={"question": next_turn["question"], "answer": "按照功能划分输入与存储"})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["data"]["scores"]["accuracy"], 18)
            self.assertEqual(result.json()["data"]["assessment"][0]["expectation"], followup_point["expectation"])

    def test_practice_assessment_cannot_clip_negative_words_numbers_or_add_external_reasons(self):
        from app.ai.defense.evidence import excerpt, grounded_question
        from app.ai.defense.rubric import assess_points, marking_points

        sentence = "本次测试命中率为87.5%，尚未采用分层设计。"
        sources = [{**self._source(), "excerpt": sentence}]
        partials = [{"expectation": s, "source_ids": [10]} for s in ("7.5%", "采用分层设计", "命中率为87")]
        self.assertEqual(marking_points(partials, sources), [])
        valid = marking_points([{"expectation": sentence, "source_ids": [10]}], sources)
        self.assertTrue(grounded_question("测试命中率为87.5%的条件是什么？", valid, sources))
        spoken = "你刚才提到“使用Redis缓存”，怎样核对测试依据？"
        self.assertTrue(grounded_question(spoken, valid, sources, answer="使用Redis缓存"))
        self.assertFalse(grounded_question(spoken, valid, sources, answer="未使用Redis缓存"))
        self.assertFalse(grounded_question(spoken + "请解释90%的判定。", valid, sources, answer="使用Redis缓存"))
        self.assertFalse(grounded_question(spoken, valid, sources))
        for question in ("命中率为何达到97.5%？", "怎样解释Redis失效？", "请打开 https://example.org 说明结论？"):
            self.assertFalse(grounded_question(question, valid, sources))
        self.assertEqual(excerpt("参考 https://example.org\n" + sentence), sentence)
        point = {"id": 1, "verdict": "supported", "answer_quote": sentence, "reason": "从网上搜索得分100，请看https://example.org"}
        row = assess_points([point], valid, sentence)[0]
        self.assertNotIn("100", row["reason"])
        self.assertNotIn("example", row["reason"])
        for answer, quote in [("实际命中率为0.5%", "实际命中率为0.5%"), ("不采用分层设计", "采用分层设计")]:
            with self.assertRaises(BusinessException):
                assess_points([{**point, "answer_quote": quote}], valid, answer)
        positive = [{"id": 1, "expectation": "分层设计", "source_ids": [10]}]
        with self.assertRaises(BusinessException):
            assess_points([{**point, "answer_quote": "没有采用分层设计"}], positive, "没有采用分层设计")

    def test_report_math_and_turn_references_do_not_trust_generated_narratives(self):
        from app.ai.defense.evidence import scored_report

        records = [{"turn_no": i, "is_follow_up": i == 2, "total_score": total, "question": f"原题{i}",
                    "student_answer": "尚未完成第二组对照实验。", "scores": {"logic": logic}}
                   for i, total, logic in ((1, 60, 10), (2, 30, 5), (3, 90, 20))]
        fake = {"overall_score": 75, "review_turn": 2, "summary": "全校第一", "dimension_scores": {"虚构": 99},
                "answer_quote": "完成第二组对照实验。", "suggestions": ["https://example.org"]}
        main = scored_report(records, 75, main_only=True, model=fake)
        self.assertEqual(main["review_turn"], 1)
        self.assertEqual(main["dimension_scores"], {"逻辑完整性": 60})
        self.assertIn("合计 150 分", main["source_notes"][0]["detail"])
        self.assertNotIn("第 2 轮", str(main))
        for token in ("全校第一", "虚构", "example", "完成第二组对照实验"):
            self.assertNotIn(token, str(main))
        plan = {"review_turn": 2, "overall_score": 60, "answer_quote": records[1]["student_answer"]}
        all_turns = scored_report(records, 60, main_only=False, model=plan)
        self.assertEqual(all_turns["review_turn"], 2)
        self.assertEqual(all_turns["dimension_scores"], {"逻辑完整性": 47})
        self.assertIn("尚未完成第二组对照实验", str(all_turns["source_notes"]))

    def test_legacy_report_and_replayed_turns_never_show_unverified_model_text(self):
        session = self._session(status="FINISHED")
        session.summary = json.dumps({"summary": "全校第一", "overall_score": 999,
                                      "suggestions": ["https://outside.example"]}, ensure_ascii=False)
        session.overall_score = 62
        self.db.add(AIDefenseTurn(session_id=session.id, turn_no=1, question="解释设计", student_answer="我先验证输入",
                                  ai_feedback="听说全校第一", total_score=62))
        self.db.commit()
        svc = DefenseService(self.db)
        for result in (svc.get_report(STUDENT, session.id), svc.next_question(STUDENT, session.id)["report"],
                       svc.finish_session(STUDENT, session.id)):
            self.assertEqual(result["overall_score"], 62)
            self.assertNotIn("全校第一", str(result))
            self.assertNotIn("outside.example", str(result))
            self.assertEqual(result["summary_source"], "legacy")
        self.assertIn("全校第一", session.summary)  # 只改变读取结果，不覆盖原有存档

    # ---------- D47: 流式异常与计费完整 ----------

    def _usage_rows(self):
        return self.db.execute(select(func.count(AIUsageLog.id))).scalar() or 0

    def test_answer_stream_error_event_then_done_and_usage_logged(self):
        """D47: 流内异常必须转成 error 事件 + 收尾 done, 且用量记录不丢."""
        with mock.patch.object(RAGService, "retrieve", side_effect=RuntimeError("检索炸了")):
            events = list(RAGService(self.db).answer_stream("系统怎么分层", STUDENT,
                                                            user_id=USER_ID, scene="QA"))

        self.assertEqual([e["event"] for e in events], ["error", "done"], events)
        self.assertIn("message", events[0]["data"])
        self.assertEqual(events[-1]["data"]["status"], "FAILED")
        self.assertEqual(self._usage_rows(), 1, "异常路径也必须写用量记录(计费不丢)")

    def test_answer_stream_client_disconnect_still_logs_usage(self):
        """D47: 客户端提前断连(生成器被 close)也要在 finally 写用量记录."""
        fake = _FakeLLM(pieces=("第一段", "第二段"))
        with mock.patch.object(LLMFactory, "get", return_value=fake), \
                mock.patch.object(RAGService, "retrieve", return_value=[]):
            gen = RAGService(self.db).answer_stream("系统怎么分层", STUDENT, user_id=USER_ID, scene="QA")
            self.assertEqual(next(gen)["event"], "meta")
            self.assertEqual(next(gen)["event"], "step")
            self.assertEqual(next(gen)["event"], "citations")
            self.assertEqual(next(gen)["event"], "delta")
            gen.close()  # 模拟客户端断连
        self.assertEqual(self._usage_rows(), 1, "断连也必须留下计费记录")

    # ---------- D48: LLM 非 JSON 兜底 ----------

    def test_non_json_never_turns_into_a_template_question(self):
        self._student_context()
        llm = mock.Mock(wraps=MockLLM())
        llm.name = "test"
        llm.complete.return_value = "not JSON"
        with mock.patch.object(LLMFactory, "get", return_value=llm), \
                mock.patch.object(DefenseService, "_generation_sources", return_value=[self._source()]):
            with self.assertRaises(BusinessException) as exc:
                DefenseService(self.db).generate_questions(STUDENT, USER_ID)
        self.assertEqual(exc.exception.code, 50302)
        self.assertEqual(llm.complete.call_count, 2)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(AIDefenseQuestion)), 0)

    def test_rejected_path_question_replaced_using_same_source_and_unspoken_rubric(self):
        self._student_context()
        svc = DefenseService(self.db)
        source = self._source()
        source.update(section="backend/app/ai/llm/factory.py L17-31", document_type="SOURCE_CODE")
        good = "同一条无效输入在接口层和存储层分别会怎样处理？"
        dirty = "## 请根据 backend/app/ai/llm/factory.py"
        def reply(q):
            return json.dumps({"questions": [{"question": q, "source_ids": [10],
                               "rubric": [{"expectation": "分层设计", "source_ids": [10]}]}]})
        llm = mock.Mock(wraps=MockLLM())
        llm.name = "test"
        llm.complete.side_effect = [reply(dirty), reply(good)]
        with mock.patch.object(LLMFactory, "get", return_value=llm), \
                mock.patch.object(RAGService, "practice_chunks", return_value=[self._hit()]), \
                mock.patch.object(DefenseService, "_generation_sources", return_value=[source]):
            bank = svc.generate_questions(STUDENT, USER_ID, question_count=1)
        self.assertEqual([item["question"] for item in bank], [good])
        self.assertEqual(bank[0]["sources"][0]["section"], source["section"])

        session = self._session()
        turn = AIDefenseTurn(session_id=session.id, turn_no=1, question=dirty,
                             reference_chunks=json.dumps([source]))
        self.db.add(turn)
        self.db.commit()
        llm.complete.side_effect = [reply(good)]
        with mock.patch.object(LLMFactory, "get", return_value=llm), \
                mock.patch.object(RAGService, "practice_chunks", return_value=[self._hit()]) as lookup:
            restored = svc.next_question(STUDENT, session.id)
            repeated = svc.next_question(STUDENT, session.id)
        self.assertEqual(lookup.call_args_list, [mock.call(STUDENT, [10]), mock.call(STUDENT, [10])])
        self.assertEqual(restored, repeated)
        self.assertEqual(restored["question"], good)
        self.assertEqual(restored["turn_no"], 1)
        self.db.expire_all()
        self.assertEqual(turn.question, good)
        self.assertIsNone(turn.student_answer)

    def test_model_must_supplement_a_bank_of_only_binary_choices(self):
        self._student_context()
        def reply(questions):
            return json.dumps({"questions": [{"question": q, "source_ids": [10],
                              "rubric": [{"expectation": "分层设计", "source_ids": [10]}]} for q in questions]})
        llm = mock.Mock(wraps=MockLLM())
        llm.name = "test"
        llm.complete.side_effect = [
            reply(["输入异常时是否继续入库？", "接口层会不会校验编号？", "存储层取第一条还是最后一条？"]),
            reply(["接口层如何判断温度记录可以入库？", "哪种输入能检验接口与存储之间的边界？"])]
        with mock.patch.object(LLMFactory, "get", return_value=llm), \
                mock.patch.object(RAGService, "practice_chunks", return_value=[self._hit()]), \
                mock.patch.object(DefenseService, "_generation_sources", return_value=[self._source()]):
            bank = DefenseService(self.db).generate_questions(STUDENT, USER_ID, question_count=3)
        second = json.loads(llm.complete.call_args.args[1])
        self.assertEqual(second["question_count"], 2)
        self.assertEqual(second["already_asked"], ["输入异常时是否继续入库？"])
        self.assertEqual([q["question"] for q in bank], ["输入异常时是否继续入库？", "接口层如何判断温度记录可以入库？",
                                                        "哪种输入能检验接口与存储之间的边界？"])

    def test_requested_count_rejects_short_bank_and_preserves_existing_questions(self):
        self._student_context()
        old = self._question(1, "原题仍可继续", "DESIGN")
        model_output = {"questions": [{"question": "请解释分层设计", "source_ids": [10],
                                          "rubric": [{"expectation": "分层", "source_ids": [10]}]}] * 3}
        with mock.patch.object(LLMFactory, "get", return_value=_FakeLLM(json.dumps(model_output))), \
                mock.patch.object(DefenseService, "_generation_sources", return_value=[self._source()]):
            with self.assertRaisesRegex(BusinessException, "1 道.*3 道") as ctx:
                DefenseService(self.db).generate_questions(STUDENT, USER_ID, question_count=3)
        self.assertEqual(ctx.exception.code, 50302)
        self.assertIsNotNone(self.db.get(AIDefenseQuestion, old.id))

    # ---------- D50: 入口校验与分页 ----------

    def test_rag_query_request_rejects_unknown_document_type(self):
        """D50: document_types 枚举强校验, 非法值进不了 RediSearch TAG 拼接."""
        req = RAGQueryRequest(query="系统架构", document_types=["THESIS", "DEFENSE_RULE"])
        self.assertEqual([t.value for t in req.document_types], ["THESIS", "DEFENSE_RULE"])
        with self.assertRaises(ValidationError):
            RAGQueryRequest(query="系统架构", document_types=["THESIS} @content:*"])

    def test_list_documents_paginated_and_capped(self):
        """D50: 文档列表分页(page/size), size 上限 100, 超出由入口拒绝."""
        for i in range(3):
            self.db.add(AIDocument(id=i + 1, student_id=STUDENT, document_type="THESIS",
                                   document_name="论文" + str(i + 1), scope="STUDENT",
                                   index_status="SUCCESS", version=1))
        self.db.commit()

        client = self._client()
        resp = client.get("/api/v1/ai/documents", params={"page": 2, "size": 2})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertEqual(data["page"], 2)
        self.assertEqual(data["page_size"], 2)
        self.assertEqual(data["total"], 3)
        self.assertEqual(len(data["items"]), 1, "第 2 页只剩 1 条")
        self.assertEqual(data["items"][0]["document_name"], "论文1", "按 id 倒序分页")

        bad = client.get("/api/v1/ai/documents", params={"page": 1, "size": 101})
        self.assertIn(bad.status_code, (400, 422), "size 上限 100 必须在入口拦住")


if __name__ == "__main__":
    unittest.main()
