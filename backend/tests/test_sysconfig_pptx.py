"""系统配置单测(roadmap 八十五章)."""
import json
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.business import GraduationSchedule
from app.modules.sysconfig.router import public_config
from app.shared.sysconfig import SystemConfigError, _load_from_db, update_configs


class SysConfigTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_defaults_without_rows(self):
        values = _load_from_db(self.db)
        self.assertEqual(values["system_name"], "毕业设计管理系统")
        self.assertEqual(values["ai_defense_enabled"], "true")

    def test_login_only_exposes_active_year_and_public_fields(self):
        self.db.add_all([
            GraduationSchedule(id=1, academic_year="2031-2032", is_active=1),
            GraduationSchedule(id=2, academic_year="2032-2033", is_active=0),
        ])
        self.db.commit()
        data = json.loads(public_config(self.db).body)["data"]
        self.assertEqual(data["academic_year"], "2031-2032")
        self.assertEqual(set(data), {"school_name", "system_name", "academic_year", "ai_defense_enabled"})

    def test_update_and_persist(self):
        values = update_configs(self.db, {"system_name": "新名称", "ai_defense_enabled": "false"}, updater_id=1)
        self.assertEqual(values["system_name"], "新名称")
        # 独立会话读取验证已持久化
        with Session(self.engine) as other:
            self.assertEqual(_load_from_db(other)["ai_defense_enabled"], "false")

    def test_validation(self):
        with self.assertRaises(SystemConfigError):
            update_configs(self.db, {"unknown_key": "x"}, updater_id=1)
        with self.assertRaises(SystemConfigError):
            update_configs(self.db, {"ai_defense_enabled": "yes"}, updater_id=1)
        with self.assertRaises(SystemConfigError):
            update_configs(self.db, {"ai_rate_limit_per_minute": "0"}, updater_id=1)
        with self.assertRaises(SystemConfigError):
            update_configs(self.db, {"max_upload_size_mb": "abc"}, updater_id=1)

    def test_system_name_cannot_be_blank(self):
        """系统名称是侧栏/登录页/浏览器标题的唯一来源, 存空串等于把界面清空."""
        for blank in ("", "   ", "\t\n"):
            with self.assertRaises(SystemConfigError):
                update_configs(self.db, {"system_name": blank}, updater_id=1)
        self.assertEqual(_load_from_db(self.db)["system_name"], "毕业设计管理系统",
                         "被拒绝的空值不能落库")

    def test_system_name_is_trimmed_and_others_may_stay_empty(self):
        values = update_configs(self.db, {"system_name": "  智慧教务  ", "school_name": ""}, updater_id=1)
        self.assertEqual(values["system_name"], "智慧教务", "首尾空白应被裁掉, 否则标题带空位")
        self.assertEqual(values["school_name"], "", "学校名称允许留空, 不该被必填规则误伤")


if __name__ == "__main__":
    unittest.main()
