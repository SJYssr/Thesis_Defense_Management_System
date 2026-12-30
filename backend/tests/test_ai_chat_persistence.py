"""P2.2 测试: AI 助手多会话历史持久化、用户级越权隔离与流式落库."""
import json
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.core.exceptions import ResourceNotFoundException
from app.core.permissions import CurrentUser
from app.db.base import Base
from app.models import all as _all_models  # noqa: F401
from app.models.ai import AIConversation, AIMessage
from app.modules.ai.router import (
    ConversationCreateRequest,
    ConversationRenameRequest,
    _persist_stream_events,
    create_conversation,
    delete_conversation,
    get_conversation_messages,
    list_conversations,
    rename_conversation,
)


def _body(resp) -> dict:
    return json.loads(resp.body)


class AiChatPersistenceTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        seq = [7000]

        @event.listens_for(self.db, "before_flush")
        def _assign_ids(session, *_):
            for obj in session.new:
                if getattr(obj, "id", None) is None and isinstance(obj, (AIConversation, AIMessage)):
                    obj.id = seq[0]
                    seq[0] += 1

        self.student_a = CurrentUser(id=101, username="stu_a", real_name="甲同学", role="STUDENT", profile_id=201)
        self.student_b = CurrentUser(id=102, username="stu_b", real_name="乙同学", role="STUDENT", profile_id=202)
        self.teacher = CurrentUser(id=103, username="tea_1", real_name="王导师", role="TEACHER", profile_id=301)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_conversation_crud_and_user_isolation(self):
        created = _body(create_conversation(
            ConversationCreateRequest(title="开题资料咨询", type="QA"),
            user=self.student_a, db=self.db,
        ))
        conv_id = created["data"]["id"]
        self.assertEqual(created["data"]["title"], "开题资料咨询")
        self.assertEqual(created["data"]["message_count"], 0)

        # 学生 A 列表可见, 学生 B 不可见
        list_a = _body(list_conversations(user=self.student_a, db=self.db))["data"]
        list_b = _body(list_conversations(user=self.student_b, db=self.db))["data"]
        self.assertEqual(len(list_a), 1)
        self.assertEqual(list_a[0]["id"], conv_id)
        self.assertEqual(len(list_b), 0)

        # 越权访问他人会话必须返回 404
        with self.assertRaises(ResourceNotFoundException):
            get_conversation_messages(conv_id, user=self.student_b, db=self.db)
        with self.assertRaises(ResourceNotFoundException):
            rename_conversation(conv_id, ConversationRenameRequest(title="越权改名"), user=self.student_b, db=self.db)
        with self.assertRaises(ResourceNotFoundException):
            delete_conversation(conv_id, user=self.student_b, db=self.db)

        # 本人重命名与删除
        renamed = _body(rename_conversation(
            conv_id, ConversationRenameRequest(title="中期答辩准备"), user=self.student_a, db=self.db,
        ))
        self.assertEqual(renamed["data"]["title"], "中期答辩准备")

        _body(delete_conversation(conv_id, user=self.student_a, db=self.db))
        self.assertEqual(len(_body(list_conversations(user=self.student_a, db=self.db))["data"]), 0)

    def test_stream_persistence_saves_user_and_assistant_metadata(self):
        fake_events = [
            {"event": "meta", "data": {"specialist_label": "教务态势专家", "sources": [{"doc": "guide.md"}]}},
            {"event": "step", "data": {"index": 1, "kind": "act", "tool": "get_guidance_records", "thought": "查询指导记录", "elapsed_ms": 18}},
            {"event": "delta", "data": "第一段回答。"},
            {"event": "delta", "data": {"content": "第二段回答。"}},
            {"event": "citations", "data": {"sources": [{"index": 3, "document_name": "毕业设计规范.pdf", "quotes": ["规范原文"]}], "faithfulness": "verified", "checked": True, "regenerated": False, "invalid": []}},
            {"event": "done", "data": {"degraded": False}},
        ]

        emitted = list(_persist_stream_events(
            self.db,
            self.teacher,
            "帮我查看本学期指导记录完成情况",
            conversation_id=None,
            persist=True,
            conv_type="SUPER_AGENT",
            events_iter=iter(fake_events),
        ))
        self.assertTrue(emitted[0].startswith("event: conversation\n"))
        conv_payload = json.loads(emitted[0].split("data: ", 1)[1].strip())
        conv_id = conv_payload["id"]

        # 拉取历史消息验证完整落库
        detail = _body(get_conversation_messages(conv_id, user=self.teacher, db=self.db))["data"]
        self.assertEqual(detail["conversation"]["message_count"], 2)
        msgs = detail["messages"]
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        self.assertEqual(msgs[0]["content"], "帮我查看本学期指导记录完成情况")
        self.assertEqual(msgs[1]["content"], "第一段回答。第二段回答。")
        self.assertEqual(msgs[1]["specialist_label"], "教务态势专家")
        self.assertEqual(len(msgs[1]["steps"]), 1)
        self.assertEqual(msgs[1]["steps"][0]["tool"], "get_guidance_records")
        self.assertTrue(msgs[1]["citations"]["checked"])
        self.assertEqual(msgs[1]["citations"]["faithfulness"], "verified")
        self.assertEqual(msgs[1]["sources"], msgs[1]["citations"]["sources"])
        self.assertEqual(msgs[1]["sources"][0]["quotes"], ["规范原文"])
        self.assertFalse(msgs[1]["degraded"])

        # 继续在同一会话追问一轮
        list(_persist_stream_events(
            self.db,
            self.teacher,
            "有哪些同学需要重点提醒？",
            conversation_id=conv_id,
            persist=True,
            conv_type="SUPER_AGENT",
            events_iter=iter([
                {"event": "delta", "data": "建议优先提醒未满两次指导记录的同学。"},
                {"event": "done", "data": {"degraded": True}},
            ]),
        ))
        detail2 = _body(get_conversation_messages(conv_id, user=self.teacher, db=self.db))["data"]
        self.assertEqual(len(detail2["messages"]), 4)
        self.assertTrue(detail2["messages"][3]["degraded"])

        # 删除会话后消息表应同步清空
        delete_conversation(conv_id, user=self.teacher, db=self.db)
        remaining = self.db.execute(select(AIMessage).where(AIMessage.conversation_id == conv_id)).scalars().all()
        self.assertEqual(len(remaining), 0)


if __name__ == "__main__":
    unittest.main()
