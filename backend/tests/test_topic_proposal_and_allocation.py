"""P0.1 测试: 学生自拟题目申报/审批立项 + 教务未选题一键调剂."""
import json
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, PermissionDeniedException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationProcess,
    GraduationTopic,
    TopicSelection,
)
from app.models.system import Notification, OperationLog, ReviewRecord
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.modules.announcement.router import my_notifications
from app.modules.selection.router import (
    AllocateSelectionRequest,
    ApplyRequest,
    admin_allocate_selection,
    admin_unassigned_students,
    apply_selection,
)
from app.modules.topic.router import (
    ProposalReviewRequest,
    StudentProposalRequest,
    approve_proposal,
    my_proposals,
    propose_topic,
    reject_proposal,
    teacher_proposals,
    withdraw_proposal,
)
from app.shared import state_machine as sm
from app.shared.review_queue import review_queue

ADMIN = CurrentUser(id=99, username="admin", real_name="教务管理员", role="ADMIN", profile_id=None)


def _body(resp) -> dict:
    return json.loads(resp.body)


class TopicProposalAndAllocationTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [1000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj,
                    (GraduationTopic, TopicSelection, GraduationCycle, GraduationProcess,
                     Notification, OperationLog, ReviewRecord),
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add(College(id=1, name="计算机学院", code="CS"))
        self.db.add(Major(id=1, name="软件工程", code="SE", college_id=1))
        self.db.add_all([
            SysUser(id=1, username="t001", real_name="张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=2, username="s001", real_name="李同学", password_hash="x", role="STUDENT", status=1),
            SysUser(id=3, username="s002", real_name="王同学", password_hash="x", role="STUDENT", status=1),
            SysUser(id=99, username="admin", real_name="教务管理员", password_hash="x", role="ADMIN", status=1),
        ])
        self.db.add(TeacherProfile(id=10, user_id=1, teacher_no="T001", title="副教授"))
        self.db.add_all([
            StudentProfile(id=20, user_id=2, student_no="2026001", college_id=1, major_id=1, grade="2026"),
            StudentProfile(id=21, user_id=3, student_no="2026002", college_id=1, major_id=1, grade="2026"),
        ])
        self.db.commit()

        self.teacher = CurrentUser(id=1, username="t001", real_name="张导师", role="TEACHER", profile_id=10)
        self.student1 = CurrentUser(id=2, username="s001", real_name="李同学", role="STUDENT", profile_id=20)
        self.student2 = CurrentUser(id=3, username="s002", real_name="王同学", role="STUDENT", profile_id=21)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_student_propose_reject_repropose_and_approve(self):
        req = StudentProposalRequest(
            teacher_id=10,
            title="基于多智能体的高校论文辅导系统设计与实现",
            description="结合自身实习项目，实现多智能体协同检索与论文写作辅助平台。",
            requirements="完成前后端与评测数据集构建",
            topic_type="软件开发",
            difficulty="HARD",
        )
        res = _body(propose_topic(req, user=self.student1, db=self.db))
        self.assertEqual(res["code"], 0)
        topic_id = res["data"]["id"]
        self.assertEqual(res["data"]["origin"], "STUDENT")
        self.assertEqual(res["data"]["status"], "PROPOSED")

        # 重复申报被拦截
        with self.assertRaises(ConflictException):
            propose_topic(req, user=self.student1, db=self.db)

        # 导师可见自拟列表
        t_list = _body(teacher_proposals(page=1, page_size=10, status="PROPOSED", keyword="李同学",
                                         user=self.teacher, db=self.db))
        self.assertEqual(t_list["data"]["total"], 1)
        self.assertEqual(t_list["data"]["items"][0]["proposer_student_no"], "2026001")

        # 驳回必须填写意见
        with self.assertRaises(BusinessException):
            reject_proposal(topic_id, ProposalReviewRequest(comment="   "), user=self.teacher, db=self.db)

        rej = _body(reject_proposal(topic_id, ProposalReviewRequest(comment="题目范围偏大，请聚焦评测模块"),
                                    user=self.teacher, db=self.db))
        self.assertEqual(rej["data"]["status"], "PROPOSAL_REJECTED")

        # 驳回后学生可再次申报
        req2 = StudentProposalRequest(
            teacher_id=10,
            title="基于多智能体的论文质量评测子系统实现",
            description="聚焦论文规范性评测与可解释反馈机制设计与实现。",
            topic_type="软件开发",
        )
        res2 = _body(propose_topic(req2, user=self.student1, db=self.db))
        topic2_id = res2["data"]["id"]

        # 导师批准立项: 自动完成选题并进入开题阶段
        appr = _body(approve_proposal(topic2_id, ProposalReviewRequest(comment="聚焦清晰，同意立项"),
                                      user=self.teacher, db=self.db))
        self.assertEqual(appr["code"], 0)
        topic2 = self.db.get(GraduationTopic, topic2_id)
        self.assertEqual(topic2.status, "CLOSED")
        self.assertIsNotNone(topic2.publish_time)
        sel = self.db.get(TopicSelection, appr["data"]["selection_id"])
        self.assertEqual(sel.status, "APPROVED")
        self.assertEqual(sel.student_id, 20)
        proc = self.db.query(GraduationProcess).filter_by(student_id=20).one()
        self.assertEqual(proc.current_stage, "OPENING")

        # 学生查看自己的自拟申报记录
        mine = _body(my_proposals(user=self.student1, db=self.db))
        self.assertEqual(len(mine["data"]), 2)

    def _proposal(self):
        body = StudentProposalRequest(teacher_id=10, title="自拟自动化审批交接", description="评估不同审批路径和撤回时的状态一致性。")
        return _body(propose_topic(body, user=self.student1, db=self.db))["data"]["id"]

    def test_proposal_notice_scope_and_legacy_collision(self):
        pid = self._proposal()
        self.db.add_all([
            Notification(user_id=1, business_type="TOPIC_SELECTION", business_id=pid, title="学生自拟题目待审批: 旧申报"),
            Notification(user_id=1, business_type="TOPIC_SELECTION", business_id=pid, title="新选题申请: 常规申请"),
        ])
        self.db.commit()
        rows = _body(my_notifications(page=1, page_size=10, user=self.teacher, db=self.db))["data"]["items"]
        target = f"/teacher/topics?review={pid}"
        self.assertEqual(sum(row["path"] == target for row in rows), 2)
        self.assertIn(f"/teacher/selections?review={pid}", {row["path"] for row in rows})
        ctx, actions, _ = review_queue(self.db, self.teacher)
        self.assertEqual(ctx["待办"]["自拟题目审批"], 1)
        self.assertEqual(actions[0]["route"], target)
        self.assertNotIn("自拟自动化审批交接", str(ctx))
        outsider = CurrentUser(id=9, username="other", real_name="其他导师", role="TEACHER", profile_id=19)
        other = _body(teacher_proposals(page=1, page_size=5, record_id=pid, user=outsider, db=self.db))["data"]
        self.assertEqual(other["total"], 0)

    def test_withdrawn_proposal_unlocks_ordinary_selection(self):
        pid = self._proposal()
        self.db.add(GraduationTopic(id=50, teacher_id=10, title="普通题目", max_students=1, status="PUBLISHED"))
        self.db.commit()
        regular = ApplyRequest(topic_id=50, reason="已完成技术预研，希望申请普通题目。")
        with self.assertRaises(ConflictException):
            apply_selection(regular, user=self.student1, db=self.db)
        with self.assertRaises(ConflictException):
            admin_allocate_selection(AllocateSelectionRequest(student_id=20, topic_id=50), user=ADMIN, db=self.db)
        with self.assertRaises(ConflictException):
            withdraw_proposal(pid, user=self.student2, db=self.db)
        with self.assertRaises(PermissionDeniedException):
            sm.transition(self.db, sm.TOPIC, self.db.get(GraduationTopic, pid), "withdraw_proposal", self.student2)
        self.assertEqual(_body(withdraw_proposal(pid, user=self.student1, db=self.db))["data"]["status"], "PROPOSAL_WITHDRAWN")
        for review in (approve_proposal, reject_proposal):
            with self.assertRaises(ConflictException):
                review(pid, ProposalReviewRequest(comment="旧页面"), user=self.teacher, db=self.db)
        self.assertNotIn("自拟题目审批", review_queue(self.db, self.teacher)[0]["待办"])
        self.assertEqual(_body(apply_selection(regular, user=self.student1, db=self.db))["code"], 0)

    def test_proposal_approval_hands_off_to_required_task(self):
        pid = self._proposal()
        with patch("app.shared.task_book_queue.sysconfig.get_bool", return_value=True):
            decision = _body(approve_proposal(pid, ProposalReviewRequest(), user=self.teacher, db=self.db))["data"]
        sel = self.db.get(TopicSelection, decision["selection_id"])
        self.assertEqual(decision["next_task_cycle"], sel.cycle_id)
        self.assertEqual(sel.status, "APPROVED")
        self.assertEqual(self.db.get(GraduationTopic, pid).status, "CLOSED")

    def test_admin_allocation_fills_final_slot_and_frees_other_pending(self):
        self.db.add(GraduationTopic(id=50, teacher_id=10, title="普通课题", max_students=1, status="PUBLISHED"))
        self.db.commit()
        req = _body(apply_selection(ApplyRequest(topic_id=50, reason="希望加入相关技术领域的研究。"),
                                    user=self.student2, db=self.db))["data"]
        result = _body(admin_allocate_selection(AllocateSelectionRequest(student_id=20, topic_id=50),
                                                user=ADMIN, db=self.db))["data"]
        self.assertEqual(result["released_count"], 1)
        self.assertIsNone(self.db.get(TopicSelection, req["id"]).active_flag)

    def test_admin_unassigned_and_allocate_selection(self):
        pub_topic = GraduationTopic(
            id=50, teacher_id=10, title="分布式日志检索平台", description="日志采集与检索",
            topic_type="软件开发", difficulty="MEDIUM", max_students=1, status="PUBLISHED", origin="TEACHER",
        )
        self.db.add(pub_topic)
        self.db.commit()

        # 初始两名学生均未选题
        unassigned = _body(admin_unassigned_students(page=1, page_size=20, _=ADMIN, db=self.db))
        self.assertEqual(unassigned["data"]["total"], 2)

        # 给学生1调剂分配
        alloc = _body(admin_allocate_selection(
            AllocateSelectionRequest(student_id=20, topic_id=50, reason="选题截止后统一调剂"),
            user=ADMIN, db=self.db,
        ))
        self.assertEqual(alloc["code"], 0)
        self.assertEqual(alloc["data"]["status"], "APPROVED")
        self.assertEqual(self.db.get(GraduationTopic, 50).status, "CLOSED")

        # 未选题名单仅剩学生2
        unassigned2 = _body(admin_unassigned_students(page=1, page_size=20, _=ADMIN, db=self.db))
        self.assertEqual(unassigned2["data"]["total"], 1)
        self.assertEqual(unassigned2["data"]["items"][0]["student_id"], 21)

        # 题目已满/关闭，无法再调剂给学生2
        with self.assertRaises(BusinessException):
            admin_allocate_selection(
                AllocateSelectionRequest(student_id=21, topic_id=50),
                user=ADMIN, db=self.db,
            )


if __name__ == "__main__":
    unittest.main()
