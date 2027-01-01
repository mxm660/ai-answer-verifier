"""批 4：SDK 公共 API 门面测试。

说明：本文件全部使用 enable_model=False 或无模糊断言输入，
不发起任何真实模型请求；未做 Mock 模型路径以外的真实调用。
"""

import json
import os
import unittest

from ai_answer_verifier import (
    ALL_LABELS,
    LABEL_SUPPORTED,
    LABEL_UNSUPPORTED,
    MAX_MODEL_CALLS_LIMIT,
    Source,
    VerifyReport,
    verify,
)
from models import MODE_RULE


class TestSourcesCoercion(unittest.TestCase):
    def test_string_sources(self):
        rep = verify("西湖位于浙江省杭州市。", ["西湖位于浙江省杭州市。"], enable_model=False)
        self.assertEqual(len(rep.sources), 1)
        self.assertEqual(rep.sources[0].title, "")
        self.assertEqual(rep.sources[0].content, "西湖位于浙江省杭州市。")

    def test_structured_dict_sources(self):
        rep = verify(
            "西湖位于浙江省杭州市。",
            [{"title": "西湖简介", "content": "西湖位于浙江省杭州市。", "url": "https://example.com/xi"}],
            enable_model=False,
        )
        self.assertEqual(rep.sources[0].title, "西湖简介")
        self.assertEqual(rep.sources[0].url, "https://example.com/xi")

    def test_mixed_sources(self):
        rep = verify(
            "西湖位于浙江省杭州市。",
            ["西湖位于浙江省杭州市。", {"title": "T", "content": "杭州是浙江省省会。"}],
            enable_model=False,
        )
        self.assertEqual(len(rep.sources), 2)

    def test_source_objects_pass_through(self):
        rep = verify("西湖位于浙江省杭州市。", [Source(title="T", content="西湖位于浙江省杭州市。")], enable_model=False)
        self.assertEqual(rep.sources[0].title, "T")

    def test_empty_sources_is_allowed(self):
        rep = verify("西湖位于浙江省杭州市。", [], enable_model=False)
        self.assertEqual(rep.results[0].label, LABEL_UNSUPPORTED)
        self.assertEqual(rep.score, 0.0)


class TestInputValidation(unittest.TestCase):
    def test_answer_must_be_str(self):
        for bad in (None, 123, 4.5, ["a"]):
            with self.assertRaises(TypeError):
                verify(bad, [])

    def test_sources_must_be_sequence(self):
        with self.assertRaises(TypeError):
            verify("abc", "single string")
        with self.assertRaises(TypeError):
            verify("abc", {"content": "x"})
        with self.assertRaises(TypeError):
            verify("abc", None)

    def test_source_element_types(self):
        with self.assertRaises(TypeError):
            verify("abc", [123])
        with self.assertRaises(ValueError):
            verify("abc", [""])
        with self.assertRaises(ValueError):
            verify("abc", [{"title": "t"}])


class TestMaxModelCallsClamp(unittest.TestCase):
    """硬约束：单次核查模型 HTTP 尝试 ≤5。门面必须钳制，不放大预算。"""

    def test_above_limit_is_clamped_to_5(self):
        rep = verify("abc", [], enable_model=False, max_model_calls=99)
        self.assertEqual(rep.budget_limit, MAX_MODEL_CALLS_LIMIT)
        self.assertEqual(rep.budget_limit, 5)

    def test_below_one_is_clamped_to_1(self):
        rep = verify("abc", [], enable_model=False, max_model_calls=0)
        self.assertEqual(rep.budget_limit, 1)
        rep = verify("abc", [], enable_model=False, max_model_calls=-3)
        self.assertEqual(rep.budget_limit, 1)

    def test_custom_value_respected(self):
        rep = verify("abc", [], enable_model=False, max_model_calls=2)
        self.assertEqual(rep.budget_limit, 2)

    def test_non_int_raises(self):
        for bad in ("5", 5.0, True, None):
            with self.assertRaises(TypeError):
                verify("abc", [], enable_model=False, max_model_calls=bad)

    def test_default_budget_is_5(self):
        rep = verify("abc", [], enable_model=False)
        self.assertEqual(rep.budget_limit, 5)


