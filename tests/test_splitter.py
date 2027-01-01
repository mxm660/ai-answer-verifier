import unittest

from engine.splitter import detect_complex_claim, split_claims


class TestSplitter(unittest.TestCase):
    def test_pure_rule_sentences_offsets_and_filtering(self):
        answer = "你好！西湖位于浙江省杭州市。西湖湖面面积约为6.38平方千米。今天天气怎么样？"
        claims = split_claims(answer)
        self.assertEqual([c.text for c in claims], [
            "西湖位于浙江省杭州市",
            "西湖湖面面积约为6.38平方千米",
        ])
        for c in claims:
            self.assertEqual(answer[c.start:c.end], c.text)
            self.assertFalse(c.split_uncertain)

    def test_empty_question_and_greeting_only(self):
        self.assertEqual(split_claims(""), [])
        self.assertEqual(split_claims("   \n  "), [])
        self.assertEqual(split_claims("你好。谢谢！今天天气怎么样？"), [])

    def test_complex_comma_clauses_flagged_not_split(self):
        claims = split_claims("北京是中国的首都，上海是中国最大的城市。")
        self.assertEqual(len(claims), 1)
        self.assertTrue(claims[0].split_uncertain)
        self.assertIn("多个独立断言分句", claims[0].split_note)

    def test_paired_conjunction_flagged(self):
        claims = split_claims("虽然价格便宜，但是质量很好。")
        self.assertEqual(len(claims), 1)
        self.assertTrue(claims[0].split_uncertain)
        self.assertIn("虽然", claims[0].split_note)

    def test_simple_comma_sentences_not_flagged(self):
        # 时间状语 + 单一主谓结构，不应误标复合句
        samples = [
            "2024年，星辰新能源营业收入为15亿元，同比增长8%。",
            "2024年，公司研发投入为3.2亿元。",
            "2011年，西湖文化景观被列入世界遗产名录。",
            "星云科技总部位于深圳。",
            "西湖位于浙江省杭州市。",
        ]
        for text in samples:
            claims = split_claims(text)
            self.assertEqual(len(claims), 1, text)
            self.assertFalse(claims[0].split_uncertain, f"不应误标: {text} -> {claims[0].split_note}")

    def test_multiple_independent_clauses_flagged(self):
        # 两个逗号分句各有独立谓语，纯规则不强行拆分，标不确定
        claims = split_claims("公司成立于2016年，总部位于深圳。")
        self.assertEqual(len(claims), 1)
        self.assertTrue(claims[0].split_uncertain)

    def test_detect_complex_claim_returns_note(self):
        flag, note = detect_complex_claim("价格便宜，质量很好")
        self.assertFalse(flag)
        self.assertEqual(note, "")


if __name__ == "__main__":
    unittest.main()
