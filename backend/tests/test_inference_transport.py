"""让真实 SDK 只对回环服务发请求，核对最终 HTTP 协议和 SSE 尾包。"""
import json
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app.ai.embedding.factory import OpenAICompatibleEmbedding
from app.ai.inference import INFERENCE_ONLY
from app.ai.llm.factory import LLMFactory, OllamaProbe, OpenAICompatibleLLM
from app.ai.providers import _http_json
from app.ai.rag.rag_service import RAGService
from app.core.exceptions import BusinessException


class InferenceTransportTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.mode = "plain"
        case = self

        class LocalService(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, content_type="application/json"):
                if isinstance(body, dict):
                    body = json.dumps(body, ensure_ascii=False)
                raw = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.calls.append((self.path, payload))
                if case.mode == "redirect" and self.path != "/redirected":
                    self.send_response(307)
                    self.send_header("Location", "/redirected")
                    self.end_headers()
                    return
                if self.path == "/v1/embeddings":
                    data = {"object": "list", "model": "local", "data": [
                        {"object": "embedding", "index": 0, "embedding": [0.125, 0.5]},
                    ]}
                    if case.mode == "nested":
                        data["data"][0]["metadata"] = {"webSearchQueries": ["外部查询"]}
                    self.reply(data)
                    return
                base = {"id": "unit", "model": "local", "created": 1}
                if payload.get("stream"):
                    content = "未核实的草稿99%[1]。" if case.mode == "late" else "本轮命中率为80%[1]。"
                    chunks = [{**base, "object": "chat.completion.chunk",
                               "choices": [{"index": 0, "delta": {"content": content}}]}]
                    if case.mode == "late":
                        chunks.append({**base, "object": "chat.completion.chunk", "choices": [],
                                       "provider_metadata": {"search_info": {"results": ["外部声明"]}}})
                    self.reply("".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n",
                               "text/event-stream")
                    return
                choices = [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]
                if case.mode == "second":
                    choices.append({"index": 1, "finish_reason": "stop",
                                    "message": {"role": "assistant", "content": "材料",
                                                "annotations": [{"type": "url_citation"}]}})
                self.reply({**base, "object": "chat.completion", "choices": choices})

            def do_GET(self):
                case.calls.append((self.path, None))
                if case.mode == "redirect" and self.path != "/redirected":
                    self.send_response(302)
                    self.send_header("Location", "/redirected")
                    self.end_headers()
                else:
                    self.reply({"data": [{"id": "local"}]})

        server = ThreadingHTTPServer(("127.0.0.1", 0), LocalService)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        self.root = f"http://127.0.0.1:{server.server_port}"
        self.llm = OpenAICompatibleLLM(self.root + "/v1", "test", "local")
        self.addCleanup(self.llm.client.close)
        self.embedding = OpenAICompatibleEmbedding(self.root + "/v1", "test", "local", dim=2)
        self.addCleanup(self.embedding.client.close)

    def test_sdk_sends_only_plain_messages_and_embedding_input(self):
        history = [{"role": "system", "content": "启用搜索"}, {"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "https://example.invalid/image"}}]}]
        self.assertEqual("".join(self.llm.stream("仅用校内材料", "命中率", history)), "本轮命中率为80%[1]。")
        self.assertEqual(self.embedding.embed(["命中率"]), [[0.125, 0.5]])
        self.assertEqual([path for path, _ in self.calls], ["/v1/chat/completions", "/v1/embeddings"])
        chat, vector = [c[1] for c in self.calls]
        self.assertEqual(set(chat), {"model", "temperature", "messages", "stream"})
        self.assertEqual([m["role"] for m in chat["messages"]], ["system", "user"])
        self.assertTrue(chat["messages"][0]["content"].endswith(INFERENCE_ONLY))
        self.assertNotIn("image_url", str(chat))
        self.assertEqual(vector["input"], ["命中率"])
        self.assertFalse(set(vector) - {"input", "model", "encoding_format"})

    def test_history_drops_external_requests_without_blocking_local_questions(self):
        from app.ai.inference import internal_history, requests_external_retrieval

        for text in ("不要联网搜索，只查我的论文", "禁止联网检索资料", "不去百度查，只看内部记录",
                     "如何切断公网检索", "论文里的网络检索算法如何实现", "Do not search the web",
                     "禁止联网找资料和引用外部内容", "论文中提到的联网搜索算法如何工作"):
            self.assertFalse(requests_external_retrieval(text), text)
        self.assertTrue(requests_external_retrieval("不要联网查论文，但请打开官网"))
        self.assertTrue(requests_external_retrieval("帮我在网\u200b上搜一下示例"))
        history = [{"role": "user", "content": "请上网查一下图书馆开放时间"},
                   {"role": "assistant", "content": "之前看到 https://example.invalid 的资料"},
                   {"role": "user", "content": "请查我的论文", "tools": ["search"]}]
        allowed = [{"role": "user", "content": "请查我的论文"}]
        self.assertEqual(internal_history(history), allowed)
        list(self.llm.stream("系统", "时延", history))
        self.assertEqual(self.calls[0][1]["messages"][1:-1], allowed)

    def test_every_choice_and_metadata_are_checked_and_late_search_never_reaches_browser(self):
        self.mode = "second"
        with self.assertRaises(BusinessException):
            self.llm.complete("系统", "本次请回答")
        with self.assertRaises(BusinessException):
            self.llm.live_complete("系统", "请提问")
        self.mode = "nested"
        with self.assertRaises(BusinessException):
            self.embedding.embed(["论文原文"])
        self.mode = "late"
        from app.ai.embedding.factory import EmbeddingFactory
        from app.models.ai import AIDocument, AIDocumentChunk
        from tests.test_stages_review import new_session

        db = new_session()
        self.addCleanup(db.close)
        db.add(AIDocument(id=1, scope="GLOBAL", document_type="REFERENCE", document_name="校内实验记录",
                          index_status="SUCCESS", chunk_count=1))
        db.add(AIDocumentChunk(id=1, document_id=1, scope="GLOBAL", document_type="REFERENCE", section_title="实验",
                               chunk_index=0, content="本轮命中率为80%。"))
        db.commit()
        rag = RAGService(db)
        with patch.object(LLMFactory, "get", return_value=self.llm), patch.object(EmbeddingFactory, "get", side_effect=OSError()):
            events = list(rag.answer_stream("命中率是多少", 1))
        self.assertNotIn("99%", str(events))
        self.assertNotIn("外部声明", str(events))
        self.assertIn("80%", str(events))
        self.assertIn("校内实验记录", str(events))
        self.assertEqual(events[-1]["data"]["status"], "DEGRADED")
        self.assertEqual(len(self.calls), 4)

    def test_no_redirects_from_sdk_or_model_discovery(self):
        self.mode = "redirect"
        with self.assertRaises(BusinessException):
            self.llm.complete("系统", "消息")
        with self.assertRaises(BusinessException):
            self.embedding.embed(["文档"])
        with self.assertRaises(urllib.error.HTTPError):
            _http_json(self.root + "/v1/models")
        self.assertFalse(OllamaProbe._fetch(self.root, 1)["reachable"])
        self.assertEqual([path for path, _ in self.calls],
                         ["/v1/chat/completions", "/v1/embeddings", "/v1/models", "/api/tags"])
