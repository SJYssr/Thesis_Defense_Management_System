"""G1 测试: 组织架构(学院/专业/班级)三级 CRUD、重名冲突与引用防误删校验."""
import json
import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.system import OperationLog
from app.models.user import ClassInfo, College, Major, StudentProfile, SysUser
from app.modules.user.router import (
    ClassPayload,
    CollegePayload,
    MajorPayload,
    create_class,
    create_college,
    create_major,
    delete_class,
    delete_college,
    delete_major,
    org_tree,
    update_class,
    update_college,
    update_major,
)


def _body(resp) -> dict:
    return json.loads(resp.body)


class OrgManagementTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [100]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(obj, (College, Major, ClassInfo, OperationLog)):
                    obj.id = seq[0]
                    seq[0] += 1

        self.admin = CurrentUser(id=1, username="admin", real_name="教务员", role="ADMIN", profile_id=None)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_org_crud_tree_and_referential_guards(self):
        # 1. 创建学院 -> 专业 -> 班级
        c = _body(create_college(CollegePayload(name="人工智能学院", code="AI"), user=self.admin, db=self.db))["data"]
        m = _body(create_major(MajorPayload(college_id=c["id"], name="智能科学与技术", code="IST"), user=self.admin, db=self.db))["data"]
        cl = _body(create_class(ClassPayload(major_id=m["id"], name="智能2301", grade="2023"), user=self.admin, db=self.db))["data"]

        # 重名拦截
        with self.assertRaises(BusinessException):
            create_college(CollegePayload(name="人工智能学院"), user=self.admin, db=self.db)
        with self.assertRaises(BusinessException):
            create_class(ClassPayload(major_id=m["id"], name="智能2301"), user=self.admin, db=self.db)

        # 更新名称
        _body(update_college(c["id"], CollegePayload(name="人工智能与数据学院", code="AID"), user=self.admin, db=self.db))
        _body(update_major(m["id"], MajorPayload(college_id=c["id"], name="人工智能", code="AI01"), user=self.admin, db=self.db))
        _body(update_class(cl["id"], ClassPayload(major_id=m["id"], name="智科2301", grade="2023"), user=self.admin, db=self.db))

        # 关联在读学生后禁止删除班级、专业、学院
        self.db.add(SysUser(id=10, username="stu1", real_name="张三", password_hash="x", role="STUDENT", status=1))
        self.db.add(StudentProfile(id=10, user_id=10, student_no="2023001", college_id=c["id"], major_id=m["id"], class_id=cl["id"]))
        self.db.commit()

        tree = _body(org_tree(_=self.admin, db=self.db))["data"]
        self.assertEqual(len(tree), 1)
        self.assertEqual(tree[0]["student_count"], 1)
        self.assertEqual(tree[0]["majors"][0]["classes"][0]["name"], "智科2301")

        with self.assertRaises(BusinessException):
            delete_class(cl["id"], user=self.admin, db=self.db)
        with self.assertRaises(BusinessException):
            delete_major(m["id"], user=self.admin, db=self.db)
        with self.assertRaises(BusinessException):
            delete_college(c["id"], user=self.admin, db=self.db)

        # 解除关联后依次自底向上删除成功
        sp = self.db.get(StudentProfile, 10)
        sp.class_id = None
        sp.major_id = None
        sp.college_id = None
        self.db.commit()

        _body(delete_class(cl["id"], user=self.admin, db=self.db))
        _body(delete_major(m["id"], user=self.admin, db=self.db))
        _body(delete_college(c["id"], user=self.admin, db=self.db))
        self.assertEqual(_body(org_tree(_=self.admin, db=self.db))["data"], [])


if __name__ == "__main__":
    unittest.main()
