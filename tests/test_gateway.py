"""Gateway 测试：全部使用 Mock transport（假数据），不代表真实模型结果。"""

import json
import os
import unittest
from unittest.mock import patch

from config import API_KEY_ENV
from llm.gateway import Gateway, TransportError, TransportResponse
from models import Snippet

from tests.helpers import DUMMY_KEY, FakeTransport, MOCK_NOTE, error_response, ok_response  # noqa: F401

SNIP = [Snippet(source_index=0, source_title="测试", source_url="", text="测试片段", start=0, end=4)]


class TestGatewayNoKey(unittest.TestCase):
    def test_no_key_makes_no_request(self):
        tr = FakeTransport([ok_response()])
        gw = Gateway(api_key=None, transport=tr)
        self.assertFalse(gw.configured)
        j = gw.judge("测试断言", SNIP)
        self.assertFalse(j.ok)
        self.assertEqual(j.error_kind, "no_key")
        self.assertEqual(gw.attempts, 0)
        self.assertEqual(tr.calls, [])
        self.assertEqual(gw.ledger, [])

    def test_from_env_reads_only_env_var(self):
        with patch.dict(os.environ, {API_KEY_ENV: ""}, clear=False):
            gw = Gateway.from_env()
            self.assertFalse(gw.configured)
        with patch.dict(os.environ, {API_KEY_ENV: DUMMY_KEY}, clear=False):
            gw = Gateway.from_env()
            self.assertTrue(gw.configured)
            self.assertNotIn(DUMMY_KEY, repr(gw))


class TestGatewayBudget(unittest.TestCase):
    def test_budget_counts_http_attempts_and_caps_at_five(self):
        tr = FakeTransport([ok_response(label="不确定", confidence=0.5, reason="片段不足以确认")])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        outcomes = [gw.judge("断言", SNIP) for _ in range(7)]
        self.assertEqual([o.ok for o in outcomes], [True] * 5 + [False, False])
        self.assertEqual(outcomes[5].error_kind, "budget_exhausted")
        self.assertEqual(outcomes[6].error_kind, "budget_exhausted")
        self.assertEqual(gw.attempts, 5)
        self.assertEqual(gw.blocked_calls, 2)
        self.assertEqual(len(tr.calls), 5)
        self.assertEqual(len(gw.ledger), 5)
        self.assertEqual([e.seq for e in gw.ledger], [1, 2, 3, 4, 5])
        self.assertTrue(all(e.status == "ok" and e.http_status == 200 for e in gw.ledger))
        self.assertEqual(gw.ledger[0].prompt_tokens, 11)
        self.assertEqual(gw.ledger[0].completion_tokens, 7)
        self.assertEqual(gw.ledger[0].total_tokens, 18)

    def test_success_parses_label_confidence_reason(self):
        tr = FakeTransport([ok_response(label="矛盾", confidence=0.66, reason="数字不同")])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        j = gw.judge("断言", SNIP)
        self.assertTrue(j.ok)
        self.assertEqual(j.label, "矛盾")
        self.assertAlmostEqual(j.confidence, 0.66)
        self.assertEqual(j.reason, "数字不同")
        # 请求体固定参数与结构
        payload = tr.calls[0]["payload"]
        self.assertEqual(payload["temperature"], 0.01)
        self.assertEqual(payload["top_p"], 0.7)
        self.assertEqual(payload["model"], "glm-4-flash")
        self.assertFalse(payload["stream"])
        self.assertEqual(tr.calls[0]["headers"]["Authorization"], f"Bearer {DUMMY_KEY}")


