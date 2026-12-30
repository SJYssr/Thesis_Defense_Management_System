"""教师进度分析必须只读、只用当前材料，并对两种返回方式施加相同约束。"""
import json
import unittest
from datetime import date
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.llm.factory import AIServiceUnavailable, LLMFactory
from app.ai.progress.service import ProgressAnalysisService
from app.core.exceptions import PermissionDeniedException
from app.core.permissions import PermissionService
from app.models.ai import AIUsageLog
from app.models.business import FinalDefense, GraduationCycle, GraduationProcess, GuidanceRecord
from app.models.system import Reminder, ReviewRecord
from app.modules.opening.router import OPENING_CONFIG
from app.modules.stages.engine import StageEngine
from tests.test_material_version import STUDENT, TEACHER, new_engine, seed
from tests.test_stage_revision import INITIAL

QUOTE = "本周完成流程计时和统计验证"
SOURCE = "近期指导1（第3周）学生周报"


class Model:
    name = "test-progress"

    def __init__(self, raw=None, callback=None):
        self.raw = raw or json.dumps({
            "risk_level": "HIGH", "summary": "建议核对统计样本的来源。",
            "problems": ["采样范围尚需核对", "采样范围尚需核对", None, {}],
            "suggestions": ["请检查统计方法", "请尽快提交材料", "https://invalid.example/"],
            "recommended_reminder": "请核对样本覆盖范围。", "teacher_action": {"route": "https://wrong.example/"},
            "evidence": [{"source": SOURCE, "quote": QUOTE}, {"source": SOURCE, "quote": "伪造周报内容不会展示"},
                         {"source": "不存在的报告", "quote": QUOTE}, None],
        }, ensure_ascii=False)
        self.calls = []
        self.callback = callback

    def complete(self, system, user):
        self.calls.append(json.loads(user))
        if self.callback:
            self.callback()
        return self.raw

    def stream(self, system, user):
        yield self.complete(system, user)


class ProgressAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.engine = new_engine()
        self.db = Session(self.engine)
        seed(self.db)
        # 共用的材料上传夹具默认已通过终期，恢复到刚刚完成选题的场景。
        self.db.delete(self.db.get(FinalDefense, 1))
        self.process = GraduationProcess(id=1, student_id=1, cycle_id=1, topic_id=1, teacher_id=1,
                                        current_stage="MIDTERM", progress_percent=70, risk_level="HIGH")
        self.db.add_all([
            self.process,
            GraduationCycle(id=77, student_id=1, teacher_id=1, topic_id=1, academic_year="2021-2022", status="CLOSED"),
            GuidanceRecord(id=1, student_id=1, cycle_id=1, teacher_id=1, guidance_date=date.today(), week_no=3,
                           student_summary=QUOTE, teacher_feedback="建议补充样本选择理由", status="CONFIRMED"),
            GuidanceRecord(id=2, student_id=1, cycle_id=77, teacher_id=1, guidance_date=date.today(), week_no=9,
                           student_summary="旧学年的秘密周报", status="CONFIRMED"),
            Reminder(sender_id=TEACHER.id, receiver_id=STUDENT.id, student_id=1, title="注意事项", content="私信不发模型"),
        ])
        self.db.commit()
        self.service = ProgressAnalysisService(self.db, TEACHER)
        self.stage = StageEngine(OPENING_CONFIG)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def analyse(self, llm):
        with patch.object(LLMFactory, "get", return_value=llm):
            return self.service.analyse(1, TEACHER.id)

    def streamed(self, llm):
        with patch.object(LLMFactory, "get", return_value=llm):
            return {e["event"]: e["data"] for e in self.service.analyse_stream(1, TEACHER.id)}

    def test_only_usage_written_and_risk_comes_from_current_rules(self):
        initial = self.process.updated_at
        llm = Model()
        result = self.analyse(llm)
        self.assertFalse(result["degraded"])
        self.assertEqual(result["risk_level"], "NORMAL")
        self.assertEqual(result["rule_snapshot"]["current_stage"], "OPENING")
        self.assertEqual(result["rule_snapshot"]["progress_percent"], 10)
        self.assertEqual(result["recommended_reminder"], "请核对样本覆盖范围。")
        self.assertEqual(result["evidence"], [{"source": SOURCE, "quote": QUOTE}])
        self.assertIsNone(result["teacher_action"]["route"])
        self.assertEqual(result["problems"], ["采样范围尚需核对"])
        self.assertEqual(self.streamed(llm)["result"], result)
        self.assertEqual(len(llm.calls), 2)
        self.db.refresh(self.process)
        self.assertEqual((self.process.progress_percent, self.process.risk_level, self.process.updated_at),
                         (70, "HIGH", initial))
        self.assertEqual(len(self.db.scalars(select(AIUsageLog)).all()), 2)
        self.assertEqual(len(self.db.scalars(select(Reminder)).all()), 1)

    def test_unrelated_or_fabricated_evidence_cannot_support_conclusions(self):
        for summary, evidence in (("已确认统计命中率为95%", QUOTE), ("请核对统计样本", "伪造统计数据"),
                                  ("请检查参考文献的顺序", QUOTE), ("请在明天上交统计资料", QUOTE)):
            with self.subTest(summary=summary):
                raw = {"summary": summary, "suggestions": ["核对统计方法"], "evidence": [{"source": SOURCE, "quote": evidence}]}
                result = self.streamed(Model(json.dumps(raw, ensure_ascii=False)))
                self.assertTrue(result["result"]["degraded"])
                self.assertNotIn(summary, str(result))
                self.assertEqual(result["result"]["source_notes"][0]["label"], "阶段与进度")
                self.assertIn("10%", result["result"]["source_notes"][0]["detail"])

    def test_invalid_items_removed_individually_while_supported_actions_remain(self):
        data = json.loads(Model().raw)
        data["suggestions"] += ["核对样本，共有2000份", "学校要求字号为小四", "建议核对游戏官网 example.org"]
        data["problems"] += ["统计结果已确认", "请打开 example.cn"]
        result = self.analyse(Model(json.dumps(data, ensure_ascii=False)))
        self.assertFalse(result["degraded"])
        self.assertEqual(result["suggestions"], ["请检查统计方法"])
        self.assertEqual(result["problems"], ["采样范围尚需核对"])
        self.assertNotIn("example", str(result))

    def test_new_guidance_invalidates_reuse_without_stage_change(self):
        original = self.analyse(Model())
        self.db.add(GuidanceRecord(student_id=1, cycle_id=1, teacher_id=1, guidance_date=date.today(), week_no=4,
                                   student_summary="新增实验对比", status="PENDING_FEEDBACK"))
        self.db.commit()
        new = self.analyse(Model())
        self.assertEqual(original["rule_snapshot"]["current_stage"], new["rule_snapshot"]["current_stage"])
        self.assertNotEqual(original["teacher_action"]["context"], new["teacher_action"]["context"])

    def test_usage_does_not_commit_or_discard_callers_pending_changes(self):
        pending = Reminder(sender_id=TEACHER.id, receiver_id=STUDENT.id, student_id=1, title="草稿", content="未提交")
        self.db.add(pending)
        self.assertFalse(self.analyse(Model())["degraded"])
        self.assertIn(pending, self.db.new)
        with Session(self.engine) as other:
            self.assertEqual(len(other.scalars(select(AIUsageLog)).all()), 1)
            self.assertEqual(len(other.scalars(select(Reminder)).all()), 1)

    def test_excludes_private_drafts_unrelated_decisions_old_cycle_and_recipient(self):
        report = self.stage.student_save(self.db, 1, {**INITIAL, "research_method": "修改中的草稿不可见"})
        self.db.add_all([
            ReviewRecord(student_id=1, business_type=kind, business_id=identity, action="RETURN",
                         after_status="RESUBMIT_REQUIRED", comment=comment)
            for kind, identity, comment in [
                ("OPENING_REPORT", report["id"], "本轮开题需要补充方法"),
                ("OPENING_REPORT", 900, "旧学年同名报告"),
                ("TOPIC_SELECTION", report["id"], "同编号的其他业务"),
            ]
        ])
        self.db.commit()
        llm = Model()
        self.analyse(llm)
        prompt = json.dumps(llm.calls[0], ensure_ascii=False)
        self.assertIn(QUOTE, prompt)
        self.assertIn("本轮开题需要补充方法", prompt)
        for private in ("旧学年", "同编号的其他业务", "草稿不可见", "私信不发模型",
                        "student_id", "cycle_id", "user_id", "teacher/students", "user_name"):
            self.assertNotIn(private, prompt)

    def test_waiting_for_review_never_recommends_resubmission(self):
        report = self.stage.student_save(self.db, 1, INITIAL)
        self.stage.student_submit(self.db, 1, STUDENT.id)
        llm = Model()
        result = self.streamed(llm)["result"]
        self.assertIn(INITIAL["research_method"], json.dumps(llm.calls, ensure_ascii=False))
        self.assertEqual(result["teacher_action"]["route"], f'/teacher/opening?review={report["id"]}')
        self.assertFalse(result["rule_snapshot"]["can_remind"])
        self.assertEqual(result["recommended_reminder"], "")
        self.assertEqual(result["suggestions"], ["请检查统计方法"])

    def test_changed_during_generation_falls_back_to_fresh_record(self):
        self.stage.student_save(self.db, 1, INITIAL)
        llm = Model(callback=lambda: self.stage.student_submit(self.db, 1, STUDENT.id))
        result = self.streamed(llm)["result"]
        self.assertEqual(result["source"], "rules")
        self.assertEqual(result["fallback_reason"], "FLOW_CHANGED")
        self.assertIn("进度已变化", result["notice"])
        self.assertIn("待审核", result["summary"])
        self.assertEqual(result["recommended_reminder"], "")
        self.assertFalse(result["evidence"])

    def test_permission_checked_again_before_result(self):
        with patch.object(PermissionService, "ensure_teacher_can_access_student",
                          side_effect=[None, PermissionDeniedException()]):
            result = self.streamed(Model())
        self.assertEqual(result["done"]["status"], "FAILED")
        self.assertNotIn("result", result)
        self.assertGreater(result["delta"]["characters"], 0)
        self.assertNotIn(QUOTE, str(result))

    def test_degradation_identifies_unusable_fields_without_raw_model_content(self):
        for raw, reason in (
            ("未解析的私有错误", "INVALID_FORMAT"),
            (json.dumps({"summary": "审核通过", "suggestions": ["请检查取样方法"]}), "INVALID_SUMMARY"),
            (json.dumps({"summary": "请核对研究问题", "suggestions": ["https://invalid.example/"]}), "NO_SUGGESTION"),
        ):
            with self.subTest(reason=reason):
                result = self.streamed(Model(raw))["result"]
                self.assertTrue(result["degraded"])
                self.assertEqual(result["fallback_reason"], reason)
                self.assertEqual(result["summary"], result["teacher_action"]["title"])
                self.assertEqual(result["recommended_reminder"], "")
                self.assertNotIn("私有错误", str(result))
                self.assertNotIn("invalid.example", str(result))
        normal = self.analyse(Model())
        self.assertIsNone(normal["fallback_reason"])
        self.assertEqual(normal["notice"], "")

    def test_bad_output_or_model_outage_keeps_action_without_raw_error(self):
        for text in ("私有错误信息", "[]", '{"summary":112,"suggestions":{}}'):
            result = self.analyse(Model(text))
            self.assertTrue(result["degraded"])
            self.assertTrue(result["suggestions"])
            self.assertNotIn("私有错误信息", str(result))
        with patch.object(LLMFactory, "get", side_effect=AIServiceUnavailable("私有错误信息")):
            result = self.service.analyse(1, TEACHER.id)
        self.assertTrue(result["degraded"])
        self.assertEqual(result["fallback_reason"], "MODEL_UNAVAILABLE")
        self.assertNotIn("私有错误信息", str(result))
