"""P1.2 测试: 匿名交叉盲审模式(匿名编号生成、直属导师回避、评委服务端零实名泄漏、管理员完整可见)."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import (
    GraduationCycle,
    GraduationMaterial,
    GraduationMaterialFile,
    GraduationTopic,
)
from app.models.defense import DefenseAssignment, DefenseExaminer, DefenseSession
from app.models.system import SysFile
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.defense.router import (
    AssignmentAdd,
    ExaminerAdd,
    SessionCreate,
    add_assignments,
    add_examiner,
    create_session,
    get_review,
    get_session,
    my_review_queue,
)
from app.modules.file.router import preview_file

ADMIN = CurrentUser(id=99, username="admin", real_name="教务管理员", role="ADMIN", profile_id=None)


def _body(resp) -> dict:
    return json.loads(resp.body)


class BlindReviewTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [5000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(
                    obj, (DefenseSession, DefenseAssignment, DefenseExaminer, SysFile)
                ):
                    obj.id = seq[0]
                    seq[0] += 1

        self.db.add_all([
            SysUser(id=1, username="sup", real_name="直属张导师", password_hash="x", role="TEACHER", status=1),
            SysUser(id=2, username="rev", real_name="交叉李评委", password_hash="x", role="TEACHER", status=1),
            SysUser(id=3, username="stu", real_name="隐藏真实姓名王小明", password_hash="x", role="STUDENT", status=1),
            SysUser(id=99, username="admin", real_name="教务管理员", password_hash="x", role="ADMIN", status=1),
        ])
        self.db.add_all([
            TeacherProfile(id=10, user_id=1, teacher_no="T01"),
            TeacherProfile(id=11, user_id=2, teacher_no="T02"),
            StudentProfile(id=20, user_id=3, student_no="2026999"),
        ])
        self.db.add(GraduationTopic(id=30, teacher_id=10, title="盲审脱敏课题研究", max_students=1, status="CLOSED"))
        self.db.add(GraduationCycle(id=40, student_id=20, academic_year="2026", topic_id=30, teacher_id=10, status="ACTIVE"))
        self.db.add(GraduationMaterial(id=50, student_id=20, cycle_id=40, topic_id=30, teacher_id=10, status="APPROVED"))
        self.db.add(SysFile(
            id=60, original_name="2026999_隐藏真实姓名王小明_毕业论文.md", stored_name="p.md",
            extension="md", size=12, storage_path="p.md", uploader_id=3,
        ))
        self.db.add(GraduationMaterialFile(id=70, material_id=50, file_id=60, material_type="THESIS"))
        self.db.commit()

        self.supervisor = CurrentUser(id=1, username="sup", real_name="直属张导师", role="TEACHER", profile_id=10)
        self.examiner = CurrentUser(id=2, username="rev", real_name="交叉李评委", role="TEACHER", profile_id=11)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_blind_session_masking_and_supervisor_avoidance(self):
        # 1. 创建盲审场次
        sess_res = _body(create_session(
            SessionCreate(
                academic_year="2026", stage="FINAL", title="2026 终期双盲评阅组",
                starts_at=datetime(2026, 5, 20, 9, 0), ends_at=datetime(2026, 5, 20, 12, 0),
                location="线上盲审", capacity=10, is_blind=True,
            ),
            user=ADMIN, db=self.db,
        ))
        sid = sess_res["data"]["id"]
        self.assertTrue(sess_res["data"]["is_blind"])

        # 2. 排入学生 -> 自动生成匿名编号
        add_res = _body(add_assignments(sid, AssignmentAdd(cycle_ids=[40]), user=ADMIN, db=self.db))
        aid = add_res["data"]["added"][0]
        a = self.db.get(DefenseAssignment, aid)
        self.assertTrue(a.anonymous_code.startswith(f"B2026-S{sid}-"))

        # 3. 盲审回避: 不能把该生直属导师(profile_id=10)加入评委组
        with self.assertRaisesRegex(ConflictException, "盲审回避"):
            add_examiner(sid, ExaminerAdd(teacher_id=10, examiner_role="EXAMINER"), user=ADMIN, db=self.db)

        # 4. 非直属交叉评委(profile_id=11)可顺利加入
        add_examiner(sid, ExaminerAdd(teacher_id=11, examiner_role="CHAIR"), user=ADMIN, db=self.db)

        # 5. 评委视角: 队列 / 评审详情 / 场次详情 均零实名泄漏
        queue_json = json.dumps(_body(my_review_queue(user=self.examiner, db=self.db)), ensure_ascii=False)
        self.assertNotIn("隐藏真实姓名王小明", queue_json)
        self.assertNotIn("2026999", queue_json)
        self.assertNotIn("直属张导师", queue_json)
        self.assertIn(a.anonymous_code, queue_json)

        review_data = _body(get_review(aid, user=self.examiner, db=self.db))
        review_json = json.dumps(review_data, ensure_ascii=False)
        self.assertNotIn("隐藏真实姓名王小明", review_json)
        self.assertNotIn("2026999", review_json)
        self.assertNotIn("直属张导师", review_json)
        self.assertEqual(review_data["data"]["materials"]["graduation_files"][0]["original_name"],
                         f"{a.anonymous_code}_THESIS.md")

        sess_examiner_json = json.dumps(_body(get_session(sid, user=self.examiner, db=self.db)), ensure_ascii=False)
        self.assertNotIn("隐藏真实姓名王小明", sess_examiner_json)

        # 6. 管理员视角: 可见完整实名 + 匿名编号对照
        sess_admin = _body(get_session(sid, user=ADMIN, db=self.db))["data"]
        self.assertEqual(sess_admin["assignments"][0]["student_name"], "隐藏真实姓名王小明")
        self.assertEqual(sess_admin["assignments"][0]["anonymous_code"], a.anonymous_code)

        # 7. 文件预览端点同样脱敏文件名
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "p.md").write_text("# 论文正文", encoding="utf-8")
            with mock.patch("app.modules.file.router.storage.abs_path", side_effect=lambda rel: root / rel):
                pv = _body(preview_file(60, user=self.examiner, db=self.db))["data"]
                self.assertEqual(pv["original_name"], f"{a.anonymous_code}_THESIS.md")
                self.assertNotIn("隐藏真实姓名王小明", pv["original_name"])


if __name__ == "__main__":
    unittest.main()
