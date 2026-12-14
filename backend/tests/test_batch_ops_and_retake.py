"""R2.2 测试: 高频批量审核(走状态机) + 正式答辩问答纪要权限 + 二辩候选筛选与自动标记."""
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from pydantic import ValidationError
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException, PermissionDeniedException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationSchedule,
    GraduationTopic,
    GuidanceRecord,
    TopicSelection,
)
from app.models.defense import (
    ArchivePackage,
    DefenseAssignment,
    DefenseExaminer,
    DefenseResult,
    DefenseSession,
)
from app.models.system import Notification, OperationLog, ReviewRecord
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.archive.router import BatchArchiveApprove, batch_approve_packages
from app.modules.defense.router import (
    AssignmentAdd,
    MinutesSaveRequest,
    add_assignments,
    my_sessions,
    retake_candidates,
    save_defense_minutes,
)
from app.modules.guidance.router import (
    BatchGuidanceConfirm,
    TeacherGuidanceConfirm,
    teacher_batch_confirm_guidance,
    teacher_confirm_guidance,
)
from app.modules.topic.router import BatchTopicIds, admin_batch_publish_topics
from app.shared import state_machine as sm


def _body(resp) -> dict:
    return json.loads(resp.body)


class BatchOpsAndRetakeTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [9000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (OperationLog, Notification, ReviewRecord, DefenseAssignment, GraduationProcess)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add(GraduationSchedule(id=1, academic_year="2026", is_active=1))
        self.db.add_all([
            SysUser(id=1, username="admin", real_name="教务员", password_hash="x", role="ADMIN", status=1),
            SysUser(id=2, username="t1", real_name="张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="t2", real_name="王评委", password_hash="x", role="TEACHER", status=1),
            SysUser(id=4, username="s1", real_name="陈同学", password_hash="x", role="STUDENT", status=1),
            SysUser(id=5, username="s2", real_name="林同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=2, teacher_no="T01"),
            TeacherProfile(id=11, user_id=3, teacher_no="T02"),
        ])
        self.db.add_all([
            StudentProfile(id=20, user_id=4, student_no="2026101"),
            StudentProfile(id=21, user_id=5, student_no="2026102"),
        ])
        self.db.add_all([
            GraduationTopic(id=30, teacher_id=10, title="草稿题目A", max_students=1, status="DRAFT"),
            GraduationTopic(id=31, teacher_id=10, title="已关闭题目B", max_students=1, status="CLOSED"),
        ])
        self.db.add_all([
            GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=31, teacher_id=10, status="ACTIVE"),
            GraduationCycle(id=41, student_id=21, academic_year="2026", topic_id=31, teacher_id=11, status="ACTIVE"),
        ])
        self.db.add_all([
            TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=31, teacher_id=10, status="APPROVED", active_flag=1),
            TopicSelection(id=51, student_id=21, cycle_id=41, topic_id=31, teacher_id=11, status="APPROVED", active_flag=1),
        ])
        self.db.add_all([
            GuidanceRecord(
                id=60, cycle_id=40, student_id=20, teacher_id=10, week_no=1,
                guidance_date=date(2026, 3, 1), mode="WRITTEN",
                student_summary="完成需求分析", status="PENDING_FEEDBACK",
            ),
            GuidanceRecord(
                id=61, cycle_id=41, student_id=21, teacher_id=11, week_no=1,
                guidance_date=date(2026, 3, 1), mode="WRITTEN",
                student_summary="他人学生周报", status="PENDING_FEEDBACK",
            ),
        ])
        now = datetime.now()
        # 一辩已结束且陈同学 FAIL, 林同学 PASS
        self.db.add_all([
            DefenseSession(
                id=70, academic_year="2026", stage="FINAL", title="终期一辩",
                starts_at=now - timedelta(days=3), ends_at=now - timedelta(days=3) + timedelta(hours=2),
                status="FINISHED",
            ),
            DefenseSession(
                id=71, academic_year="2026", stage="FINAL", title="终期二辩",
                starts_at=now + timedelta(days=2), ends_at=now + timedelta(days=2, hours=2),
                status="DRAFT", capacity=10,
            ),
        ])
        self.db.add(DefenseExaminer(id=72, session_id=70, teacher_id=11, examiner_role="CHAIR"))
        self.db.add_all([
            DefenseAssignment(id=73, session_id=70, cycle_id=40, seat_status="ATTENDED"),
            DefenseAssignment(id=74, session_id=70, cycle_id=41, seat_status="ATTENDED"),
        ])
        self.db.add_all([
            DefenseResult(id=75, assignment_id=73, cycle_id=40, stage="FINAL", score=52, decision="FAIL", status="READY"),
            DefenseResult(id=76, assignment_id=74, cycle_id=41, stage="FINAL", score=88, decision="PASS", status="PUBLISHED", published_at=now),
        ])
        self.db.add(GraduationMaterial(id=80, cycle_id=41, student_id=21, topic_id=31, teacher_id=11, status="APPROVED"))
        self.db.add(ArchivePackage(id=85, cycle_id=41, student_id=21, teacher_id=11, title="林同学成果包", status="PENDING"))
        self.db.commit()

        self.admin = CurrentUser(id=1, username="admin", real_name="教务员", role="ADMIN", profile_id=None)
        self.teacher1 = CurrentUser(id=2, username="t1", real_name="张导师", role="TEACHER", profile_id=10)
        self.examiner = CurrentUser(id=3, username="t2", real_name="王评委", role="TEACHER", profile_id=11)
        self.student1 = CurrentUser(id=4, username="s1", real_name="陈同学", role="STUDENT", profile_id=20)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_defense_minutes_and_retake_flow(self):
        # 1. 非本场次评委不能填写纪要; 被指派评委可填写
        with self.assertRaises(PermissionDeniedException):
            save_defense_minutes(73, MinutesSaveRequest(qa_minutes="越权记录"), user=self.teacher1, db=self.db)
        saved = _body(save_defense_minutes(73, MinutesSaveRequest(qa_minutes="问：Redis 持久化策略？答：AOF+RDB"), user=self.examiner, db=self.db))
        self.assertIn("AOF+RDB", saved["data"]["qa_minutes"])

        # 2. 未发布结论前学生不可见问答纪要; 发布后可见
        stu_before = _body(my_sessions(user=self.student1, db=self.db))["data"]
        self.assertIsNone(stu_before[0]["assignment"]["qa_minutes"])
        r75 = self.db.get(DefenseResult, 75)
        r75.status = "PUBLISHED"
        r75.published_at = datetime.now()
        self.db.commit()
        stu_after = _body(my_sessions(user=self.student1, db=self.db))["data"]
        self.assertIn("AOF+RDB", stu_after[0]["assignment"]["qa_minutes"])

        # 3. 二辩候选筛出陈同学(FAIL), 排入二辩场次后自动标记 is_retake=True 且不再出现在候选名单
        cands = _body(retake_candidates(academic_year="2026", stage="FINAL", _=self.admin, db=self.db))["data"]["items"]
        self.assertEqual([c["cycle_id"] for c in cands], [40])
        added = _body(add_assignments(71, AssignmentAdd(cycle_ids=[40]), user=self.admin, db=self.db))["data"]["added"]
        new_seat = self.db.get(DefenseAssignment, added[0])
        self.assertTrue(new_seat.is_retake)
        cands_after = _body(retake_candidates(academic_year="2026", stage="FINAL", _=self.admin, db=self.db))["data"]["items"]
        self.assertEqual(cands_after, [])

    def test_failed_guidance_does_not_overwrite_previous_feedback_or_commit_partial_effects(self):
        self.db.add_all([
            GuidanceRecord(id=62, cycle_id=40, student_id=20, teacher_id=10, week_no=2, guidance_date=date.today(),
                           student_summary="已批阅", teacher_feedback="原评语", status="CONFIRMED"),
            GuidanceRecord(id=63, cycle_id=40, student_id=20, teacher_id=10, week_no=3, guidance_date=date.today(),
                           student_summary="本周进度", status="PENDING_FEEDBACK"),
        ])
        self.db.commit()
        before = sm.transition

        def fail_after_transition(db, entity, obj, *args, **kwargs):
            before(db, entity, obj, *args, **kwargs)
            if obj.id == 60:
                raise RuntimeError("private-details")

        with patch.object(sm, "transition", side_effect=fail_after_transition):
            payload = BatchGuidanceConfirm(record_ids=[62, 60, 61, 63, 63], teacher_feedback=" 新评语 ")
            result = _body(teacher_batch_confirm_guidance(payload, self.teacher1, self.db))["data"]
        self.assertEqual(result["succeeded"], [63])
        self.assertEqual(result["failed"], 3)
        self.assertNotIn("private-details", str(result))
        self.db.expire_all()
        self.assertEqual(self.db.get(GuidanceRecord, 60).status, "PENDING_FEEDBACK")
        self.assertIsNone(self.db.get(GuidanceRecord, 60).confirmed_at)
        self.assertIsNone(self.db.get(GuidanceRecord, 60).teacher_feedback)
        self.assertIsNone(self.db.get(GuidanceRecord, 61).teacher_feedback)
        self.assertEqual(self.db.get(GuidanceRecord, 62).teacher_feedback, "原评语")
        self.assertEqual(self.db.get(GuidanceRecord, 63).teacher_feedback, "新评语")
        records = self.db.scalars(select(ReviewRecord)).all()
        self.assertEqual([(r.business_id, r.reviewer_id, r.action) for r in records], [(63, self.teacher1.id, "CONFIRM")])
        self.assertNotIn("新评语", records[0].comment)
        self.assertEqual(list(self.db.scalars(select(Notification.business_id))), [63])
        with self.assertRaises(ConflictException):
            teacher_confirm_guidance(62, TeacherGuidanceConfirm(teacher_feedback="旧窗口"), self.teacher1, self.db)
        with self.assertRaises(ValidationError):
            BatchGuidanceConfirm(record_ids=[60], teacher_feedback="  ")
        self.db.commit()
        self.assertEqual(self.db.get(GuidanceRecord, 62).teacher_feedback, "原评语")

    def test_batch_topic_failure_rolls_back_status_and_time_and_hides_internal_details(self):
        before = sm.transition

        def fail_after_publish(*args, **kwargs):
            before(*args, **kwargs)
            raise RuntimeError("private-details")

        with patch.object(sm, "transition", side_effect=fail_after_publish):
            res = _body(admin_batch_publish_topics(BatchTopicIds(topic_ids=[30, 30]), self.admin, self.db))["data"]
        self.assertEqual(res["failed"], 1)
        self.assertEqual(res["succeeded"], [])
        self.assertNotIn("private-details", str(res))
        self.db.expire_all()
        self.assertEqual(self.db.get(GraduationTopic, 30).status, "DRAFT")
        self.assertIsNone(self.db.get(GraduationTopic, 30).publish_time)

    def test_batch_operations_use_state_machine_and_report_partial_errors(self):
        # 1. 题目批量发布: #30(DRAFT) 成功, #31(CLOSED) 失败但不阻断
        t_res = _body(admin_batch_publish_topics(BatchTopicIds(topic_ids=[30, 31]), user=self.admin, db=self.db))["data"]
        self.assertEqual(t_res["succeeded"], [30])
        self.assertEqual(t_res["failed"], 1)
        self.assertEqual(self.db.get(GraduationTopic, 30).status, "PUBLISHED")

        # 2. 指导周报批量确认: #60(本人学生) 成功, #61(他人学生) 被拒
        g_res = _body(teacher_batch_confirm_guidance(
            BatchGuidanceConfirm(record_ids=[60, 61], teacher_feedback="进展良好，按计划推进"),
            user=self.teacher1, db=self.db,
        ))["data"]
        self.assertEqual(g_res["succeeded"], [60])
        self.assertEqual(g_res["failed"], 1)
        self.assertEqual(self.db.get(GuidanceRecord, 60).status, "CONFIRMED")
        self.assertEqual(self.db.get(GuidanceRecord, 61).status, "PENDING_FEEDBACK")

        # 3. 归档包批量确认: #85(PENDING 且答辩通过+材料通过) 成功转 ARCHIVED
        a_res = _body(batch_approve_packages(
            BatchArchiveApprove(package_ids=[85], comment="材料齐全，批量归档"),
            user=self.admin, db=self.db,
        ))["data"]
        self.assertEqual(a_res["succeeded"], [85])
        self.assertEqual(self.db.get(ArchivePackage, 85).status, "ARCHIVED")


if __name__ == "__main__":
    unittest.main()
