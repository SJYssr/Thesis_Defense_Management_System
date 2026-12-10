"""P1.3 测试: 毕业材料查重率登记与硬门槛校验 + 提交前 AI 规范预审与降级."""
import json
import unittest
from unittest import mock

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.ai.llm.factory import AIServiceUnavailable
from app.core.exceptions import BusinessException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIUsageLog
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationMaterialFile,
    GraduationTopic,
    TopicSelection,
)
from app.models.system import Notification, ReviewRecord, SysFile, SystemConfig
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.ai.router import StagePrecheckRequest, precheck_stage_report
from app.modules.material.router import (
    PlagiarismUpdateRequest,
    submit_material,
    update_plagiarism,
)
from app.shared import sysconfig


def _body(resp) -> dict:
    return json.loads(resp.body)


class PlagiarismAndPrecheckTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [6000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (GraduationMaterial, Notification, ReviewRecord, AIUsageLog)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add_all([
            SysUser(id=1, username="t1", real_name="张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=2, username="s1", real_name="陈同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add(TeacherProfile(id=10, user_id=1, teacher_no="T01"))
        self.db.add(StudentProfile(id=20, user_id=2, student_no="2026401"))
        self.db.add(GraduationTopic(id=30, teacher_id=10, title="智能论文查重与规范检查", max_students=1, status="CLOSED"))
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1))
        self.db.add(FinalDefense(id=60, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED"))
        self.db.add(GraduationMaterial(id=70, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="DRAFT"))
        self.db.add(SysFile(id=80, original_name="thesis.pdf", stored_name="t.pdf", extension="pdf",
                            size=1024, storage_path="t.pdf", uploader_id=2))
        self.db.add(GraduationMaterialFile(id=90, material_id=70, file_id=80, material_type="THESIS"))
        self.db.commit()

        self.student = CurrentUser(id=2, username="s1", real_name="陈同学", role="STUDENT", profile_id=20)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_plagiarism_registration_and_optional_hard_gate(self):
        # 登记超标查重率 38.5%
        res = _body(update_plagiarism(
            PlagiarismUpdateRequest(plagiarism_rate=38.5, plagiarism_source="中国知网"),
            user=self.student, db=self.db,
        ))
        self.assertEqual(res["data"]["plagiarism_rate"], 38.5)
        self.assertFalse(res["data"]["plagiarism_passed"])

        # 开启强制查重门槛(上限 20%) -> 提交被拒
        self.db.add_all([
            SystemConfig(key="enforce_plagiarism_gate", value="true"),
            SystemConfig(key="max_plagiarism_rate", value="20"),
        ])
        self.db.commit()
        try:
            from app.db.redis import redis_client
            redis_client.delete(sysconfig.CACHE_KEY)
        except Exception:
            pass
        with self.assertRaisesRegex(BusinessException, "超过学校允许上限 20%"):
            submit_material(user=self.student, db=self.db)

        # 降重至 14.2% -> 提交成功
        update_plagiarism(
            PlagiarismUpdateRequest(plagiarism_rate=14.2, plagiarism_source="中国知网"),
            user=self.student, db=self.db,
        )
        ok = _body(submit_material(user=self.student, db=self.db))
        self.assertEqual(ok["data"]["status"], "SUBMITTED")
        self.assertTrue(ok["data"]["plagiarism_passed"])

    def test_ai_precheck_success_and_graceful_degradation(self):
        sample = {
            "title": "基于检索增强生成的毕业设计管理系统",
            "research_background": "随着高校毕业设计管理数字化转型推进，传统人工审核存在效率瓶颈与反馈滞后问题。",
            "research_content": "系统设计并实现全流程状态机、混合检索与过程指导记录。",
            "research_method": "采用文献调研法、软件工程迭代法与对照实验法。",
            "schedule_plan": "",  # 故意漏填一项必填项
        }

        class _FakeLLM:
            model = "fake-chat"

            def complete(self, system, user, temperature=0.3):
                return json.dumps({
                    "score": 84,
                    "level": "良好",
                    "summary": "选题背景明确，但进度安排尚缺，建议补充具体周次节点。",
                    "missing_sections": ["缺少各阶段量化里程碑"],
                    "format_issues": ["建议补充参考文献数量与近三年核心文献比例"],
                    "actionable_tips": ["补全进度安排", "量化系统性能指标"],
                }, ensure_ascii=False)

        with mock.patch("app.ai.llm.factory.LLMFactory.get", return_value=_FakeLLM()):
            res = _body(precheck_stage_report(
                StagePrecheckRequest(stage="opening", content=sample),
                user=self.student, db=self.db,
            ))
            self.assertEqual(res["code"], 0)
            self.assertFalse(res["data"]["degraded"])
            self.assertEqual(res["data"]["score"], 84)
            self.assertTrue(any("进度安排" in x for x in res["data"]["missing_sections"]))

        # AI 未配置时优雅降级为本地预检，绝不抛错
        with mock.patch("app.ai.llm.factory.LLMFactory.get", side_effect=AIServiceUnavailable("未配置会话模型")):
            deg = _body(precheck_stage_report(
                StagePrecheckRequest(stage="opening", content=sample),
                user=self.student, db=self.db,
            ))
            self.assertEqual(deg["code"], 0)
            self.assertTrue(deg["data"]["degraded"])
            self.assertIn("未配置会话模型", deg["data"]["note"])
            self.assertTrue(any("进度安排" in x for x in deg["data"]["missing_sections"]))


if __name__ == "__main__":
    unittest.main()
