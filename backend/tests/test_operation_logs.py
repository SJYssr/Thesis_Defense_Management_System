"""Operation-log listing filters must not leak unrelated records."""
import json
import unittest
from datetime import date, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIUsageLog
from app.models.system import OperationLog
from app.models.user import SysUser
from app.modules.audit.router import list_ai_usage_logs, list_operation_logs


class OperationLogListTest(unittest.TestCase):
    def test_filters_and_pagination(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add(SysUser(id=1, username="admin", real_name="管理员甲", role="ADMIN", password_hash="x"))
            db.add_all([
                OperationLog(id=1, user_id=1, module="DEFENSE", action="PUBLISH_RESULT", detail="发布成绩",
                             created_at=datetime(2026, 9, 30, 10)),
                OperationLog(id=2, user_id=1, module="ARCHIVE", action="CREATE_PACKAGE", detail="归档文件",
                             created_at=datetime(2026, 9, 30, 11)),
            ])
            db.commit()
            response = list_operation_logs(
                page=1, page_size=20, module="DEFENSE", action=None, keyword="管理员甲",
                from_date=None, to_date=None, db=db, _=None,
            )
            data = json.loads(response.body)["data"]
            self.assertEqual(data["total"], 1)
            self.assertEqual(data["items"][0]["action"], "PUBLISH_RESULT")
            self.assertEqual(data["items"][0]["real_name"], "管理员甲")
        engine.dispose()

    def test_result_and_action_label_before_pagination(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for index, result in enumerate(["FAIL", "FAIL", "SUCCESS", None, ""], 1):
                db.add(OperationLog(id=index, module="ARCHIVE", action="CREATE_PACKAGE", result=result))
            db.add(OperationLog(id=6, module="ARCHIVE", action="RETURN_PACKAGE", result="FAIL"))
            db.commit()

            def records(result):
                return json.loads(list_operation_logs(page=2, page_size=1, keyword="创建归档包",
                                                       result=result, db=db, _=None).body)["data"]

            data = records("FAIL")
            self.assertEqual((data["total"], data["items"][0]["id"]), (2, 1))
            self.assertEqual(data["module_labels"]["ARCHIVE"], "成果归档")
            self.assertEqual(records("UNKNOWN")["total"], 2)
            self.assertEqual(records("UNKNOWN")["items"][0]["result"], "UNKNOWN")

    def test_ai_usage_aggregates_include_all_filtered_pages(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for index, scene in enumerate(["FOLLOW_UP", "FOLLOW_UP", "QA", "DASHBOARD_BRIEF", "WF_STAGE_REVIEW_ASSIST"], 1):
                db.add(AIUsageLog(id=index, scene=scene, input_tokens=4, output_tokens=3, latency_ms=index * 100,
                                  created_at=datetime(2026, 10, 1, 23, 59, 59)))
            db.commit()
            data = json.loads(list_ai_usage_logs(page=2, page_size=1, scene="FOLLOW_UP", db=db, _=None,
                                                 from_date=date(2026, 10, 1), to_date=date(2026, 10, 1)).body)["data"]
            self.assertEqual(data["scene_labels"]["FOLLOW_UP"], "动态追问")
            self.assertEqual((data["total"], data["list"][0]["id"]), (2, 1))
            self.assertEqual(data["summary"]["input_tokens"], 8)
            self.assertEqual(data["summary"]["avg_latency_ms"], 150)
            for keyword, scene in [("简报", "DASHBOARD_BRIEF"), ("评阅", "WF_STAGE_REVIEW_ASSIST")]:
                data = json.loads(list_ai_usage_logs(page=1, page_size=10, keyword=keyword, db=db, _=None).body)["data"]
                self.assertEqual(data["total"], 1)
                self.assertEqual(data["list"][0]["scene"], scene)
                self.assertIn(keyword, data["scene_labels"][scene])
                self.assertEqual(data["summary"]["calls"], 1)
