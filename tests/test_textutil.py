import unittest

from engine.textutil import (
    compare_date,
    coverage_ratio,
    extract_dates,
    extract_numbers,
    extract_proper_nouns,
    negation_count,
    normalize_for_match,
    numbers_compatible,
    numbers_equal,
    sentence_spans,
)


class TestTextUtil(unittest.TestCase):
    def test_sentence_spans_keep_decimal_and_offsets(self):
        text = "面积约为6.38平方千米。第二句！"
        spans = sentence_spans(text)
        self.assertEqual([s[2] for s in spans], ["面积约为6.38平方千米。", "第二句！"])
        for s, e, piece in spans:
            self.assertEqual(text[s:e], piece)

    def test_numbers_scaling_comma_and_date_exclusion(self):
        text = "2024年营业收入12.5亿元，同比增长8%，员工1,000人。"
        dates = extract_dates(text)
        self.assertEqual(len(dates), 1)
        self.assertEqual((dates[0].year, dates[0].month, dates[0].day), (2024, None, None))
        nums = extract_numbers(text)
        by_raw = {n.raw: n for n in nums}
        self.assertIn("12.5亿元", by_raw)
        self.assertAlmostEqual(by_raw["12.5亿元"].value, 12.5e8)
        self.assertEqual(by_raw["12.5亿元"].dimension, "currency")
        self.assertEqual(by_raw["12.5亿元"].unit, "元")
        self.assertEqual(by_raw["8%"].dimension, "percent")
        self.assertEqual(by_raw["1,000人"].value, 1000.0)
        self.assertEqual(by_raw["1,000人"].dimension, "count")
        # 日期里的 2024 不应被当成普通数字
        self.assertFalse(any(n.raw == "2024" for n in nums))

    def test_number_unit_scaling_equal_and_incompatible_units(self):
        a = extract_numbers("1亿元")[0]
        b = extract_numbers("10000万元")[0]
        self.assertTrue(numbers_equal(a, b))
        c = extract_numbers("6.38平方千米")[0]
        d = extract_numbers("6.38米")[0]
        self.assertFalse(numbers_compatible(c, d))
        self.assertFalse(numbers_equal(c, d))
        e = extract_numbers("15亿")[0]
        f = extract_numbers("15亿元")[0]
        self.assertTrue(numbers_equal(e, f))

    def test_dates_multiple_formats_and_compare(self):
        d1 = extract_dates("2024年5月1日")[0]
        self.assertEqual((d1.year, d1.month, d1.day), (2024, 5, 1))
        d2 = extract_dates("2024-05-02")[0]
        self.assertEqual((d2.year, d2.month, d2.day), (2024, 5, 2))
        d3 = extract_dates("5月20日")[0]
        self.assertEqual((d3.year, d3.month, d3.day), (None, 5, 20))
        d4 = extract_dates("2024年5月")[0]
        # 断言更粗（只到年），片段更细（到月）：match
        self.assertEqual(compare_date(extract_dates("2024年")[0], [d4]), "match")
        # 断言到月，片段同月：match
        self.assertEqual(compare_date(d4, [extract_dates("2024年5月20日")[0]]), "match")
        # 月份冲突：conflict
        self.assertEqual(compare_date(d4, [extract_dates("2024年6月")[0]]), "conflict")
        # 片段缺少日：unknown（不是 conflict）
        self.assertEqual(compare_date(d1, [d4]), "unknown")
        # 断言年，片段不同年：conflict
        self.assertEqual(compare_date(extract_dates("2018年")[0], [extract_dates("2019年")[0]]), "conflict")

    def test_proper_nouns_extraction_categories(self):
        text = "《三体》获得雨果奖，总部位于巴黎，清华大学位于北京。"
        pns = extract_proper_nouns(text)
        pairs = {(p.category, p.term) for p in pns}
        self.assertIn(("work", "三体"), pairs)
        self.assertIn(("award", "雨果奖"), pairs)
        self.assertIn(("place", "巴黎"), pairs)
        self.assertIn(("place", "北京"), pairs)
        self.assertIn(("org", "清华大学"), pairs)

    def test_negation_idioms_not_counted(self):
        self.assertEqual(negation_count("西湖非常美丽"), 0)
        self.assertEqual(negation_count("质量不错"), 0)
        self.assertEqual(negation_count("不仅便宜而且好用"), 0)
        self.assertEqual(negation_count("这不是主要原因"), 1)
        self.assertEqual(negation_count("西湖不在杭州"), 1)
        self.assertEqual(negation_count("尚未完成"), 1)

    def test_coverage_substring_and_common_chars(self):
        self.assertEqual(coverage_ratio("西湖位于杭州", "西湖位于杭州。"), 1.0)
        # 仅共享常见词/字符，覆盖率低于检索门槛
        low = coverage_ratio("这家公司在巴黎设有研发中心", "另一家公司总部位于深圳。")
        self.assertLess(low, 0.30)
        low2 = coverage_ratio("苹果很好吃", "苹果公司发布了新手机。")
        self.assertLess(low2, 0.30)
        self.assertEqual(normalize_for_match("  A B  "), "ab")


if __name__ == "__main__":
    unittest.main()
