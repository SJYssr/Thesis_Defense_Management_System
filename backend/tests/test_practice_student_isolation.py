"""同课题、同文件名、同函数名下，题目、追问与评分依据仍属于各自的学生。"""
import json
import unittest
from unittest.mock import patch

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.ai.defense.rubric import mark_snapshot
from app.ai.defense.service import DefenseService
from app.ai.embedding.factory import LocalHashEmbedding
from app.ai.llm.factory import MockLLM
from app.core.exceptions import BusinessException
from app.models.ai import AIDefenseQuestion, AIDefenseSession, AIDefenseTurn, AIDocument, AIDocumentChunk
from app.models.business import GraduationCycle, TopicSelection
from app.models.system import SysFile
from app.models.user import StudentProfile, SysUser
from app.modules.ai import practice_material
from tests.test_material_version import STUDENT, new_engine, seed


class SameTopicPracticeTest(unittest.TestCase):
    def setUp(self):
        engine = new_engine()
        self.addCleanup(engine.dispose)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        seed(self.db)
        self.db.add(SysUser(id=3, username="s002", real_name="学生乙", password_hash="x", role="STUDENT"))
        self.db.add(StudentProfile(id=2, user_id=3, student_no="s002"))
        self.db.add(GraduationCycle(id=2, academic_year="2026-2027", student_id=2, topic_id=1, status="ACTIVE"))
        self.db.add(TopicSelection(id=2, student_id=2, cycle_id=2, topic_id=1, teacher_id=1,
                                   status="APPROVED", active_flag=1))
        self.rules = {1: ("先到先处理", "popleft()"), 2: ("后到先处理", "pop()")}
        self.docs = {}
        for student, (order, operation) in self.rules.items():
            self.docs[student] = set()
            for name, kind, passage in (("设计报告.md", "PRACTICE_REPORT", "预约队列按" + order + "办理。"),
                                        ("预约源码.zip", "SOURCE_CODE", "def notify_next(q): return q." + operation)):
                file = SysFile(original_name=name, stored_name=str(student) + name, storage_path=str(student) + name,
                               uploader_id=student + 1, business_type="AI_PRACTICE", business_id=student)
                self.db.add(file)
                self.db.flush()
                doc = AIDocument(student_id=student, cycle_id=student, topic_id=1, document_type=kind,
                                 document_name=name, file_id=file.id, index_status="SUCCESS", chunk_count=1)
                self.db.add(doc)
                self.db.flush()
                self.docs[student].add(doc.id)
                self.db.add(AIDocumentChunk(document_id=doc.id, student_id=student, topic_id=1, document_type=kind,
                                            scope="STUDENT", chunk_index=0, section_title=name, content=passage))
        self.db.commit()
        self.service = DefenseService(self.db)

    def test_inconsistent_historical_selection_cannot_supply_another_students_topic(self):
        selection = self.db.get(TopicSelection, 1)
        selection.student_id = 2
        self.db.commit()
        with self.assertRaises(BusinessException):
            self.service._get_topic(1)
        self.assertEqual(self.service.rag.practice_documents(1), [])
        with patch.object(practice_material, "read_upload") as read:
            with self.assertRaises(BusinessException):
                practice_material.upload_practice_material(None, BackgroundTasks(), "REPORT", STUDENT, self.db)
            read.assert_not_called()
        selection.student_id = 1
        selection.topic_id = 99
        self.db.commit()
        with self.assertRaises(BusinessException):
            self.service._get_topic(1)

    def test_same_document_after_reindex_cannot_supply_a_stale_bank_or_live_turn(self):
        doc_id = min(self.docs[1])
        chunk = self.db.query(AIDocumentChunk).filter_by(document_id=doc_id).one()
        src = {"document_id": doc_id, "chunk_id": chunk.id, "excerpt": chunk.content}
        point = {"id": 1, "expectation": chunk.content, "source_ids": [chunk.id]}
        saved = mark_snapshot([src], [point])
        question = AIDefenseQuestion(student_id=1, question="这一方案怎样执行？", question_type="DESIGN",
                                     difficulty="MEDIUM", reference_chunks=saved)
        self.db.add(question)
        session = AIDefenseSession(student_id=1, topic_id=1, status="RUNNING", live_request_id="saved-session",
                                   live_document_ids=json.dumps([doc_id]))
        self.db.add(session)
        self.db.flush()
        self.db.add(AIDefenseTurn(session_id=session.id, turn_no=1, question=question.question,
                                  reference_chunks=saved))
        self.db.delete(chunk)
        self.db.flush()
        self.db.add(AIDocumentChunk(id=900, document_id=doc_id, student_id=1, topic_id=1, document_type="PRACTICE_REPORT",
                                    scope="STUDENT", chunk_index=0, content="更新后的材料。"))
        self.db.commit()
        with self.assertRaises(BusinessException):
            self.service.create_session(1, 1, [question.id])
        with self.assertRaises(BusinessException):
            self.service.start_live(1, session.live_request_id, 1)

    def test_report_citations_recheck_the_owner_while_retaining_earlier_cycles(self):
        session = AIDefenseSession(student_id=1, topic_id=1, status="FINISHED", summary="{}", overall_score=80)
        self.db.add(session)
        self.db.flush()
        for student in (1, 2):
            chunk = self.db.query(AIDocumentChunk).filter_by(document_id=min(self.docs[student])).one()
            source = {"document_id": chunk.document_id, "chunk_id": chunk.id, "excerpt": chunk.content}
            self.db.add(AIDefenseTurn(session_id=session.id, turn_no=student, question="如何排序？",
                                      student_answer="按队列规则处理。", total_score=80,
                                      reference_chunks=mark_snapshot([source], [])))
        self.db.get(GraduationCycle, 1).status = "COMPLETED"
        self.db.commit()
        items = self.service.get_report(1, session.id)["turns"]
        self.assertEqual({s["document_id"] for s in items[0]["sources"]}, {min(self.docs[1])})
        self.assertEqual(items[1]["sources"], [])
        self.assertEqual(items[1]["total_score"], 80)

    def test_three_question_bank_covers_report_and_code_with_many_passages(self):
        for doc_id in self.docs[1]:
            doc = self.db.get(AIDocument, doc_id)
            for index in range(1, 7):
                self.db.add(AIDocumentChunk(document_id=doc.id, student_id=1, topic_id=1, document_type=doc.document_type,
                                            scope="STUDENT", chunk_index=index, content=f"本项目通过步骤{index}核对数据权限。"))
        self.db.commit()
        chunks = list(self.db.query(AIDocumentChunk).order_by(AIDocumentChunk.id))
        with patch("app.ai.defense.service.LLMFactory.get", return_value=MockLLM()), \
                patch("app.ai.rag.retriever.EmbeddingFactory.get", return_value=LocalHashEmbedding(16)), \
                patch("app.ai.rag.retriever.vector_store.search", return_value=[(c.id, 1) for c in chunks]), \
                patch("app.ai.rag.retriever.HybridRetriever._apply_rerank", return_value=None):
            bank = self.service.generate_questions(1, 2, list(self.docs[1]), 3)
        self.assertEqual(len(bank), 3)
        self.assertEqual({source["document_id"] for row in bank for source in row["sources"]}, self.docs[1])
        self.assertEqual({row["sources"][0]["document_type"] for row in bank[:2]}, {"PRACTICE_REPORT", "SOURCE_CODE"})

    def test_supplement_uses_only_missing_material_kind_and_validates_new_citations(self):
        report = {"chunk_id": 11, "document_id": 1, "document_type": "PRACTICE_REPORT", "excerpt": "按队列顺序取件"}
        code = {"chunk_id": 12, "document_id": 2, "document_type": "SOURCE_CODE", "excerpt": "return queue.popleft()"}
        def item(text, source):
            cid = source["chunk_id"]
            return {"question": text, "source_ids": [cid],
                    "rubric": [{"expectation": source["excerpt"], "source_ids": [cid]}]}
        first = [item(q, report) for q in ("怎样确定取件顺序？", "怎样处理同时到达的预约？", "如何验证取件记录？")]
        second = [item("怎样确认预约已经登记？", report), item("为什么在处理后移除队首？", code)]
        model = MockLLM()
        with patch("app.ai.defense.service.LLMFactory.get", return_value=model), \
                patch.object(model, "complete", side_effect=[json.dumps({"questions": r}) for r in (first, second)]) as ask:
            rows = self.service._draft_questions(1, 2, "项目", [report, code], 3)
        retry = json.loads(ask.call_args.args[1])
        self.assertEqual(retry["chunks"], [code])
        self.assertEqual(retry["required_materials"], ["项目实现"])
        self.assertEqual(len(rows), 3)
        self.assertIn(second[1]["question"], [r.question for r in rows])
        self.assertNotIn(second[0]["question"], [r.question for r in rows])

    def test_questions_followups_and_marks_are_private_even_for_identical_project_names(self):
        model = MockLLM()
        with patch("app.ai.defense.service.LLMFactory.get", return_value=model), \
                patch("app.ai.rag.retriever.EmbeddingFactory.get", return_value=LocalHashEmbedding(16)), \
                patch("app.ai.rag.retriever.vector_store.search", return_value=[(i, 1) for i in range(1, 5)]), \
                patch("app.ai.rag.retriever.HybridRetriever._apply_rerank", return_value=None), \
                patch.object(model, "complete", wraps=model.complete) as completions:
            banks = {}
            for student in self.rules:
                with self.assertRaises(BusinessException):
                    self.service.generate_questions(student, student + 1, list(self.docs[3 - student]), 3)
                banks[student] = self.service.generate_questions(student, student + 1, list(self.docs[student]), 3)
                sources = [s for q in banks[student] for s in q["sources"]]
                self.assertEqual({s["document_id"] for s in sources}, self.docs[student])
                self.assert_private(student, completions.call_args.args[1])

            for student in self.rules:
                other = 3 - student
                with self.assertRaises(BusinessException):
                    self.service.create_session(student, 3, [q["id"] for q in banks[other]])
                sid = self.service.create_session(student, 3, [q["id"] for q in banks[student]])["session_id"]
                turn = self.service.start_session(student, sid)
                with self.assertRaises(BusinessException):
                    self.service.evaluate_answer(other, sid, turn["question"], "请说明队列的行为", other + 1)
                for expected_followup in (False, True):
                    self.assertEqual(turn["is_follow_up"], expected_followup)
                    grade = self.service.evaluate_answer(student, sid, turn["question"],
                                                         "我按照本项目的预约顺序通知读者。", student + 1)
                    self.assertTrue(grade["assessment"])
                    self.assertTrue({s["document_id"] for s in grade["sources"]} <= self.docs[student])
                    self.assert_private(student, completions.call_args.args[1])
                    self.assert_private(student, json.dumps(grade["assessment"], ensure_ascii=False))
                    turn = self.service.next_question(student, sid)
                self.service.finish_session(student, sid)
                report = self.service.get_report(student, sid)
                self.assert_private(student, json.dumps(report["turns"], ensure_ascii=False))
                with self.assertRaises(BusinessException):
                    self.service.get_report(other, sid)

    def test_live_opening_and_frozen_rubric_stay_private_on_provider_timeout(self):
        from sqlalchemy import select

        from app.ai.defense.rubric import snapshot
        from app.models.ai import AIDefenseTurn

        with patch("app.ai.defense.dialogue.LLMFactory.get", side_effect=BusinessException("慢", 50303)):
            for student in self.rules:
                first = self.service.start_live(student, "identical-retry-id", 3)
                self.assertIn(self.rules[student][0], first["question"])
                self.assertNotIn(self.rules[3 - student][0], first["question"])
                self.assertEqual(first, self.service.start_live(student, "identical-retry-id", 3))
                with self.assertRaises(BusinessException):
                    self.service.advance_live(3 - student, first["session_id"], 1, "我按预约顺序处理")
                turn = self.db.scalar(select(AIDefenseTurn).where(AIDefenseTurn.session_id == first["session_id"]))
                data = snapshot(turn.reference_chunks)
                self.assertIn(self.rules[student][0], data["rubric"][0]["expectation"])
                self.assertTrue({s["document_id"] for s in data["sources"]} <= self.docs[student])

    def assert_private(self, student, text):
        self.assertTrue(any(rule in text for rule in self.rules[student]), text)
        for foreign_rule in self.rules[3 - student]:
            self.assertNotIn(foreign_rule, text)
