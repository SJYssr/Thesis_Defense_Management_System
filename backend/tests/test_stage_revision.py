"""退回重交需核对当时被退回的版本，不能用 AI 代替原文或用旧弹窗批准新稿。"""
import json
import unittest
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.llm.factory import AIServiceUnavailable
from app.ai.workflow_assist import WorkflowAssistService
from app.core.exceptions import BusinessException, ConflictException
from app.models.business import OpeningReport, OpeningReportVersion
from app.models.system import ReviewRecord
from app.modules.ai.router import StagePrecheckRequest, precheck_stage_report
from app.modules.opening.router import OPENING_CONFIG
from app.modules.stages.engine import ReviewView, StageEngine
from app.modules.stages.revisions import revision_for
from tests.test_material_version import STUDENT, TEACHER, new_engine, seed

COMMENT = "研究方法请补充对照组设计。时间安排须注明验收周次。"
INITIAL = {
    "title": "毕业设计流程优化",
    "research_content": "测量学生从收到反馈到完成修改的耗时。",
    "research_background": "原有流程中学生容易错过阶段性反馈。",
    "research_method": "采用观察法，记录反馈处理耗时。",
    "schedule_plan": "按阶段完成系统设计和验证。",
    "references": "参考文献条目",
}
QUOTE = "比较两个班级的平均耗时"
REVISED = {**INITIAL, "research_method": INITIAL["research_method"] + "设置对照组，" + QUOTE + "。", "references": ""}
FOLLOWUPS = [
    {"field": "research_method", "request": "研究方法请补充对照组设计", "evidence": QUOTE, "tip": "核实分组条件"},
    {"field": "schedule_plan", "request": "时间安排须注明验收周次", "evidence": "虚构验收周次", "tip": "审核通过"},
    {"field": "research_method", "request": "补充对照组设计", "evidence": "采用观察法"},
    {"field": "review_comment", "request": "研究方法", "evidence": "无效字段"},
    {"field": "research_method", "request": "虚构的导师意见", "evidence": QUOTE},
    None,
]


