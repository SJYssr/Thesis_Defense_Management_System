"""备份校验必须比较独立副本，且读取序列不能推进其下一次取号。"""
import io
import os
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import text

import verify_restore
from tests.postgres_support import postgres_schema


class RestoreInputsTest(unittest.TestCase):
    def test_invalid_inputs_are_rejected_before_connecting(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        source = root / "source"
        restored = root / "restored"
        source.mkdir()
        restored.mkdir()
        alias = root / "alias"
        alias.symlink_to(source, target_is_directory=True)
        child = source / "child"
        child.mkdir()
        source_db = verify_restore.settings.postgres_db
        other_db = source_db + "_restored"
        cases = [
            (source_db, source, restored),
            ("", source, restored),
            (other_db, source, source),
            (other_db, source, alias),
            (other_db, source, child),
            (other_db, root / "missing", restored),
            (other_db, source, root / "missing"),
        ]
        for database, original, copy in cases:
            with self.subTest(database=database, original=original, copy=copy):
                args = ["verify_restore", "--restored-db", database, "--source-uploads", str(original),
                        "--restored-uploads", str(copy)]
                with patch.object(sys, "argv", args), patch.object(verify_restore, "create_engine") as connect, \
                        redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    verify_restore.main()
                self.assertEqual(error.exception.code, 2)
                connect.assert_not_called()


@unittest.skipUnless(os.getenv("TEST_POSTGRES_URL"), "需要隔离的 PostgreSQL 测试库")
class RestoreSequenceTest(unittest.TestCase):
    def test_value_called_flag_and_settings_are_checked_without_consuming_a_number(self):
        with postgres_schema() as engine:
            with engine.begin() as con:
                con.execute(text('CREATE SEQUENCE "Restored seq" START 7 INCREMENT 3'))
            before = verify_restore.sequence_states(engine)
            self.assertEqual((before["Restored seq"]["last_value"], before["Restored seq"]["is_called"]), (7, False))
            self.assertEqual(before, verify_restore.sequence_states(engine))
            with engine.begin() as con:
                con.execute(text("""SELECT setval('"Restored seq"', 7, true)"""))
            later = verify_restore.sequence_states(engine)["Restored seq"]
            self.assertTrue(later["is_called"])
            self.assertEqual(later["last_value"], 7)
            self.assertNotEqual(later, before["Restored seq"])
            with engine.begin() as con:
                con.execute(text('ALTER SEQUENCE "Restored seq" INCREMENT 4'))
            self.assertEqual(verify_restore.sequence_states(engine)["Restored seq"]["increment_by"], 4)
