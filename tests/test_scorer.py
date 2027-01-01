import unittest

from engine.scorer import score_from_labels, score_results
from models import (
    ALL_LABELS,
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LABEL_UNSUPPORTED,
    LABEL_WEIGHTS,
    Claim,
    ClaimResult,
)


def make_result(label: str, idx: int = 0) -> ClaimResult:
    return ClaimResult(
        index=idx,
        claim=Claim(text="示例断言", start=0, end=4),
        label=label,
        confidence=0.8,
        reason="测试",
        method="rule",
    )


class TestScorer(unittest.TestCase):
    def test_fixed_weights(self):
        self.assertEqual(LABEL_WEIGHTS, {
            LABEL_SUPPORTED: 1.0,
            LABEL_UNCERTAIN: 0.5,
            LABEL_UNSUPPORTED: 0.0,
            LABEL_CONTRADICTED: -1.0,
        })

    def test_all_supported_is_100(self):
        s = score_results([make_result(LABEL_SUPPORTED, i) for i in range(3)])
        self.assertEqual(s.score, 100.0)
        self.assertEqual(s.average_weight, 1.0)

    def test_all_contradicted_is_0(self):
        s = score_results([make_result(LABEL_CONTRADICTED, i) for i in range(2)])
        self.assertEqual(s.score, 0.0)
        self.assertEqual(s.average_weight, -1.0)

    def test_all_unsupported_is_0(self):
        s = score_results([make_result(LABEL_UNSUPPORTED)])
        self.assertEqual(s.score, 0.0)
        self.assertEqual(s.average_weight, 0.0)

    def test_all_uncertain_is_50(self):
        s = score_results([make_result(LABEL_UNCERTAIN)])
        self.assertEqual(s.score, 50.0)
        self.assertEqual(s.average_weight, 0.5)

    def test_mixed_supported_and_contradicted_is_0(self):
        s = score_results([make_result(LABEL_SUPPORTED, 0), make_result(LABEL_CONTRADICTED, 1)])
        self.assertEqual(s.score, 0.0)
        self.assertEqual(s.average_weight, 0.0)

    def test_mixed_contradicted_and_uncertain_is_0(self):
        s = score_results([make_result(LABEL_CONTRADICTED, 0), make_result(LABEL_UNCERTAIN, 1)])
        self.assertEqual(s.score, 0.0)
        self.assertEqual(s.average_weight, -0.25)

    def test_negative_average_clamped_to_zero(self):
        s = score_results([
            make_result(LABEL_SUPPORTED, 0),
            make_result(LABEL_CONTRADICTED, 1),
            make_result(LABEL_CONTRADICTED, 2),
        ])
        self.assertEqual(s.score, 0.0)
        self.assertEqual(s.average_weight, -0.3333)

    def test_counts_include_all_four_labels(self):
        s = score_results([make_result(LABEL_SUPPORTED), make_result(LABEL_SUPPORTED), make_result(LABEL_UNSUPPORTED)])
        self.assertEqual(s.label_counts[LABEL_SUPPORTED], 2)
        self.assertEqual(s.label_counts[LABEL_UNSUPPORTED], 1)
        self.assertEqual(s.label_counts[LABEL_UNCERTAIN], 0)
        self.assertEqual(s.label_counts[LABEL_CONTRADICTED], 0)
        self.assertEqual(set(s.label_counts.keys()), set(ALL_LABELS))

    def test_empty_results_not_scored(self):
        s = score_results([])
        self.assertEqual(s.score, 0.0)
        self.assertIn("无可核查断言", s.note)
        self.assertEqual(s.label_counts, {label: 0 for label in ALL_LABELS})

    def test_score_from_labels_matches_formula(self):
        self.assertEqual(score_from_labels([LABEL_SUPPORTED, LABEL_SUPPORTED, LABEL_UNSUPPORTED]), 66.7)
        self.assertEqual(score_from_labels([LABEL_CONTRADICTED, LABEL_SUPPORTED]), 0.0)
        self.assertEqual(score_from_labels([LABEL_SUPPORTED, LABEL_UNSUPPORTED]), 50.0)
        self.assertEqual(score_from_labels([LABEL_UNCERTAIN, LABEL_UNCERTAIN]), 50.0)
        self.assertEqual(score_from_labels([]), 0.0)

    def test_more_support_never_lowers_score(self):
        lower = score_from_labels([LABEL_SUPPORTED, LABEL_CONTRADICTED, LABEL_CONTRADICTED])
        higher = score_from_labels([LABEL_SUPPORTED, LABEL_SUPPORTED, LABEL_CONTRADICTED])
        self.assertGreater(higher, lower)


if __name__ == "__main__":
    unittest.main()
