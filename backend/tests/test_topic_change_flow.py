"""G2 测试: 中途改题(题目微调)与换题(更换课题)二级审批流、越权拦截与原子同步."""
import json
import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, PermissionDeniedException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationProcess,
    GraduationSchedule,
    GraduationTopic,
    OpeningReport,
    TaskBook,
    TopicChangeRequest,
    TopicSelection,
)
from app.models.system import Notification, OperationLog, ReviewRecord
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.topic_change.router import (
    TopicChangeCreate,
    TopicChangeDecision,
    admin_approve_change,
    student_cancel_change,
    student_create_change,
    teacher_approve_change,
)


def _body(resp) -> dict:
    return json.loads(resp.body)


class TopicChangeFlowTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [300]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (TopicChangeRequest, Notification, OperationLog, ReviewRecord)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add(GraduationSchedule(id=1, academic_year="2026", is_active=1))
        self.db.add_all([
            SysUser(id=1, username="admin", real_name="教务员", password_hash="x", role="ADMIN", status=1),
            SysUser(id=2, username="t1", real_name="张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="t2", real_name="李导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=4, username="s1", real_name="王同学", password_hash="x", role="STUDENT", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=2, teacher_no="T01"),
            TeacherProfile(id=11, user_id=3, teacher_no="T02"),
        ])
        self.db.add(StudentProfile(id=20, user_id=4, student_no="2026301"))
        self.db.add_all([
            GraduationTopic(id=30, teacher_id=10, title="旧课题：智能推荐系统", max_students=1, status="CLOSED"),
            GraduationTopic(id=31, teacher_id=11, title="新课题：分布式检索架构", max_students=1, status="PUBLISHED"),
        ])
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(TopicSelection(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED", active_flag=1))
        self.db.add(GraduationProcess(id=55, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, current_stage="OPENING", progress_percent=20))
        self.db.add(TaskBook(id=56, cycle_id=40, student_id=20, teacher_id=10, topic_id=30, status="DRAFT"))
        self.db.add(OpeningReport(id=57, cycle_id=40, student_id=20, teacher_id=10, topic_id=30, title="开题", status="DRAFT"))
        self.db.commit()

        self.admin = CurrentUser(id=1, username="admin", real_name="教务员", role="ADMIN", profile_id=None)
        self.t1 = CurrentUser(id=2, username="t1", real_name="张导师", role="TEACHER", profile_id=10)
        self.t2 = CurrentUser(id=3, username="t2", real_name="李导师", role="TEACHER", profile_id=11)
        self.stu = CurrentUser(id=4, username="s1", real_name="王同学", role="STUDENT", profile_id=20)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_personal_topic_remains_private_and_new_topic_releases_other_applications(self):
        previous = self.db.get(GraduationTopic, 30)
        previous.origin = "STUDENT"
        previous.proposer_student_id = 20
        self.db.add(SysUser(id=5, username="s2", real_name="另外学生", password_hash="x", role="STUDENT", status=1))
        self.db.add(StudentProfile(id=21, user_id=5, student_no="2026302"))
        self.db.add(GraduationCycle(id=41, student_id=21, academic_year="2026", status="ACTIVE"))
        self.db.add(TopicSelection(id=51, student_id=21, cycle_id=41, topic_id=31, teacher_id=11, status="PENDING"))
        self.db.commit()
        req = _body(student_create_change(
            TopicChangeCreate(change_type="TOPIC_SWITCH", new_topic_id=31, reason="转换到新研究领域，原题保留申报历史"),
            user=self.stu, db=self.db))["data"]
        teacher_approve_change(req["id"], TopicChangeDecision(comment="同意"), user=self.t1, db=self.db)
        admin_approve_change(req["id"], TopicChangeDecision(comment="已核实"), user=self.admin, db=self.db)
        self.db.expire_all()
        self.assertEqual(previous.status, "CLOSED")
        self.assertEqual(self.db.get(TopicSelection, 51).status, "CANCELLED")
        self.assertIsNone(self.db.get(TopicSelection, 51).active_flag)

    def test_title_adjust_and_cancel_and_topic_switch(self):
        # 1. 提交题目微调 -> 撤回
        r1 = _body(student_create_change(
            TopicChangeCreate(change_type="TITLE_ADJUST", new_title="智能推荐系统设计与性能优化", reason="聚焦冷启动与召回优化"),
            user=self.stu, db=self.db,
        ))["data"]
        self.assertEqual(r1["status"], "PENDING_TEACHER")
        # 有在途申请时禁止重复提交
        with self.assertRaises(BusinessException):
            student_create_change(
                TopicChangeCreate(change_type="TITLE_ADJUST", new_title="重复提交测试题目", reason="重复测试原因说明"),
                user=self.stu, db=self.db,
            )
        canceled = _body(student_cancel_change(r1["id"], user=self.stu, db=self.db))["data"]
        self.assertEqual(canceled["status"], "CANCELLED")

        # 2. 再次提交微调 -> 越权导师拒绝 -> 原导师初审通过 -> 教务终审通过 -> 题目标题更新
        r2 = _body(student_create_change(
            TopicChangeCreate(change_type="TITLE_ADJUST", new_title="智能推荐系统设计与性能优化", reason="进一步明确研究边界"),
            user=self.stu, db=self.db,
        ))["data"]
        with self.assertRaises(PermissionDeniedException):
            teacher_approve_change(r2["id"], TopicChangeDecision(comment="越权"), user=self.t2, db=self.db)
        _body(teacher_approve_change(r2["id"], TopicChangeDecision(comment="同意微调"), user=self.t1, db=self.db))
        _body(admin_approve_change(r2["id"], TopicChangeDecision(comment="教务同意"), user=self.admin, db=self.db))
        self.assertEqual(self.db.get(GraduationTopic, 30).title, "智能推荐系统设计与性能优化")

        # 3. 申请更换课题(#30 -> #31) -> 导师初审 -> 教务终审 -> cycle/process/selection/taskbook/opening 同步, 旧题重开/新题满额关闭
        r3 = _body(student_create_change(
            TopicChangeCreate(change_type="TOPIC_SWITCH", new_topic_id=31, reason="结合实习方向更换为分布式检索课题"),
            user=self.stu, db=self.db,
        ))["data"]
        _body(teacher_approve_change(r3["id"], TopicChangeDecision(comment="同意转题"), user=self.t1, db=self.db))
        _body(admin_approve_change(r3["id"], TopicChangeDecision(comment="批准换题"), user=self.admin, db=self.db))

        self.assertEqual(self.db.get(GraduationCycle, 40).topic_id, 31)
        self.assertEqual(self.db.get(GraduationCycle, 40).teacher_id, 11)
        self.assertEqual(self.db.get(GraduationProcess, 55).topic_id, 31)
        self.assertEqual(self.db.get(TopicSelection, 50).topic_id, 31)
        self.assertEqual(self.db.get(TaskBook, 56).topic_id, 31)
        self.assertEqual(self.db.get(OpeningReport, 57).teacher_id, 11)
        self.assertEqual(self.db.get(GraduationTopic, 30).status, "PUBLISHED")
        self.assertEqual(self.db.get(GraduationTopic, 31).status, "CLOSED")


if __name__ == "__main__":
    unittest.main()
