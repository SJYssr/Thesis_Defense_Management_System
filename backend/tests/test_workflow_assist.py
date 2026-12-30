"""A1 单元测试: 统一流程 AI 辅助引擎(10场景)、权限/盲审/隐私隔离与三端首页行动简报."""
from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.llm.factory import MockLLM
from app.ai.workflow_assist import WorkflowAssistService
from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException, register_exception_handlers
from app.core.permissions import CurrentUser, get_current_user
from app.db.base import Base
from app.db.session import get_db
from app.models import all as _models  # noqa: F401
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationSchedule,
    GraduationTopic,
    GuidanceRecord,
    OpeningReport,
    TaskBook,
)
from app.models.defense import (
    ArchiveConsent,
    ArchivePackage,
    DefenseAssignment,
    DefenseExaminer,
    DefenseResult,
    DefenseSession,
    ExcellenceNomination,
)
from app.models.system import SystemConfig
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.ai.router import router as ai_router
from app.shared.terminology import DEFAULT_TASK_BOOK_SCHEDULE_ITEMS


def _parse_sse(raw: str) -> list[tuple[str, dict | str]]:
    out = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        ev, data = "", ""
        for line in block.split("\n"):
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if ev:
            try:
                out.append((ev, json.loads(data)))
            except ValueError:
                out.append((ev, data))
    return out


class WorkflowAssistTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        seq = [100]

        @event.listens_for(Session, "before_flush")
        def _ids(session, *_):
            if session.get_bind() is not self.engine:
                return
            for obj in session.new:
                if hasattr(obj, "id") and getattr(obj, "id", None) is None:
                    obj.id = seq[0]
                    seq[0] += 1

        self.current_user: CurrentUser | None = None
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(ai_router, prefix="/api/v1")

        def override_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = lambda: self.current_user
        self.client = TestClient(app)

        db = self.SessionLocal()
        try:
            db.add(GraduationSchedule(id=1, academic_year="2025-2026", is_active=1))
            db.add(SystemConfig(key="ai_defense_enabled", value="true"))
            u_admin = SysUser(username="admin", password_hash="x", real_name="教务", role="ADMIN", status=1)
            u_t1 = SysUser(username="t1", password_hash="x", real_name="张导师", role="TEACHER", status=1)
            u_t2 = SysUser(username="t2", password_hash="x", real_name="王评委", role="TEACHER", status=1)
            u_s1 = SysUser(username="s1", password_hash="x", real_name="机密姓名学生", role="STUDENT", status=1)
            db.add_all([u_admin, u_t1, u_t2, u_s1])
            db.flush()
            tp1 = TeacherProfile(user_id=u_t1.id, teacher_no="T01")
            tp2 = TeacherProfile(user_id=u_t2.id, teacher_no="T02")
            sp1 = StudentProfile(user_id=u_s1.id, student_no="SECRET-2025001")
            db.add_all([tp1, tp2, sp1])
            db.flush()

            topic = GraduationTopic(title="基于 Spark 与微信小程序的餐厅推荐系统设计", teacher_id=tp1.id, status="PUBLISHED")
            db.add(topic)
            db.flush()
            cycle = GraduationCycle(student_id=sp1.id, academic_year="2025-2026", teacher_id=tp1.id, topic_id=topic.id, status="ACTIVE")
            db.add(cycle)
            db.flush()
            op = OpeningReport(
                cycle_id=cycle.id, student_id=sp1.id, topic_id=topic.id, teacher_id=tp1.id,
                title=topic.title, research_background="采用 mysql 与 vue", status="SUBMITTED", current_version=1,
            )
            fin = FinalDefense(cycle_id=cycle.id, student_id=sp1.id, topic_id=topic.id, teacher_id=tp1.id, summary="已完成原型", status="APPROVED")
            gr = GuidanceRecord(
                cycle_id=cycle.id, student_id=sp1.id, teacher_id=tp1.id, week_no=3,
                guidance_date=date.today(), student_summary="完成登录模块与数据库设计", status="PENDING_FEEDBACK",
            )
            db.add_all([op, fin, gr])
            db.flush()

            now = datetime.now()
            sess = DefenseSession(
                academic_year="2025-2026", stage="FINAL", title="盲审第1组",
                starts_at=now, ends_at=now + timedelta(hours=2), status="IN_PROGRESS", capacity=10, is_blind=True,
            )
            db.add(sess)
            db.flush()
            db.add(DefenseExaminer(session_id=sess.id, teacher_id=tp2.id, examiner_role="CHAIR"))
            asgn = DefenseAssignment(session_id=sess.id, cycle_id=cycle.id, seat_status="ATTENDED", anonymous_code="BLIND-001")
            db.add(asgn)
            db.flush()
            res = DefenseResult(assignment_id=asgn.id, cycle_id=cycle.id, stage="FINAL", score=95, decision="PASS", status="PUBLISHED")
            db.add(res)
            db.flush()
            pkg = ArchivePackage(
                cycle_id=cycle.id, student_id=sp1.id, teacher_id=tp1.id, result_id=res.id,
                title=topic.title, abstract="未授权私密摘要不应该出现在模型提示中", status="ARCHIVED",
            )
            db.add(pkg)
            nom = ExcellenceNomination(
                cycle_id=cycle.id, student_id=sp1.id, teacher_id=tp1.id, academic_year="2025-2026",
                award_level="UNIVERSITY", final_score=95, nomination_reason="工程完整，创新突出",
                nominated_by=u_t1.id, status="APPROVED",
            )
            db.add(nom)
            db.commit()

            self.admin = CurrentUser(id=u_admin.id, username="admin", real_name="教务", role="ADMIN", profile_id=None)
            self.t1 = CurrentUser(id=u_t1.id, username="t1", real_name="张导师", role="TEACHER", profile_id=tp1.id)
            self.t2 = CurrentUser(id=u_t2.id, username="t2", real_name="王评委", role="TEACHER", profile_id=tp2.id)
            self.s1 = CurrentUser(id=u_s1.id, username="s1", real_name="机密姓名学生", role="STUDENT", profile_id=sp1.id)
            self.cycle_id = cycle.id
            self.op_id = op.id
            self.gr_id = gr.id
            self.asgn_id = asgn.id
            self.nom_id = nom.id
        finally:
            db.close()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_topic_similarity_never_reveals_unpublished_titles_even_if_llm_fails(self):
        title = "基于 Spark 与微信小程序的餐厅推荐系统设计"
        with self.SessionLocal() as db:
            for status in ("PROPOSED", "DRAFT", "CLOSED", "PROPOSAL_REJECTED"):
                db.add(GraduationTopic(title=title + "未发布", status=status, teacher_id=self.t2.profile_id))
            db.commit()
            service = WorkflowAssistService(db)
            args = {"scene": "topic_audit", "payload": {"title": title}, "user": self.s1}
            prepared = service.preflight(**args)
            self.assertNotIn("未发布", prepared[1])
            self.assertEqual(len(prepared[2]["similar_topics"]), 1)
            with patch("app.ai.workflow_assist.LLMFactory.get", side_effect=RuntimeError("敏感信息")) as get_llm:
                stream = service.stream(**args, prepared=prepared)
                self.assertEqual(next(stream)["event"], "stage")
                meta = next(stream)
                self.assertEqual(meta["event"], "meta")
                self.assertEqual(meta["data"]["compared_count"], 1)
                self.assertEqual(meta["data"]["similar_topics"][0]["title"], title)
                get_llm.assert_not_called()
                events = {e["event"]: e["data"] for e in stream}
            self.assertNotIn("敏感信息", str(events))
            self.assertNotIn("未发布", str(events))
            self.assertTrue(events["result"]["degraded"])
            self.assertEqual(events["result"]["similar_topics"][0]["similarity"], 100)
            self.assertNotIn("score", events["result"])
            self.assertEqual(events["done"]["status"], "FAILED")

    def test_task_book_keeps_school_calendar_and_requires_nine_concrete_tasks(self):
        with self.SessionLocal() as db:
            *_, parse = WorkflowAssistService(db).preflight(
                scene="task_book_draft", payload={"cycle_id": self.cycle_id}, user=self.t1,
            )
            tasks = [f"交付成果 {i}" for i in range(1, 10)]
            data = {"main_tasks": "目标", "basic_requirements": "要求", "schedule_items": tasks}
            result = parse(json.dumps(data), {})
            self.assertEqual(result["schedule_items"], [
                {**row, "tasks": f"交付成果 {row['seq']}"} for row in DEFAULT_TASK_BOOK_SCHEDULE_ITEMS
            ])
            for broken in (tasks[:-1], [*tasks[:-1], "  "], [*tasks[:-1], {"date_range": "自定周次"}]):
                with self.assertRaises(ValueError):
                    parse(json.dumps({**data, "schedule_items": broken}), {})

    def test_only_pending_owned_records_and_previous_confirmed_weeks(self):
        with self.SessionLocal() as db:
            for week, status in [(1, "CONFIRMED"), (2, "PENDING_FEEDBACK"), (4, "CONFIRMED")]:
                db.add(GuidanceRecord(
                    student_id=self.s1.profile_id, teacher_id=self.t1.profile_id, cycle_id=self.cycle_id,
                    week_no=week, guidance_date=date.today(), status=status, student_summary=f"第{week}周",
                ))
            db.commit()
            service = WorkflowAssistService(db)
            args = {"scene": "guidance_feedback", "payload": {"record_id": self.gr_id}}
            with self.assertRaises(PermissionDeniedException):
                service.preflight(**args, user=self.t2)
            prepared = service.preflight(**args, user=self.t1)
            history = json.loads(prepared[1])["recent_history"]
            self.assertEqual([item["week_no"] for item in history], [1])
            with self.assertRaises(BusinessException):
                service.preflight(scene="stage_review_assist", user=self.t1, payload={
                    "stage": "opening", "report_id": self.op_id, "version": 2,
                })
            self.assertEqual(db.get(OpeningReport, self.op_id).status, "SUBMITTED")
            self.assertIsNone(db.get(GuidanceRecord, self.gr_id).teacher_feedback)

    def test_blind_notes_and_opening_questions_exclude_identity_and_later_stages(self):
        with self.SessionLocal() as db:
            assignment = db.get(DefenseAssignment, self.asgn_id)
            db.get(DefenseSession, assignment.session_id).stage = "OPENING"
            notes = "机密姓名学生 SECRET-2025001 向张导师 T01 说明了系统架构"
            db.get(OpeningReport, self.op_id).research_content = notes
            db.commit()
            service = WorkflowAssistService(db)
            for scene in ("defense_minutes_polish", "defense_questions"):
                payload = {"assignment_id": self.asgn_id, "qa_minutes": notes}
                with self.assertRaises(PermissionDeniedException):
                    service.preflight(scene=scene, payload=payload, user=self.t1)
                _, prompt, meta, mock, _ = service.preflight(scene=scene, payload=payload, user=self.t2)
                self.assertIn("系统架构", prompt)
                for excluded in ("机密姓名学生", "SECRET-2025001", "张导师", "T01", "已完成原型"):
                    self.assertNotIn(excluded, str((prompt, meta, mock)))
                self.assertNotIn("final", json.loads(prompt))

    def test_confirmed_during_generation_blocks_all_stale_content(self):
        from app.shared import state_machine as sm

        args = dict(scene="guidance_feedback", payload={"record_id": self.gr_id}, user=self.t1)
        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get") as get:
            llm = get.return_value
            llm.name = "streaming-model"

            def delayed(*_args, **_kwargs):
                yield '{"feedback":"过时建议'
                with self.SessionLocal() as other:
                    record = other.get(GuidanceRecord, self.gr_id)
                    sm.transition(other, sm.GUIDANCE, record, "confirm", self.t1, comment="手写反馈")
                    record.teacher_feedback = "手写反馈"
                    other.commit()
                yield '不应泄露"}'

            llm.stream.side_effect = delayed
            events = {e["event"]: e["data"] for e in WorkflowAssistService(db).stream(**args)}
            self.assertEqual(set(events), {"stage", "error", "done"})
            self.assertEqual(events["done"]["status"], "STALE")
            self.assertEqual(events["error"]["code"], "STALE_CONTEXT")
            self.assertNotIn("过时建议", str(events))
            self.assertEqual(db.get(GuidanceRecord, self.gr_id).teacher_feedback, "手写反馈")
            self.current_user = self.t1
            res = self.client.post("/api/v1/ai/workflow-assist/stream", json={"scene": args["scene"], "payload": args["payload"]})
            self.assertEqual(res.status_code, 409)
            self.assertEqual(get.call_count, 1, "过期预检不调用模型")

    def test_late_report_task_book_and_removed_examiner_are_discarded(self):
        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get", return_value=MockLLM()):
            svc = WorkflowAssistService(db)
            args = [
                dict(scene="stage_review_assist", payload={"stage": "opening", "report_id": self.op_id}, user=self.t1),
                dict(scene="task_book_draft", payload={"cycle_id": self.cycle_id}, user=self.t1),
                dict(scene="defense_questions", payload={"assignment_id": self.asgn_id}, user=self.t2),
                dict(scene="defense_minutes_polish", payload={"assignment_id": self.asgn_id, "qa_minutes": "关键技术是什么"}, user=self.t2),
            ]
            snapshots = [svc.preflight(**item) for item in args]
            with self.SessionLocal() as other:
                other.get(OpeningReport, self.op_id).research_background = "学生修订后的内容"
                cycle = other.get(GraduationCycle, self.cycle_id)
                other.add(TaskBook(cycle_id=cycle.id, teacher_id=cycle.teacher_id, topic_id=cycle.topic_id,
                                   student_id=cycle.student_id, main_tasks="另一窗口已保存的任务", status="DRAFT"))
                other.delete(other.scalar(select(DefenseExaminer)))
                other.commit()
            for item, prepared in zip(args, snapshots):
                with self.subTest(scene=item["scene"]):
                    events = {e["event"]: e["data"] for e in svc.stream(**item, prepared=prepared)}
                    self.assertEqual(set(events), {"stage", "error", "done"})
                    self.assertEqual(events["error"]["code"], "STALE_CONTEXT")
            with self.assertRaises(ConflictException):
                svc.preflight(scene="task_book_draft", user=self.t1, payload={
                    "cycle_id": self.cycle_id, "expected_version": snapshots[1][2]["version"],
                })

    def test_revoked_consent_drops_inflight_digest_and_withdrawal_cannot_reuse_an_older_grade(self):
        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get", return_value=MockLLM()):
            svc = WorkflowAssistService(db)
            package = db.scalar(select(ArchivePackage))
            grant = ArchiveConsent(package_id=package.id, student_user_id=self.s1.id,
                                   visibility="METADATA", consented_at=datetime.now())
            db.add(grant)
            db.commit()
            digest = dict(scene="showcase_digest", user=self.s1, payload={"nomination_id": self.nom_id})
            prepared = svc.preflight(**digest)
            self.assertTrue(prepared[2]["consent_metadata"])
            prompt = json.loads(prepared[1])
            for field in ("student_no", "student_name", "final_score", "review_comment", "nomination_reason"):
                self.assertNotIn(field, prompt)
            grant.revoked_at = datetime.now()
            db.commit()
            events = {e["event"]: e["data"] for e in svc.stream(**digest, prepared=prepared)}
            self.assertEqual(set(events), {"stage", "error", "done"})
            self.assertEqual(events["error"]["code"], "STALE_CONTEXT")
            self.assertFalse(svc.preflight(**digest)[2]["consent_metadata"])

            now = datetime.now()
            session = DefenseSession(academic_year="2025-2026", stage="FINAL", starts_at=now,
                                     ends_at=now + timedelta(hours=1), status="FINISHED", capacity=2)
            db.add(session)
            db.flush()
            seat = DefenseAssignment(session_id=session.id, cycle_id=self.cycle_id, seat_status="ATTENDED")
            db.add(seat)
            db.flush()
            db.add(DefenseResult(assignment_id=seat.id, cycle_id=self.cycle_id, stage="FINAL", status="WITHDRAWN"))
            db.commit()
            with self.assertRaises(ConflictException):
                svc.preflight(scene="excellence_reason", user=self.t1, payload={"cycle_id": self.cycle_id})
            with self.assertRaises(ConflictException):
                svc.preflight(**digest)

    def test_proposal_audit_uses_owned_proposal_and_stops_after_withdrawal(self):
        from app.shared import state_machine as sm

        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get", return_value=MockLLM()):
            proposal = GraduationTopic(teacher_id=self.t1.profile_id, title="自拟毕设课题的真实题名", status="PROPOSED",
                                       origin="STUDENT", proposer_student_id=self.s1.profile_id)
            db.add(proposal)
            db.commit()
            svc = WorkflowAssistService(db)
            args = dict(scene="topic_audit", payload={"proposal_id": proposal.id, "title": "来自旧窗口的伪造题名"})
            with self.assertRaises(ConflictException):
                svc.preflight(**args, user=self.t2)
            prepared = svc.preflight(**args, user=self.t1)
            self.assertIn(proposal.title, prepared[1])
            self.assertNotIn("伪造", prepared[1])
            sm.transition(db, sm.TOPIC, proposal, "withdraw_proposal", self.s1)
            db.commit()
            events = {e["event"]: e["data"] for e in svc.stream(**args, user=self.t1, prepared=prepared)}
            self.assertEqual(events["error"]["code"], "STALE_CONTEXT")
            self.assertNotIn("result", events)
            self.assertNotIn("meta", events)

    def test_nomination_suggestion_uses_returned_comment_and_expires_when_resubmitted(self):
        from app.modules.excellence.review import record_for, thresholds, version
        from app.shared import state_machine as sm

        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get") as factory:
            svc = WorkflowAssistService(db)
            payload = {"cycle_id": self.cycle_id}
            args = dict(scene="excellence_reason", user=self.t1, payload=payload)
            with self.assertRaises(ConflictException):
                svc.preflight(**args)
            nom = db.get(ExcellenceNomination, self.nom_id)
            sm.transition(db, sm.EXCELLENCE, nom, "revoke", self.admin, comment="补实测依据")
            nom.review_comment = "补实测依据"
            db.commit()
            payload["expected_version"] = version(record_for(db, self.cycle_id), thresholds(db))
            prepared = svc.preflight(**args)
            prompt = json.loads(prepared[1])
            self.assertEqual(prompt["review_comment"], "补实测依据")
            self.assertEqual(prompt["previous_reason"], nom.nomination_reason)
            llm = factory.return_value
            llm.name = "test-structured"
            llm.stream.return_value = ["{}"]
            broken = {e["event"] for e in svc.stream(**args)}
            self.assertIn("error", broken)
            self.assertNotIn("result", broken)
            sm.transition(db, sm.EXCELLENCE, nom, "resubmit", self.t1)
            db.commit()
            factory.return_value = MockLLM()
            events = {e["event"]: e["data"] for e in svc.stream(**args, prepared=prepared)}
            self.assertEqual(events["error"]["code"], "STALE_CONTEXT")
            self.assertNotIn("result", events)

    def test_broken_model_output_does_not_supply_demo_feedback_and_stream_can_close(self):
        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get") as factory:
            llm = factory.return_value
            llm.name = "test-structured"
            llm.stream.return_value = ["{}"]
            service = WorkflowAssistService(db)
            for scene, payload, user in [
                ("guidance_feedback", {"record_id": self.gr_id}, self.t1),
                ("guidance_polish", {"student_summary": "本周设计数据表"}, self.s1),
                ("opening_assist", {"title": "毕业设计选题"}, self.s1),
                ("showcase_digest", {"nomination_id": self.nom_id}, self.s1),
                ("stage_review_assist", {"stage": "opening", "report_id": self.op_id}, self.t1),
                ("task_book_draft", {"cycle_id": self.cycle_id}, self.t1),
                ("defense_questions", {"assignment_id": self.asgn_id}, self.t2),
                ("defense_minutes_polish", {"assignment_id": self.asgn_id, "qa_minutes": "简述关键技术"}, self.t2),
            ]:
                events = {e["event"]: e["data"] for e in service.stream(scene=scene, payload=payload, user=user)}
                self.assertIn("error", events)
                self.assertNotIn("result", events)
            stream = service.stream(scene="guidance_feedback", payload={"record_id": self.gr_id}, user=self.t1)
            self.assertEqual(next(stream)["event"], "stage")
            self.assertEqual(next(stream)["event"], "stage")
            stream.close()
            self.assertIsNone(db.get(GuidanceRecord, self.gr_id).teacher_feedback)

    def test_never_streams_draft_or_lets_provider_invent_a_score_rule_or_bibliography(self):
        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get") as factory:
            service = WorkflowAssistService(db)
            factory.return_value.name = "structured"
            injected = "学校规定95.6%合格，来源 https://outside.example/a"
            raw = "本周尚未完成测试。计划抽取32份样本。"
            for scene, user, payload, fields in (
                ("topic_audit", self.s1, {"title": "推荐系统设计"}, {"score": 99, "verdict": injected}),
                ("opening_assist", self.s1, {"current_text": raw}, {"draft": injected}),
                ("guidance_polish", self.s1, {"student_summary": raw}, {"polished_summary": injected}),
                ("guidance_feedback", self.t1, {"record_id": self.gr_id}, {"feedback": injected}),
                ("stage_review_assist", self.t1, {"stage": "opening", "report_id": self.op_id},
                 {"summary": injected, "suggested_comment": injected}),
                ("defense_questions", self.t2, {"assignment_id": self.asgn_id},
                 {"questions": [{"question": injected, "focus": "机密姓名学生", "expected_points": injected}]}),
                ("defense_minutes_polish", self.t2, {"assignment_id": self.asgn_id, "qa_minutes": raw},
                 {"polished_minutes": injected}),
                ("showcase_digest", self.s1, {"nomination_id": self.nom_id}, {"quotes": [injected]}),
                ("task_book_draft", self.t1, {"cycle_id": self.cycle_id},
                 {"main_tasks": injected, "basic_requirements": injected, "schedule_items": [injected] * 9,
                  "reference_materials": "模型杜撰的参考书目"}),
            ):
                with self.subTest(scene):
                    wire = json.dumps({"reviews": [], **fields}, ensure_ascii=False)
                    factory.return_value.stream.return_value = [wire[:12], wire[12:]]
                    events = list(service.stream(scene=scene, payload=payload, user=user))
                    self.assertNotIn("delta", [e["event"] for e in events])
                    for token in ("95.6", "outside.example", "机密姓名学生", "模型杜撰", "成绩优异"):
                        self.assertNotIn(token, str(events))
                    data = next(e["data"] for e in events if e["event"] == "result")
                    self.assertTrue(all(x["source"] and x["label"] for x in data["source_notes"]))
                    self.assertTrue(data["source_notes"])
                    self.assertNotIn("score", data)
                    if scene == "task_book_draft":
                        self.assertEqual(data["reference_materials"], "")
                        self.assertEqual(data["schedule_items"], DEFAULT_TASK_BOOK_SCHEDULE_ITEMS)
                    if scene in ("guidance_polish", "defense_minutes_polish"):
                        text = data.get("polished_summary") or data.get("polished_minutes")
                        self.assertEqual(text.replace("\n", ""), raw)

    def test_late_failure_and_changed_input_cannot_release_a_single_draft_fragment(self):
        def broken(*args, **kwargs):
            yield "未经复核的进展和引用"
            raise ValueError("模型尾部返回检索注解")

        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get") as factory:
            service = WorkflowAssistService(db)
            args = dict(scene="guidance_polish", payload={"student_summary": "未通过单元测试"}, user=self.s1)
            factory.return_value.name = "structured"
            factory.return_value.stream.side_effect = broken
            events = list(service.stream(**args))
            self.assertEqual({e["event"] for e in events}, {"stage", "error", "done"})
            self.assertNotIn("未经复核", str(events))
            prepared = service.preflight(**args)
            args["payload"]["student_summary"] = "还未提交测试报告"
            factory.return_value = MockLLM()
            events = {e["event"]: e["data"] for e in service.stream(prepared=prepared, **args)}
            self.assertEqual(events["error"]["code"], "STALE_CONTEXT")
            self.assertNotIn("result", events)

    def test_excerpt_keeps_negation_and_cannot_cross_fields_or_claim_invented_results(self):
        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get") as factory:
            record = db.get(GuidanceRecord, self.gr_id)
            record.student_summary = "修改了计划。尚未完成模型测试与对照实验。"
            db.commit()
            factory.return_value.name = "structured"
            factory.return_value.stream.return_value = [json.dumps({"reviews": [
                {"field": "current_summary", "quote": "完成模型测试与对照实验", "focus": "test"},
                {"field": "current_summary", "quote": "对照实验成功率为90%", "focus": "test"},
                {"field": "recent_history", "quote": "修改了计划。", "focus": "plan"},
            ]}, ensure_ascii=False)]
            events = {e["event"]: e["data"] for e in WorkflowAssistService(db).stream(
                scene="guidance_feedback", payload={"record_id": self.gr_id}, user=self.t1,
            )}
            result = events["result"]
            self.assertIn("尚未完成模型测试与对照实验。", result["feedback"])
            self.assertNotIn("90%", str(result))
            self.assertEqual(len(result["source_notes"]), 1)
            self.assertIn("第 3 周", result["source_notes"][0]["source"])

    def test_nomination_only_cites_published_score_and_approved_material(self):
        from app.modules.excellence.review import record_for, thresholds, version
        from app.shared import state_machine as sm

        with self.SessionLocal() as db, patch("app.ai.workflow_assist.LLMFactory.get") as factory:
            nom = db.get(ExcellenceNomination, self.nom_id)
            sm.transition(db, sm.EXCELLENCE, nom, "revoke", self.admin, comment="补实测依据")
            db.commit()
            factory.return_value.name = "structured"
            factory.return_value.stream.return_value = [json.dumps({
                "quotes": ["已完成原型", "获得国际大奖"], "nomination_reason": "98分，获得国际大奖",
            }, ensure_ascii=False)]
            payload = {"cycle_id": self.cycle_id,
                       "expected_version": version(record_for(db, self.cycle_id), thresholds(db))}
            events = {e["event"]: e["data"] for e in WorkflowAssistService(db).stream(
                scene="excellence_reason", payload=payload, user=self.t1,
            )}
            result = events["result"]
            self.assertIn("已完成原型", result["nomination_reason"])
            self.assertIn("95", result["nomination_reason"])
            self.assertIn("已发布", result["source_notes"][0]["source"])
            self.assertNotIn("国际大奖", str(result))

    def test_workflow_assist_all_core_scenes_and_guards(self) -> None:
        with patch("app.ai.workflow_assist.LLMFactory.get", return_value=MockLLM()), \
             patch("app.db.session.SessionLocal", self.SessionLocal):
            # 1. topic_audit 检出相似题目
            self.current_user = self.t1
            r = self.client.post("/api/v1/ai/workflow-assist/stream", json={
                "scene": "topic_audit",
                "payload": {"title": "基于 Spark 和微信小程序的餐厅推荐系统", "description": "使用 mysql"},
            })
            self.assertEqual(r.status_code, 200)
            evs = dict(_parse_sse(r.text))
            self.assertIn("result", evs)
            self.assertGreaterEqual(len(evs["result"]["similar_topics"]), 1)

            # 2. task_book_draft 学生越权 -> 403, 导师通过并返回9阶段
            self.current_user = self.s1
            r_deny = self.client.post("/api/v1/ai/workflow-assist/stream", json={
                "scene": "task_book_draft", "payload": {"cycle_id": self.cycle_id},
            })
            self.assertEqual(r_deny.status_code, 403)

            self.current_user = self.t1
            r_tb = self.client.post("/api/v1/ai/workflow-assist/stream", json={
                "scene": "task_book_draft", "payload": {"cycle_id": self.cycle_id},
            })
            self.assertEqual(r_tb.status_code, 200)
            tb_res = dict(_parse_sse(r_tb.text))["result"]
            self.assertEqual(len(tb_res["schedule_items"]), 9)

            # 3. stage_review_assist
            r_sr = self.client.post("/api/v1/ai/workflow-assist/stream", json={
                "scene": "stage_review_assist", "payload": {"stage": "opening", "report_id": self.op_id},
            })
            self.assertEqual(r_sr.status_code, 200)
            sr_res = dict(_parse_sse(r_sr.text))["result"]
            self.assertGreaterEqual(sr_res["terminology"]["issue_count"], 2)

            # 4. defense_questions 盲审隔离 + 非评委 t1 拒绝(403)
            r_dq_deny = self.client.post("/api/v1/ai/workflow-assist/stream", json={
                "scene": "defense_questions", "payload": {"assignment_id": self.asgn_id},
            })
            self.assertEqual(r_dq_deny.status_code, 403)

            self.current_user = self.t2
            r_dq = self.client.post("/api/v1/ai/workflow-assist/stream", json={
                "scene": "defense_questions", "payload": {"assignment_id": self.asgn_id},
            })
            self.assertEqual(r_dq.status_code, 200)
            self.assertNotIn("机密姓名学生", r_dq.text)
            self.assertNotIn("SECRET-2025001", r_dq.text)
            dq_res = dict(_parse_sse(r_dq.text))["result"]
            self.assertTrue(dq_res["is_blind"])
            self.assertGreaterEqual(len(dq_res["questions"]), 4)

            # 5. showcase_digest 严格遵守 ArchiveConsent (未授权不传摘要)
            self.current_user = self.s1
            r_sc = self.client.post("/api/v1/ai/workflow-assist/stream", json={
                "scene": "showcase_digest", "payload": {"nomination_id": self.nom_id},
            })
            self.assertEqual(r_sc.status_code, 200)
            sc_evs = dict(_parse_sse(r_sc.text))
            self.assertFalse(sc_evs["meta"]["consent_metadata"])

            # 6. dashboard-brief 三角色均成功
            for u in (self.s1, self.t1, self.admin):
                self.current_user = u
                r_b = self.client.post("/api/v1/ai/dashboard-brief/stream", json={"force": True})
                self.assertEqual(r_b.status_code, 200)
                b_res = dict(_parse_sse(r_b.text))["result"]
                self.assertEqual(b_res["role"], u.role)
                self.assertTrue(len(b_res["actions"]) >= 1)


if __name__ == "__main__":
    unittest.main()