class TestGatewayDegrade(unittest.TestCase):
    def test_429_records_no_retry_and_trips_circuit(self):
        tr = FakeTransport([error_response(429)])
        slept = []
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, sleep_fn=slept.append, retry_backoff=0.5)
        j1 = gw.judge("断言", SNIP)
        self.assertFalse(j1.ok)
        self.assertEqual(j1.error_kind, "rate_limited")
        self.assertEqual(gw.attempts, 1)
        self.assertEqual(len(gw.ledger), 1)
        self.assertEqual(gw.ledger[0].status, "http_429")
        self.assertEqual(gw.ledger[0].http_status, 429)
        self.assertEqual(slept, [])
        j2 = gw.judge("断言2", SNIP)
        self.assertEqual(j2.error_kind, "circuit_open")
        self.assertEqual(gw.attempts, 1)
        self.assertEqual(len(tr.calls), 1)
        self.assertEqual(gw.blocked_calls, 1)

    def test_5xx_retries_once_and_retry_counts_budget(self):
        tr = FakeTransport([error_response(500), ok_response(label="有支撑", confidence=0.8, reason="ok")])
        slept = []
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, sleep_fn=slept.append, retry_backoff=0.25)
        j = gw.judge("断言", SNIP)
        self.assertTrue(j.ok)
        self.assertEqual(gw.attempts, 2)
        self.assertEqual(len(gw.ledger), 2)
        self.assertEqual([e.status for e in gw.ledger], ["http_500", "ok"])
        self.assertEqual([e.attempt for e in gw.ledger], [1, 2])
        self.assertEqual([e.seq for e in gw.ledger], [1, 2])
        self.assertEqual(slept, [0.25])

    def test_5xx_exhausts_one_retry_then_fails(self):
        tr = FakeTransport([error_response(503)])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        j = gw.judge("断言", SNIP)
        self.assertFalse(j.ok)
        self.assertEqual(j.error_kind, "http_5xx")
        self.assertEqual(gw.attempts, 2)
        self.assertEqual([e.status for e in gw.ledger], ["http_503", "http_503"])

    def test_retry_blocked_by_budget_limit(self):
        tr = FakeTransport([error_response(500)])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0, budget=1)
        j = gw.judge("断言", SNIP)
        self.assertFalse(j.ok)
        self.assertEqual(j.error_kind, "http_5xx")
        self.assertEqual(gw.attempts, 1)
        self.assertEqual(len(tr.calls), 1)

    def test_timeout_retries_once(self):
        tr = FakeTransport([TransportError("timeout", "请求超时")])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        j = gw.judge("断言", SNIP)
        self.assertFalse(j.ok)
        self.assertEqual(j.error_kind, "timeout")
        self.assertEqual(gw.attempts, 2)
        self.assertEqual([e.status for e in gw.ledger], ["timeout", "timeout"])

    def test_401_trips_circuit_without_retry(self):
        tr = FakeTransport([error_response(401)])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        j1 = gw.judge("断言", SNIP)
        self.assertEqual(j1.error_kind, "auth_error")
        self.assertEqual(gw.attempts, 1)
        j2 = gw.judge("断言", SNIP)
        self.assertEqual(j2.error_kind, "circuit_open")
        self.assertEqual(gw.attempts, 1)
        self.assertEqual(gw.blocked_calls, 1)

    def test_400_no_retry(self):
        tr = FakeTransport([error_response(400)])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        j = gw.judge("断言", SNIP)
        self.assertFalse(j.ok)
        self.assertEqual(j.error_kind, "http_4xx")
        self.assertEqual(gw.attempts, 1)


class TestGatewayResponseValidation(unittest.TestCase):
    def test_invalid_responses_are_labeled_and_not_retried(self):
        bad_contents = [
            "完全不是 JSON",
            json.dumps({"label": "无支撑", "confidence": 0.5, "reason": "不允许的标签"}, ensure_ascii=False),
            json.dumps({"label": "有支撑", "reason": "缺 confidence"}, ensure_ascii=False),
            json.dumps({"label": "有支撑", "confidence": 1.5, "reason": "越界"}, ensure_ascii=False),
            json.dumps({"label": "有支撑", "confidence": 0.5, "reason": "  "}, ensure_ascii=False),
            json.dumps({"label": "随便", "confidence": 0.5, "reason": "乱写"}, ensure_ascii=False),
        ]
        for content in bad_contents:
            with self.subTest(content=content[:30]):
                tr = FakeTransport([ok_response(content_override=content)])
                gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0, max_retries_per_claim=1)
                j = gw.judge("断言", SNIP)
                self.assertFalse(j.ok)
                self.assertEqual(j.error_kind, "invalid_response")
                self.assertEqual(gw.attempts, 1)
                self.assertEqual(gw.ledger[0].status, "invalid_response")

    def test_fenced_json_is_accepted(self):
        content = "```json\n" + json.dumps({
            "label": "不确定", "confidence": 0.4, "reason": "片段不足",
        }, ensure_ascii=False) + "\n```"
        tr = FakeTransport([ok_response(content_override=content)])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        j = gw.judge("断言", SNIP)
        self.assertTrue(j.ok)
        self.assertEqual(j.label, "不确定")


class TestGatewayNoLeak(unittest.TestCase):
    def test_key_never_in_ledger_repr_or_error(self):
        class RaisingTransport:
            def __call__(self, url, headers, payload, timeout):
                raise RuntimeError(f"模拟异常，夹带 {DUMMY_KEY}")

        gw = Gateway(api_key=DUMMY_KEY, transport=RaisingTransport(), retry_backoff=0, max_retries_per_claim=0)
        j = gw.judge("断言", SNIP)
        self.assertFalse(j.ok)
        self.assertNotIn(DUMMY_KEY, repr(gw))
        self.assertNotIn(DUMMY_KEY, j.error)
        dumped = json.dumps([e.to_dict() for e in gw.ledger], ensure_ascii=False)
        self.assertNotIn(DUMMY_KEY, dumped)
        self.assertEqual(gw.ledger[0].status, "network_error")
        self.assertNotIn(DUMMY_KEY, gw.ledger[0].detail)

    def test_ledger_fields_have_no_request_headers(self):
        tr = FakeTransport([ok_response()])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        gw.judge("断言", SNIP)
        keys = set(gw.ledger[0].to_dict().keys())
        self.assertNotIn("headers", keys)
        self.assertNotIn("api_key", keys)
        self.assertNotIn("authorization", {k.lower() for k in keys})


if __name__ == "__main__":
    unittest.main()
