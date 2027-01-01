import unittest

from ui.presentation import (
    answer_preview,
    counts_line,
    escape_html_text,
    highlighted_answer_html,
    ledger_rows,
    legend_html,
    method_display,
)


def make_report(answer="西湖位于杭州。<b>重点</b>", results=None, ledger=None):
    if results is None:
        results = [
            {
                "index": 0,
                "claim": {"text": "西湖位于杭州", "start": 0, "end": 6},
                "label": "有支撑",
                "confidence": 0.92,
                "reason": "片段直接支持",
                "method": "rule",
                "retrieval_max_score": 0.85,
                "snippets": [],
            }
        ]
    return {
        "answer": answer,
        "results": results,
        "ledger": ledger or [],
        "score": 100.0,
        "label_counts": {"有支撑": 1, "不确定": 0, "无支撑": 0, "矛盾": 0},
    }


class TestPresentation(unittest.TestCase):
    def test_highlight_escapes_html_and_keeps_label_color(self):
        html = highlighted_answer_html(make_report())
        self.assertNotIn("<b>重点</b>", html)
        self.assertIn("&lt;b&gt;重点&lt;/b&gt;", html)
        self.assertIn("background-color:#d8f3dc", html)
        self.assertIn("[1]", html)
        self.assertIn("西湖位于杭州", html)

    def test_highlight_handles_multiple_claims_and_trailing_text(self):
        answer = "第一句。第二句。尾巴"
        results = [
            {"index": 1, "claim": {"text": "第二句", "start": 4, "end": 7}, "label": "矛盾"},
            {"index": 0, "claim": {"text": "第一句", "start": 0, "end": 3}, "label": "无支撑"},
        ]
        html = highlighted_answer_html({"answer": answer, "results": results})
        self.assertIn("background-color:#f8d7da", html)
        self.assertIn("background-color:#ffe8cc", html)
        self.assertLess(html.index("第一句"), html.index("第二句"))
        self.assertTrue(html.endswith("尾巴</div>"))
        self.assertIn("[2]", html)

    def test_highlight_skips_invalid_offsets_without_raising(self):
        html = highlighted_answer_html({
            "answer": "短文本",
            "results": [
                {"index": 0, "claim": {"text": "x", "start": 0, "end": 99}, "label": "有支撑"},
                {"index": 1, "claim": {"text": "y", "start": -1, "end": 2}, "label": "有支撑"},
            ],
        })
        self.assertIn("短文本", html)
        self.assertNotIn("[1]", html)

    def test_empty_report_renders_safely(self):
        self.assertIn("</div>", highlighted_answer_html({}))
        self.assertEqual(ledger_rows({}), [])
        self.assertEqual(method_display("unknown"), "unknown")
        self.assertEqual(method_display("degraded"), "降级规则判定")

    def test_legend_has_four_labels(self):
        legend = legend_html()
        for label in ("有支撑", "不确定", "无支撑", "矛盾"):
            self.assertIn(label, legend)

    def test_ledger_rows_whitelists_fields(self):
        rows = ledger_rows({"ledger": [{
            "seq": 1, "purpose": "judge", "attempt": 1, "status": "http_429",
            "http_status": 429, "latency_ms": 12, "model": "glm-4-flash",
            "prompt_tokens": None, "completion_tokens": None, "total_tokens": None,
            "detail": "限流", "Authorization": "Bearer secret", "api_key": "secret",
        }]})
        self.assertEqual(rows[0]["序号"], 1)
        self.assertEqual(rows[0]["HTTP"], 429)
        self.assertNotIn("Authorization", rows[0])
        self.assertNotIn("api_key", rows[0])

    def test_escape_and_preview_helpers(self):
        self.assertEqual(escape_html_text('a<b>"c"\n'), 'a&lt;b&gt;&quot;c&quot;<br>')
        self.assertEqual(answer_preview("一二三四五", limit=3), "一二三…")
        self.assertEqual(counts_line({"有支撑": 2, "矛盾": 1}), "有支撑 2 / 不确定 0 / 无支撑 0 / 矛盾 1")


if __name__ == "__main__":
    unittest.main()