class TestRuleModeSemantics(unittest.TestCase):
    def test_no_key_rule_mode_explicit(self):
        rep = verify("西湖位于浙江省杭州市。西湖面积约6.38平方千米。",
                     ["西湖位于浙江省杭州市。西湖湖面面积约为6.38平方千米。"],
                     enable_model=False)
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertEqual(rep.model_calls, 0)
        self.assertEqual(rep.blocked_calls, 0)
        self.assertEqual(rep.ledger, [])
        self.assertTrue(any("规则模式" in n or "显式关闭" in n for n in rep.notes))

    def test_report_to_dict_shape_and_json(self):
        rep = verify("西湖位于浙江省杭州市。西湖面积约6.38平方千米。",
                     [{"title": "T", "content": "西湖位于浙江省杭州市。西湖湖面面积约为6.38平方千米。"}],
                     enable_model=False)
        d = rep.to_dict()
        for key in ("answer", "sources", "results", "score", "label_counts", "mode",
                    "mode_display", "degrade_reason", "ledger", "model_calls",
                    "blocked_calls", "budget_limit", "notes", "average_weight"):
            self.assertIn(key, d)
        r0 = d["results"][0]
        for key in ("index", "claim", "label", "confidence", "reason", "method",
                    "snippets", "retrieval_max_score"):
            self.assertIn(key, r0)
        text = json.dumps(d, ensure_ascii=False)
        self.assertIn("有支撑", text)
        # 还原往返
        rep2 = VerifyReport.from_dict(json.loads(text))
        self.assertEqual(rep2.score, rep.score)
        self.assertEqual([r.label for r in rep2.results], [r.label for r in rep.results])

    def test_labels_within_fixed_set(self):
        rep = verify("西湖位于浙江省杭州市。", [], enable_model=False)
        self.assertIn(rep.results[0].label, ALL_LABELS)


class TestRealWorldSamplesViaSdk(unittest.TestCase):
    """批 4 验收 3：两组真实场景样本经 SDK 判定不变（规则模式，0 模型调用）。"""

    @classmethod
    def setUpClass(cls):
        path = os.path.join(os.path.dirname(__file__), "..", "samples", "real_world_cases.json")
        with open(path, encoding="utf-8") as fh:
            cls.cases = json.load(fh)

    def test_two_cases_present(self):
        self.assertEqual([c["id"] for c in self.cases], ["houmuwu_added_significance", "potala_four_values"])

    def test_houmuwu_verdicts_unchanged(self):
        case = self.cases[0]
        rep = verify(case["answer"], case["sources"], enable_model=False)
        labels = [r.label for r in rep.results]
        self.assertEqual(labels, case["expected_labels"])
        self.assertEqual(labels[0], LABEL_SUPPORTED)
        self.assertEqual(labels[1], LABEL_UNSUPPORTED)
        self.assertEqual(rep.label_counts.get("矛盾", 0), 0)
        self.assertEqual(rep.score, case["expected_score"])
        self.assertEqual(rep.score, 50.0)
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertEqual(rep.model_calls, 0)

    def test_potala_verdicts_unchanged(self):
        case = self.cases[1]
        rep = verify(case["answer"], case["sources"], enable_model=False)
        labels = [r.label for r in rep.results]
        self.assertEqual(labels, case["expected_labels"])
        self.assertEqual(labels[0], LABEL_SUPPORTED)
        self.assertEqual(labels[1], LABEL_UNSUPPORTED)
        self.assertEqual(rep.label_counts.get("矛盾", 0), 0)
        self.assertEqual(rep.score, case["expected_score"])
        self.assertEqual(rep.score, 50.0)
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertEqual(rep.model_calls, 0)


if __name__ == "__main__":
    unittest.main()
