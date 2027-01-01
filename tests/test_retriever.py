import unittest

from config import RETRIEVAL_MIN_SIMILARITY
from engine.retriever import build_snippets, retrieve
from models import Source


class TestRetriever(unittest.TestCase):
    def test_build_snippets_offsets_and_metadata(self):
        src = Source("标题A", "第一句内容。第二句内容！", "https://example.test/a")
        snips = build_snippets([src])
        self.assertEqual([s.text for s in snips], ["第一句内容。", "第二句内容！"])
        for s in snips:
            self.assertEqual(src.content[s.start:s.end], s.text)
            self.assertEqual(s.source_index, 0)
            self.assertEqual(s.source_title, "标题A")
            self.assertEqual(s.source_url, "https://example.test/a")

    def test_build_snippets_skips_empty_and_empty_source(self):
        snips = build_snippets([Source("空", "   "), Source("正常", "一句话。")])
        self.assertEqual(len(snips), 1)
        self.assertEqual(snips[0].source_index, 1)

    def test_long_sentence_chunked_within_limit(self):
        content = "甲" * 150 + "，" + "乙" * 150 + "。"
        snips = build_snippets([Source("长", content)])
        self.assertEqual(len(snips), 2)
        for s in snips:
            self.assertLessEqual(len(s.text), 300)
            self.assertEqual(content[s.start:s.end], s.text)

    def test_relevant_retrieval_scores_and_offsets(self):
        src = Source("西湖简介", "西湖位于浙江省杭州市。西湖是中国著名的淡水湖泊之一。")
        snips = build_snippets([src])
        rel, mx = retrieve("西湖位于浙江省杭州市", snips)
        self.assertEqual(len(rel), 1)
        self.assertAlmostEqual(mx, 1.0)
        self.assertEqual(rel[0].score, 1.0)
        self.assertEqual(src.content[rel[0].start:rel[0].end], rel[0].text)

    def test_threshold_blocks_common_character_spam(self):
        snips = build_snippets([Source("无关", "另一家公司总部位于深圳。")])
        rel, mx = retrieve("这家公司在巴黎设有研发中心", snips)
        self.assertEqual(rel, [])
        self.assertLess(mx, RETRIEVAL_MIN_SIMILARITY)
        self.assertLess(mx, 0.30)

        snips2 = build_snippets([Source("无关2", "苹果公司发布了新手机。")])
        rel2, mx2 = retrieve("苹果很好吃", snips2)
        self.assertEqual(rel2, [])
        self.assertLess(mx2, RETRIEVAL_MIN_SIMILARITY)

    def test_threshold_parameter_and_top_k(self):
        snips = build_snippets([Source("S", "苹果公司发布了新手机。")])
        rel_default, mx = retrieve("苹果很好吃", snips)
        self.assertEqual(rel_default, [])
        self.assertGreaterEqual(mx, 0.20)
        rel_low, _ = retrieve("苹果很好吃", snips, threshold=0.20)
        self.assertEqual(len(rel_low), 1)
        self.assertLessEqual(len(retrieve("苹果很好吃", snips, threshold=0.20, top_k=1)[0]), 1)

    def test_top_k_limits_results(self):
        snips = build_snippets([
            Source("S", "西湖位于杭州。西湖面积约为6平方千米。西湖风景优美。"),
        ])
        rel_all, _ = retrieve("西湖", snips, threshold=0.20, top_k=3)
        self.assertGreaterEqual(len(rel_all), 2)
        rel_one, _ = retrieve("西湖", snips, threshold=0.20, top_k=1)
        self.assertEqual(len(rel_one), 1)


if __name__ == "__main__":
    unittest.main()