class StageRevisionTest(unittest.TestCase):
    def setUp(self):
        self.engine = new_engine()
        self.db = Session(self.engine)
        seed(self.db)
        self.stage = StageEngine(OPENING_CONFIG)
        self.report_id = self.stage.student_save(self.db, 1, INITIAL)["id"]
        self.stage.student_submit(self.db, 1, STUDENT.id)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def review(self, decision="request_revision", version=1, comment=COMMENT):
        return self.stage.review(self.db, self.report_id, TEACHER.id, TEACHER.role, teacher_profile_id=1,
                                 decision=decision, comment=comment, expected_version=version)

    def submit(self, content):
        self.stage.student_save(self.db, 1, content)
        return self.stage.student_submit(self.db, 1, STUDENT.id)

    def test_draft_keys_guard_save_submit_and_withdraw(self):
        v1 = self.stage.student_view(self.db, 1)
        draft = self.stage.student_withdraw(self.db, 1, STUDENT.id, expected_draft=v1["draft_key"])
        changed = self.stage.student_save(self.db, 1, REVISED, expected_draft=draft["draft_key"])
        self.assertNotEqual(changed["draft_key"], draft["draft_key"])
        with self.assertRaises(ConflictException):
            self.stage.student_save(self.db, 1, INITIAL, expected_draft=draft["draft_key"])
        self.db.rollback()
        with self.assertRaises(ConflictException):
            self.stage.student_submit(self.db, 1, STUDENT.id, expected_draft=draft["draft_key"])
        self.db.rollback()
        v2 = self.stage.student_submit(self.db, 1, STUDENT.id, expected_draft=changed["draft_key"])
        self.assertEqual(v2["current_version"], 2)
        self.assertEqual(v2["content"]["research_method"], REVISED["research_method"])
        with self.assertRaises(ConflictException):
            self.stage.student_withdraw(self.db, 1, STUDENT.id, expected_draft=v1["draft_key"])
        self.db.rollback()
        self.assertEqual(self.stage.student_view(self.db, 1)["status"], "SUBMITTED")
        self.assertEqual(len(self.stage.student_versions(self.db, 1)), 2)

    def test_withdrawn_report_cannot_be_reviewed_even_if_version_is_unchanged(self):
        self.stage.student_withdraw(self.db, 1, STUDENT.id)
        with self.assertRaises(ConflictException):
            self.review("approve")
        self.db.rollback()
        self.assertEqual(self.stage.student_view(self.db, 1)["status"], "DRAFT")

    def test_draft_resubmit_withdraw_and_resubmit_use_original_rejected_version(self):
        before = self.stage.get_for_review(self.db, self.report_id, 1)
        self.assertIsNone(self.stage.review_detail(self.db, before)["revision"])
        self.review()
        returned = self.stage.student_view(self.db, 1)["revision"]
        self.assertEqual(returned["comment"], COMMENT)
        self.assertEqual(returned["version"], 1)
        self.assertTrue(all(f["state"] == "unchanged" for f in returned["fields"]))
        draft = self.stage.student_save(self.db, 1, REVISED)
        changes = {f["field"]: f["state"] for f in draft["revision"]["fields"]}
        self.assertEqual(changes["research_method"], "changed")
        self.assertEqual(changes["references"], "cleared")
        self.assertEqual(changes["schedule_plan"], "unchanged")
        self.stage.student_submit(self.db, 1, STUDENT.id)
        withdrawn = self.stage.student_withdraw(self.db, 1, STUDENT.id)
        self.assertEqual(withdrawn["revision"]["version"], 1)
        submitted = self.submit({**REVISED, "schedule_plan": "第十周开展验收。"})
        self.assertEqual(submitted["current_version"], 3)
        view = self.stage.get_for_review(self.db, self.report_id, 1)
        detail = self.stage.review_detail(self.db, view)
        self.assertIsNone(detail["review_comment"])
        self.assertEqual(detail["revision"]["version"], 1)
        self.assertEqual(detail["revision"]["comment"], COMMENT)
        self.assertEqual(sum(row["state"] == "changed" for row in detail["revision"]["fields"]), 2)
        readonly = ReviewView(view.report, can_edit=False, is_examiner=True)
        self.assertNotIn("revision", self.stage.review_detail(self.db, readonly))
        self.review(decision="reject", version=3, comment="请修订摘要")
        self.assertEqual(self.stage.student_view(self.db, 1)["revision"]["version"], 3)
        self.assertEqual(self.stage.student_view(self.db, 1)["revision"]["comment"], "请修订摘要")

    def test_old_review_cannot_approve_new_submission_or_write_history(self):
        self.review()
        self.submit(REVISED)
        total = self.db.scalar(select(func.count()).select_from(ReviewRecord))
        for decision in ("approve", "reject", "request_revision"):
            with self.assertRaises(ConflictException):
                self.review(decision=decision, version=1)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ReviewRecord)), total)
        self.assertEqual(self.db.get(OpeningReport, self.report_id).status, "SUBMITTED")
        self.review("approve", version=2, comment="同意")
        self.assertIsNone(self.stage.student_view(self.db, 1)["revision"])

    def test_wrong_student_and_other_business_never_supply_feedback_and_missing_snapshot_is_explicit(self):
        self.review()
        for student_id, business_type in [(999, "OPENING_REPORT"), (1, "MIDTERM_REPORT")]:
            self.db.add(ReviewRecord(student_id=student_id, business_type=business_type, business_id=self.report_id,
                                     action="RETURN", comment="其他学年或学生的意见", after_status="RESUBMIT_REQUIRED"))
        self.db.scalar(select(OpeningReportVersion)).content_json = "invalid"
        self.db.commit()
        context = revision_for(self.db, OPENING_CONFIG, self.stage.get_report(self.db, 1), content=REVISED)
        self.assertEqual(context.comment, COMMENT)
        self.assertFalse(context.public()["has_snapshot"])
        self.assertTrue(all(x["state"] == "unknown" and not x["evidence"] for x in context.followups(FOLLOWUPS)))

    def test_student_and_teacher_share_verified_quotes_and_draft_is_never_persisted(self):
        self.review()
        body = StagePrecheckRequest(stage="opening", report_id=self.report_id, version=1, content=REVISED)
        reply = {"summary": "核对分组方法", "score": 80, "level": "待检查", "followups": FOLLOWUPS}
        with patch("app.ai.llm.factory.LLMFactory.get") as factory:
            llm = factory.return_value
            llm.name = "test"
            llm.complete.return_value = json.dumps(reply, ensure_ascii=False)
            result = json.loads(precheck_stage_report(body, user=STUDENT, db=self.db).body)["data"]
            self.assertIn(COMMENT, llm.complete.call_args.kwargs["user"])
            self.assertIn("followups", llm.complete.call_args.kwargs["system"])
            checks = result["followups"]
            self.assertEqual(len(checks), 3)
            self.assertEqual(checks[0]["evidence"], QUOTE)
            self.assertEqual(checks[1]["state"], "unchanged")
            self.assertEqual(checks[1]["evidence"], "")
            self.assertEqual(checks[1]["tip"], "")
            self.assertEqual(checks[2]["evidence"], "")
            self.assertEqual(self.db.get(OpeningReport, self.report_id).research_method, INITIAL["research_method"])
            self.submit(REVISED)
            llm.stream.return_value = [json.dumps({**reply, "suggested_comment": "请核实分组条件。"}, ensure_ascii=False)]
            events = {event["event"]: event["data"] for event in WorkflowAssistService(self.db).stream(
                scene="stage_review_assist", payload={"stage": "opening", "report_id": self.report_id, "version": 2},
                user=TEACHER,
            )}
            self.assertEqual(events["meta"]["revision"]["version"], 1)
            self.assertEqual(events["result"]["followups"], checks)
            self.assertEqual(llm.complete.call_count, 1)
            self.assertEqual(llm.stream.call_count, 1)
            self.assertIn(COMMENT, llm.stream.call_args.args[1])
            self.assertNotIn("学生甲", llm.stream.call_args.args[1])

    def test_precheck_rejects_stale_identity_and_degrades_to_evidence_without_provider(self):
        self.review()
        with patch("app.ai.llm.factory.LLMFactory.get", side_effect=AIServiceUnavailable()) as factory:
            for report_id, version in [(self.report_id, 2), (self.report_id + 1, 1)]:
                with self.assertRaises(BusinessException) as ctx:
                    precheck_stage_report(StagePrecheckRequest(stage="opening", report_id=report_id, version=version,
                                                                content=REVISED), user=STUDENT, db=self.db)
                self.assertEqual(ctx.exception.code, 40900)
            factory.assert_not_called()
            result = json.loads(precheck_stage_report(StagePrecheckRequest(stage="opening", content=REVISED),
                                                       user=STUDENT, db=self.db).body)["data"]
            self.assertTrue(result["degraded"])
            self.assertEqual(result["revision"]["comment"], COMMENT)
            self.assertEqual(result["followups"], [])
