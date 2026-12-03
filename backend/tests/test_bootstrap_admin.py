"""生产初始化只创建首位管理员，演示 seed 不得接触生产库。"""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from unittest.mock import patch

from postgres_support import postgres_schema
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

import bootstrap_admin
import seed
from app.core.config import Settings
from app.core.security import verify_password
from app.models.user import AdminProfile, SysUser
from app.modules.user.router import UserCreateRequest


class DeploymentGuardTest(unittest.TestCase):
    def test_production_seed_exits_before_schema_or_data_operations(self):
        with patch.object(seed, "_ensure_schema") as migrate, patch.object(seed, "SessionLocal") as sessions:
            for env in ("prod", " Production "):
                with patch.object(seed.settings, "app_env", env):
                    for force in (False, True):
                        with self.subTest(env=env, force=force), self.assertRaisesRegex(SystemExit, "生产环境"):
                            seed.seed(force)
            migrate.assert_not_called()
            sessions.assert_not_called()

    def test_old_public_production_key_is_rejected(self):
        with self.assertRaises(ValidationError):
            Settings(secret_key="change-me-to-a-long-random-string", app_env="prod", ai_test_mode="")

    def test_invalid_password_is_not_in_the_cli_error(self):
        password = "notanumber"
        with patch.object(bootstrap_admin, "SessionLocal"), patch.object(bootstrap_admin, "has_admin", return_value=False), \
                patch("sys.stdin.isatty", return_value=True), patch("builtins.input", side_effect=["operator", "管理员"]), \
                patch.object(bootstrap_admin, "getpass", return_value=password), self.assertRaises(SystemExit) as caught:
            bootstrap_admin.main()
        self.assertIn("字母和数字", str(caught.exception))
        self.assertNotIn(password, str(caught.exception))


@unittest.skipUnless(os.getenv("TEST_POSTGRES_URL"), "需要隔离的 PostgreSQL 测试库")
class FirstAdminTest(unittest.TestCase):
    def test_first_admin_respects_existing_accounts_and_concurrent_initialization(self):
        with postgres_schema() as engine:
            factory = sessionmaker(engine)
            def account(name):
                return UserCreateRequest(username=name, password="first-admin-123", role="ADMIN", real_name="运维人员")

            with factory.begin() as db:
                db.add(SysUser(username="taken", password_hash="original", real_name="已有用户", role="STUDENT"))
            with self.assertRaisesRegex(ValueError, "登录名已被使用"), factory.begin() as db:
                bootstrap_admin.create_first_admin(db, account("TAKEN"))

            barrier = Barrier(2)
            def initialize(name):
                with factory.begin() as db:
                    barrier.wait(timeout=10)
                    return bootstrap_admin.create_first_admin(db, account(name))

            with ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(pool.map(initialize, ["admin-one", "admin-two"]), [True, False])

            with factory.begin() as db:
                admin = db.scalar(select(SysUser).where(SysUser.role == "ADMIN"))
                self.assertTrue(verify_password("first-admin-123", admin.password_hash))
                self.assertFalse(admin.must_change_password)
                self.assertEqual(db.scalar(select(AdminProfile.user_id)), admin.id)
                admin.status = 0
                admin.deleted_at = datetime.now()
                original_hash = admin.password_hash
            with factory.begin() as db:
                self.assertFalse(bootstrap_admin.create_first_admin(db, account("replacement")))
                self.assertEqual(db.scalar(select(func.count(SysUser.id))), 2)
                self.assertEqual(db.scalar(select(SysUser.password_hash).where(SysUser.role == "ADMIN")), original_hash)
                self.assertEqual(db.scalar(select(SysUser.password_hash).where(SysUser.username == "taken")), "original")
