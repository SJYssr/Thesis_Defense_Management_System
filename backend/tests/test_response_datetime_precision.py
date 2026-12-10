"""全局响应时间精度单测: 确保所有 API 返回的时间最小精度为秒，绝不透出微秒."""
from datetime import datetime
import json
import unittest

from app.core.response import ResponseUtil, strip_datetime_microseconds


class ResponseDatetimePrecisionTest(unittest.TestCase):
    def test_strip_datetime_microseconds_handles_nested_payloads(self):
        payload = {
            "created_at": "2026-12-02T13:56:51.998149",
            "space_ts": "2026-12-02 13:56:51.123456",
            "tz_ts": "2026-12-02T13:56:51.654321+08:00",
            "utc_ts": "2026-12-02T13:56:51.000123Z",
            "dt_obj": datetime(2026, 12, 2, 13, 56, 51, 998149),
            "already_sec": "2026-12-02T13:56:51",
            "date_only": "2026-12-02",
            "plain_text": "版本 v1.2.3 耗时 12.345s",
            "items": [
                {"last_probe_at": "2026-12-10T09:20:00.888888", "score": 92.5},
            ],
        }
        cleaned = strip_datetime_microseconds(payload)
        self.assertEqual(cleaned["created_at"], "2026-12-02T13:56:51")
        self.assertEqual(cleaned["space_ts"], "2026-12-02 13:56:51")
        self.assertEqual(cleaned["tz_ts"], "2026-12-02T13:56:51+08:00")
        self.assertEqual(cleaned["utc_ts"], "2026-12-02T13:56:51Z")
        self.assertEqual(cleaned["dt_obj"], "2026-12-02T13:56:51")
        self.assertEqual(cleaned["already_sec"], "2026-12-02T13:56:51")
        self.assertEqual(cleaned["date_only"], "2026-12-02")
        self.assertEqual(cleaned["plain_text"], "版本 v1.2.3 耗时 12.345s")
        self.assertEqual(cleaned["items"][0]["last_probe_at"], "2026-12-10T09:20:00")
        self.assertEqual(cleaned["items"][0]["score"], 92.5)

    def test_response_util_page_strips_microseconds(self):
        resp = ResponseUtil.page(
            [{"id": 1, "created_at": "2026-12-02T13:56:51.998149"}],
            total=1,
            page=1,
            page_size=20,
        )
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["data"]["items"][0]["created_at"], "2026-12-02T13:56:51")


if __name__ == "__main__":
    unittest.main()
