"""P0.3 测试: 过程指导记录/周报打卡、终期最低次数软门槛及 Super-Agent 工具纯中文输出."""
import io
import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import UploadFile
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.ai.agent.localization import render_observation_cn, tool_label_cn
from app.ai.agent.tools import AgentContext, toolbox_for_role
from app.core.exceptions import ConflictException, FileException, PermissionDeniedException, StageValidationException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    TopicSelection,
)
from app.models.system import Notification, OperationLog, ReviewRecord, SysFile, SystemConfig
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.guidance.router import (
    StudentGuidanceCreate,
    TeacherGuidanceConfirm,
    TeacherGuidanceCreate,
    admin_guidance_stats,
    student_create_guidance,
    student_list_guidance,
    teacher_confirm_guidance,
    teacher_create_guidance,
    teacher_list_guidance,
    upload_weekly_report,
)
from app.shared import sysconfig
from app.shared.fileperm import ensure_file_access
from app.shared.storage import storage
from app.shared.workflow import GraduationWorkflowService


def _body(resp) -> dict:
    return json.loads(resp.body)


class GuidanceRecordTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(storage, "base_dir", Path(directory).resolve()))
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [3000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (GuidanceRecord, Notification, OperationLog, ReviewRecord, SysFile)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add_all([
            SysUser(id=1, username="t1", real_name="赵导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=2, username="t2", real_name="孙导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="s1", real_name="钱同学", password_hash="x", role="STUDENT", status=1),
            SysUser(id=99, username="admin", real_name="管理员", password_hash="x", role="ADMIN", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=1, teacher_no="T01"),
            TeacherProfile(id=11, user_id=2, teacher_no="T02"),
            StudentProfile(id=20, user_id=3, student_no="2026201"),
        ])
        self.db.add(GraduationTopic(id=30, teacher_id=10, title="毕设过程管理研究", max_students=1, status="CLOSED"))
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1))
        self.db.add(MidtermReport(id=60, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED"))
        self.db.commit()

        self.teacher = CurrentUser(id=1, username="t1", real_name="赵导师", role="TEACHER", profile_id=10)
        self.other_teacher = CurrentUser(id=2, username="t2", real_name="孙导师", role="TEACHER", profile_id=11)
        self.student = CurrentUser(id=3, username="s1", real_name="钱同学", role="STUDENT", profile_id=20)
        self.admin = CurrentUser(id=99, username="admin", real_name="管理员", role="ADMIN", profile_id=None)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _upload(self, previous=0, cycle=40):
        file = UploadFile(filename="周报.txt", file=io.BytesIO("完成文献综述与架构设计初稿".encode()))
        return _body(upload_weekly_report(file, cycle, previous, self.student, self.db))["data"]

    def test_weekly_file_visibility_and_stale_windows(self):
        from app.modules.archive.router import _unreferenced_condition

        with self.assertRaises(ConflictException):
            self._upload(cycle=41)
        first = self._upload()
        draft = _body(student_list_guidance(self.student, self.db))["data"]
        self.assertEqual(draft["draft_file"], first)
        self.assertEqual((draft["confirmed_count"], draft["pending_count"], draft["items"]), (0, 0, []))
        with self.assertRaises(PermissionDeniedException):
            ensure_file_access(self.db, self.teacher, self.db.get(SysFile, first["file_id"]))
        self.assertFalse(self.db.query(SysFile).filter(_unreferenced_condition()).count())
        with self.assertRaises(ConflictException):
            self._upload()
        current = self._upload(first["file_id"])
        body = StudentGuidanceCreate(guidance_date=date(2026, 3, 10), expected_cycle_id=40, file_id=first["file_id"])
        with self.assertRaises(ConflictException):
            student_create_guidance(body, self.student, self.db)
        body.file_id = current["file_id"]
        record = _body(student_create_guidance(body, self.student, self.db))["data"]
        self.assertEqual(record["file"], current)
        with self.assertRaises(ConflictException):
            student_create_guidance(body, self.student, self.db)
        self.assertIsNone(_body(student_list_guidance(self.student, self.db))["data"]["draft_file"])
        file = self.db.get(SysFile, body.file_id)
        ensure_file_access(self.db, self.teacher, file)
        with self.assertRaises(PermissionDeniedException):
            ensure_file_access(self.db, self.other_teacher, file)
        storage.abs_path(file.storage_path).unlink()
        with self.assertRaises(FileException):
            teacher_confirm_guidance(record["id"], TeacherGuidanceConfirm(teacher_feedback="已检查"), self.teacher, self.db)
        self.assertEqual(self.db.get(GuidanceRecord, record["id"]).status, "PENDING_FEEDBACK")

    def test_guidance_flow_soft_gate_and_agent_tool(self):
        # 1. 默认 min_guidance_records=0 不阻断终期
        GraduationWorkflowService.require_can_submit_final(self.db, 20)

        # 2. 开启最低 2 次指导要求后拦截终期
        self.db.add(SystemConfig(key="min_guidance_records", value="2"))
        self.db.commit()
        try:
            from app.db.redis import redis_client
            redis_client.delete(sysconfig.CACHE_KEY)
        except Exception:
            pass
        with self.assertRaisesRegex(StageValidationException, "至少完成 2 次"):
            GraduationWorkflowService.require_can_submit_final(self.db, 20)

        # 3. 学生提交第 1 周周报
        r1 = _body(student_create_guidance(
            StudentGuidanceCreate(week_no=1, guidance_date=date(2026, 3, 10), mode="WRITTEN",
                                  expected_cycle_id=40, file_id=self._upload()["file_id"]),
            user=self.student, db=self.db,
        ))
        self.assertEqual(r1["data"]["status"], "PENDING_FEEDBACK")
        rec1_id = r1["data"]["id"]
        queue = _body(teacher_list_guidance(
            user=self.teacher, db=self.db, page=1, page_size=1, keyword="文献", pending_first=True, include_summary=True,
        ))["data"]
        self.assertEqual(queue["summary"], {"all": 1, "by_status": {"PENDING_FEEDBACK": 1}})
        self.assertEqual(queue["items"][0]["id"], rec1_id)

        # 他人教师不能批阅
        with self.assertRaises(PermissionDeniedException):
            teacher_confirm_guidance(rec1_id, TeacherGuidanceConfirm(teacher_feedback="ok"),
                                     user=self.other_teacher, db=self.db)

        # 导师批阅确认第 1 条
        c1 = _body(teacher_confirm_guidance(
            rec1_id, TeacherGuidanceConfirm(teacher_feedback="架构清晰，建议补充性能压测方案"),
            user=self.teacher, db=self.db,
        ))
        self.assertEqual(c1["data"]["status"], "CONFIRMED")
        self.assertIsNotNone(c1["data"]["confirmed_at"])

        # 导师主动登记第 2 条线下指导
        c2 = _body(teacher_create_guidance(
            TeacherGuidanceCreate(cycle_id=40, week_no=2, guidance_date=date(2026, 3, 17), mode="OFFLINE",
                                  student_summary="实验室演示核心检索模块", teacher_feedback="演示效果良好，可进入论文撰写"),
            user=self.teacher, db=self.db,
        ))
        self.assertEqual(c2["data"]["status"], "CONFIRMED")

        # 达到 2 次后终期放行
        GraduationWorkflowService.require_can_submit_final(self.db, 20)

        # 学生/教师/管理员列表查询均正常
        self.assertEqual(_body(student_list_guidance(user=self.student, db=self.db))["data"]["confirmed_count"], 2)
        self.assertEqual(_body(teacher_list_guidance(page=1, page_size=20, user=self.teacher, db=self.db))["data"]["total"], 2)
        self.assertEqual(_body(admin_guidance_stats(page=1, page_size=20, _=self.admin, db=self.db))["data"]["items"][0]["confirmed_count"], 2)

        # 4. Super-Agent 三端只读工具 + 中文化无英文泄露
        self.assertEqual(tool_label_cn("get_guidance_records"), "过程指导与周报记录查询")
        stu_obs = toolbox_for_role("STUDENT").execute(
            "get_guidance_records", self.db, AgentContext(student_id=20, role="STUDENT"), {}
        )
        self.assertEqual(stu_obs["confirmed_count"], 2)
        cn_text = render_observation_cn("get_guidance_records", stu_obs)
        self.assertIn("导师已确认", cn_text)
        self.assertNotIn("PENDING_FEEDBACK", cn_text)
        self.assertNotIn("CONFIRMED", cn_text)

        tea_obs = toolbox_for_role("TEACHER").execute(
            "get_guidance_records", self.db, AgentContext(teacher_id=10, role="TEACHER"), {"keyword": "钱同学"}
        )
        self.assertEqual(len(tea_obs["records"]), 2)

        adm_obs = toolbox_for_role("ADMIN").execute(
            "get_guidance_records", self.db, AgentContext(role="ADMIN"), {}
        )
        self.assertEqual(adm_obs["total_confirmed"], 2)


if __name__ == "__main__":
    unittest.main()
