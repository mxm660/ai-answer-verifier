"""编排/模式/预算集成测试：模型全部使用 Mock transport（假数据），不代表真实模型结果。"""

import json
import unittest

from engine.pipeline import verify
from llm.gateway import Gateway
from models import (
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LABEL_UNSUPPORTED,
    METHOD_DEGRADED,
    METHOD_MODEL,
    METHOD_RULE,
    METHOD_SPLIT_UNCERTAIN,
    MODE_MODEL,
    MODE_RULE,
    MODE_RULE_DEGRADED,
    Source,
)

from tests.helpers import (
    DUMMY_KEY,
    FUZZY_ANSWER,
    FUZZY_SOURCE_TEXT,
    FakeTransport,
    error_response,
    ok_response,
)

FIRST_THREE_FUZZY = "西湖坐落于杭州。《将进酒》的作者是李白。中国首都是北京。"


def fuzzy_sources():
    return [Source("综合资料", FUZZY_SOURCE_TEXT)]


class TestPipelineBudgetAndModes(unittest.TestCase):
    def test_mock_model_capped_at_five_calls_and_ledger_visible(self):
        tr = FakeTransport([ok_response(label="不确定", confidence=0.5, reason="片段相关但不足以确认")])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        rep = verify(FUZZY_ANSWER, fuzzy_sources(), gateway=gw)
        self.assertEqual(len(rep.results), 7)
        self.assertEqual(rep.model_calls, 5)
        self.assertEqual(rep.blocked_calls, 2)
        self.assertEqual(len(rep.ledger), 5)
        self.assertEqual(gw.attempts, 5)
        self.assertEqual(len(tr.calls), 5)
        methods = [r.method for r in rep.results]
        self.assertEqual(methods.count(METHOD_MODEL), 5)
        self.assertEqual(methods.count(METHOD_DEGRADED), 2)
        self.assertTrue(all(r.label == LABEL_UNCERTAIN for r in rep.results))
        self.assertEqual(rep.score, 50.0)
        self.assertEqual(rep.mode, MODE_RULE_DEGRADED)
        self.assertIn("降级", rep.mode_display)
        self.assertIn("上限 5 次", rep.degrade_reason)
        self.assertIn("2 条断言", rep.degrade_reason)
        self.assertEqual([e.seq for e in rep.ledger], [1, 2, 3, 4, 5])
        self.assertTrue(all(e.prompt_tokens == 11 for e in rep.ledger))
        # 结构化输出可序列化，且不含 Key
        dumped = json.dumps(rep.to_dict(), ensure_ascii=False)
        self.assertNotIn(DUMMY_KEY, dumped)

    def test_mock_model_mode_when_within_budget(self):
        tr = FakeTransport([ok_response(label="有支撑", confidence=0.8, reason="片段1直接支持")])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        rep = verify(FIRST_THREE_FUZZY, fuzzy_sources(), gateway=gw)
        self.assertEqual(len(rep.results), 3)
        self.assertTrue(all(r.method == METHOD_MODEL for r in rep.results))
        self.assertTrue(all(r.label == LABEL_SUPPORTED for r in rep.results))
        self.assertEqual(rep.mode, MODE_MODEL)
        self.assertEqual(rep.mode_display, "模型辅助模式")
        self.assertEqual(rep.model_calls, 3)
        self.assertEqual(rep.blocked_calls, 0)
        self.assertEqual(rep.degrade_reason, "")
        self.assertEqual(rep.score, 100.0)
        self.assertTrue(any("模型辅助模式" in n for n in rep.notes))

    def test_429_degrades_first_and_opens_circuit_for_rest(self):
        tr = FakeTransport([error_response(429)])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        rep = verify(FUZZY_ANSWER, fuzzy_sources(), gateway=gw)
        self.assertEqual(len(rep.results), 7)
        self.assertEqual(gw.attempts, 1)
        self.assertEqual(len(tr.calls), 1)
        self.assertEqual(rep.model_calls, 1)
        self.assertEqual(rep.blocked_calls, 6)
        self.assertEqual([e.status for e in rep.ledger], ["http_429"])
        self.assertTrue(all(r.method == METHOD_DEGRADED for r in rep.results))
        self.assertTrue(all(r.label == LABEL_UNCERTAIN for r in rep.results))
        self.assertEqual(rep.mode, MODE_RULE_DEGRADED)
        self.assertIn("429", rep.degrade_reason)
        self.assertIn("7 条断言", rep.degrade_reason)

    def test_split_uncertain_does_not_consume_model_budget(self):
        tr = FakeTransport([ok_response()])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        rep = verify(
            "北京是中国的首都，上海是中国最大的城市。",
            [Source("S", "北京是中国的首都。上海是中国最大的城市。")],
            gateway=gw,
        )
        self.assertEqual(len(rep.results), 1)
        self.assertEqual(rep.results[0].method, METHOD_SPLIT_UNCERTAIN)
        self.assertEqual(rep.results[0].label, LABEL_UNCERTAIN)
        self.assertEqual(gw.attempts, 0)
        self.assertEqual(tr.calls, [])
        self.assertEqual(rep.ledger, [])
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertTrue(any("没有需要模型判定的断言" in n for n in rep.notes))
        self.assertEqual(rep.score, 50.0)

    def test_no_key_never_calls_transport(self):
        tr = FakeTransport([ok_response()])
        gw = Gateway(api_key=None, transport=tr)
        rep = verify(FUZZY_ANSWER, fuzzy_sources(), gateway=gw)
        self.assertEqual(gw.attempts, 0)
        self.assertEqual(tr.calls, [])
        self.assertEqual(rep.ledger, [])
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertTrue(all(r.method == METHOD_RULE and r.label == LABEL_UNCERTAIN for r in rep.results))
        self.assertTrue(any("ZHIPU_API_KEY" in n for n in rep.notes))
        self.assertEqual(rep.score, 50.0)

    def test_enable_model_false_never_calls_transport(self):
        tr = FakeTransport([ok_response()])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        rep = verify(FUZZY_ANSWER, fuzzy_sources(), gateway=gw, enable_model=False)
        self.assertEqual(gw.attempts, 0)
        self.assertEqual(tr.calls, [])
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertTrue(any("显式关闭" in n for n in rep.notes))
        self.assertTrue(all(r.method == METHOD_RULE for r in rep.results))

    def test_key_present_but_no_fuzzy_claims_makes_zero_calls(self):
        tr = FakeTransport([ok_response()])
        gw = Gateway(api_key=DUMMY_KEY, transport=tr, retry_backoff=0)
        rep = verify("西湖位于浙江省杭州市。", [Source("S", "西湖位于浙江省杭州市。")], gateway=gw)
        self.assertEqual(rep.results[0].label, LABEL_SUPPORTED)
        self.assertEqual(rep.results[0].method, METHOD_RULE)
        self.assertEqual(gw.attempts, 0)
        self.assertEqual(tr.calls, [])
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertTrue(any("没有需要模型判定的断言" in n for n in rep.notes))

    def test_empty_answer_and_no_sources(self):
        rep = verify("", [Source("S", "任意内容。")], enable_model=False)
        self.assertEqual(rep.results, [])
        self.assertEqual(rep.score, 0.0)
        self.assertTrue(any("无可核查断言" in n for n in rep.notes))

        rep2 = verify("西湖位于杭州。", [], enable_model=False)
        self.assertEqual(len(rep2.results), 1)
        self.assertEqual(rep2.results[0].label, LABEL_UNSUPPORTED)
        self.assertEqual(rep2.results[0].snippets, [])
        self.assertEqual(rep2.score, 0.0)


if __name__ == "__main__":
    unittest.main()
