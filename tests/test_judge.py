import unittest

from engine.judge import judge_claim
from engine.retriever import build_snippets, retrieve
from engine.splitter import split_claims
from models import (
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LABEL_UNSUPPORTED,
    METHOD_DEGRADED,
    METHOD_MODEL,
    METHOD_RULE,
    METHOD_SPLIT_UNCERTAIN,
    Claim,
    ModelJudgment,
    Source,
)

MODEL_CALLED = {"count": 0}


def run_judge(claim_text: str, source_text: str, *, model_judge=None):
    snippets = build_snippets([Source("测试出处", source_text)])
    rel, mx = retrieve(claim_text, snippets)
    claim = Claim(text=claim_text, start=0, end=len(claim_text))
    return judge_claim(claim, 0, rel, retrieval_max_score=mx, model_judge=model_judge)


def boom_model(claim_text, snippets):
    MODEL_CALLED["count"] += 1
    raise AssertionError("此路径不应调用模型")


class TestJudgeNumbers(unittest.TestCase):
    def test_amount_mismatch_is_contradiction(self):
        r = run_judge("2024年营业收入为15亿元，同比增长8%", "2024年营业收入为12.5亿元，同比增长8%。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertEqual(r.method, METHOD_RULE)
        self.assertIn("数字不一致", r.reason)
        self.assertIn("15亿元", r.reason)
        self.assertIn("12.5亿元", r.reason)

    def test_percent_mismatch_is_contradiction(self):
        r = run_judge("同比增长8%", "同比增长8.5%。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertIn("8.5%", r.reason)

    def test_decimal_precision_mismatch_is_contradiction(self):
        r = run_judge("面积约为6.38平方千米", "面积约为6.83平方千米。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)

    def test_thousand_separator_equal_is_supported(self):
        r = run_judge("员工共1,000人", "员工共1000人。")
        self.assertEqual(r.label, LABEL_SUPPORTED)
        self.assertIn("词面覆盖", r.reason)

    def test_unit_scaling_equal_is_supported(self):
        r = run_judge("营业收入为1亿元", "营业收入为10000万元。")
        self.assertEqual(r.label, LABEL_SUPPORTED)

    def test_unverified_number_is_uncertain_not_supported(self):
        r = run_judge(
            "星云科技成立于2016年，员工约500人",
            "星云科技成立于2016年，总部位于深圳。",
        )
        self.assertEqual(r.label, LABEL_UNCERTAIN)
        self.assertEqual(r.method, METHOD_RULE)
        self.assertIn("500人", r.reason)
        self.assertIn("未在相关片段中出现", r.reason)

    def test_different_measure_unit_does_not_false_conflict(self):
        r = run_judge("水深约为6.38米", "面积约为6.38平方千米。")
        self.assertNotEqual(r.label, LABEL_CONTRADICTED)


class TestJudgeDates(unittest.TestCase):
    def test_year_claim_supported_by_more_specific_source(self):
        r = run_judge("公司成立于2018年", "公司成立于2018年5月。")
        self.assertEqual(r.label, LABEL_SUPPORTED)

    def test_month_conflict_is_contradiction(self):
        r = run_judge("公司成立于2018年5月", "公司成立于2018年6月。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertIn("日期不一致", r.reason)
        self.assertIn("2018年5月", r.reason)
        self.assertIn("2018年6月", r.reason)

    def test_iso_and_chinese_date_equal_supported(self):
        r = run_judge("会议于2024-05-01召开", "会议于2024年5月1日召开。")
        self.assertEqual(r.label, LABEL_SUPPORTED)

    def test_day_not_confirmed_is_uncertain_not_conflict(self):
        r = run_judge("公司成立于2018年5月1日", "公司成立于2018年5月。")
        self.assertEqual(r.label, LABEL_UNCERTAIN)
        self.assertIn("日期", r.reason)
        self.assertIn("未在相关片段中完整出现", r.reason)

    def test_iso_date_conflict(self):
        r = run_judge("会议于2024-05-02召开", "会议于2024年5月1日召开。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertIn("日期不一致", r.reason)


class TestJudgeProperNouns(unittest.TestCase):
    def test_award_conflict(self):
        r = run_judge("《三体》获得雨果奖", "《三体》获得诺贝尔文学奖。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertIn("专名不一致", r.reason)
        self.assertIn("雨果奖", r.reason)
        self.assertIn("诺贝尔文学奖", r.reason)

    def test_place_conflict(self):
        r = run_judge("公司总部位于巴黎", "公司总部位于杭州。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertIn("专名不一致", r.reason)
        self.assertIn("巴黎", r.reason)
        self.assertIn("杭州", r.reason)

    def test_org_conflict(self):
        r = run_judge("清华大学位于北京", "北京大学位于北京。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertIn("专名不一致", r.reason)

    def test_latin_name_conflict(self):
        r = run_judge("Python 是一种编程语言", "Java 是一种编程语言。")
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertIn("专名不一致", r.reason)

    def test_same_proper_noun_supported(self):
        r = run_judge("《三体》获得雨果奖", "《三体》获得雨果奖。")
        self.assertEqual(r.label, LABEL_SUPPORTED)

    def test_unmatched_proper_noun_without_counterpart_uncertain(self):
        r = run_judge("《三体》获得成功", "这本书获得成功。")
        self.assertEqual(r.label, LABEL_UNCERTAIN)
        self.assertIn("专名", r.reason)


class TestJudgeNegation(unittest.TestCase):
    def test_negation_conflict_both_directions(self):
        r1 = run_judge("西湖不在杭州", "西湖位于杭州。")
        self.assertEqual(r1.label, LABEL_CONTRADICTED)
        self.assertIn("否定极性冲突", r1.reason)
        r2 = run_judge("西湖位于杭州", "西湖不在杭州。")
        self.assertEqual(r2.label, LABEL_CONTRADICTED)
        self.assertIn("否定极性冲突", r2.reason)

    def test_negation_in_other_clause_does_not_false_conflict(self):
        r = run_judge("西湖位于杭州", "西湖位于杭州，不在上海。")
        self.assertEqual(r.label, LABEL_SUPPORTED)


class TestJudgeUnsupportedAndFallback(unittest.TestCase):
    def test_no_relevant_snippet_is_unsupported_and_never_calls_model(self):
        snippets = build_snippets([Source("S", "星云科技成立于2016年。星云科技总部位于深圳。")])
        rel, mx = retrieve("星云科技在巴黎设有宇航研发中心", snippets)
        self.assertEqual(rel, [])
        claim = Claim(text="星云科技在巴黎设有宇航研发中心", start=0, end=14)
        r = judge_claim(claim, 0, rel, retrieval_max_score=mx, model_judge=boom_model)
        self.assertEqual(r.label, LABEL_UNSUPPORTED)
        self.assertEqual(r.method, METHOD_RULE)
        self.assertEqual(r.snippets, [])
        self.assertLess(mx, 0.30)
        self.assertIn("未提供依据", r.reason)
        self.assertIn("不等于断言为假", r.reason)

    def test_fuzzy_rule_mode_is_uncertain(self):
        r = run_judge("西湖坐落于杭州", "杭州有著名的西湖。", model_judge=None)
        self.assertEqual(r.label, LABEL_UNCERTAIN)
        self.assertEqual(r.method, METHOD_RULE)
        self.assertIn("规则模式未能确认", r.reason)
        self.assertAlmostEqual(r.confidence, 0.35, places=3)

    def test_fuzzy_uses_model_when_available(self):
        def fake_model(claim_text, snippets):
            return ModelJudgment(ok=True, label=LABEL_SUPPORTED, confidence=0.8, reason="片段1说的就是西湖在杭州")

        r = run_judge("西湖坐落于杭州", "杭州有著名的西湖。", model_judge=fake_model)
        self.assertEqual(r.label, LABEL_SUPPORTED)
        self.assertEqual(r.method, METHOD_MODEL)
        self.assertAlmostEqual(r.confidence, 0.8, places=3)
        self.assertTrue(r.reason.startswith("模型判定："))
        self.assertIn("片段1", r.reason)

    def test_fuzzy_model_contradiction_accepted(self):
        def fake_model(claim_text, snippets):
            return ModelJudgment(ok=True, label=LABEL_CONTRADICTED, confidence=0.7, reason="与片段1相反")

        r = run_judge("西湖坐落于杭州", "杭州有著名的西湖。", model_judge=fake_model)
        self.assertEqual(r.label, LABEL_CONTRADICTED)
        self.assertEqual(r.method, METHOD_MODEL)

    def test_model_failure_degrades_to_uncertain(self):
        def fail_model(claim_text, snippets):
            return ModelJudgment(ok=False, error="HTTP 429 限流", error_kind="rate_limited")

        r = run_judge("西湖坐落于杭州", "杭州有著名的西湖。", model_judge=fail_model)
        self.assertEqual(r.label, LABEL_UNCERTAIN)
        self.assertEqual(r.method, METHOD_DEGRADED)
        self.assertIn("429", r.reason)
        self.assertAlmostEqual(r.confidence, 0.3, places=3)

    def test_model_forbidden_label_is_degraded(self):
        def bad_model(claim_text, snippets):
            return ModelJudgment(ok=True, label=LABEL_UNSUPPORTED, confidence=0.9, reason="x")

        r = run_judge("西湖坐落于杭州", "杭州有著名的西湖。", model_judge=bad_model)
        self.assertEqual(r.label, LABEL_UNCERTAIN)
        self.assertEqual(r.method, METHOD_DEGRADED)
        self.assertIn("无效结果", r.reason)

    def test_split_uncertain_skips_model(self):
        claims = split_claims("北京是中国的首都，上海是中国最大的城市。")
        self.assertEqual(len(claims), 1)
        snippets = build_snippets([Source("S", "北京是中国的首都。上海是中国最大的城市。")])
        rel, mx = retrieve(claims[0].text, snippets)
        r = judge_claim(claims[0], 0, rel, retrieval_max_score=mx, model_judge=boom_model)
        self.assertEqual(r.label, LABEL_UNCERTAIN)
        self.assertEqual(r.method, METHOD_SPLIT_UNCERTAIN)
        self.assertIn("拆句规则", r.reason)


if __name__ == "__main__":
    unittest.main()
