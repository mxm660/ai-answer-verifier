"""批 3 两组真实样本验收：出处外评价必须判「无支撑」而不是「矛盾」。

样本来源口径：由归白/点墨提供，按 2027-01-01 上午文化遗产助手实际观察到的
模型回答重构（后母戊鼎自加意义、布达拉宫四类价值）；非原始会话日志导出。
"""

import json
import unittest
from pathlib import Path

from config import RETRIEVAL_MIN_SIMILARITY
from engine.pipeline import verify
from models import LABEL_SUPPORTED, LABEL_UNSUPPORTED, MODE_RULE, Source

SAMPLES_PATH = Path(__file__).resolve().parent.parent / "samples" / "real_world_cases.json"


class TestRealWorldCasesRuleMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with SAMPLES_PATH.open("r", encoding="utf-8") as fh:
            cls.cases = json.load(fh)

    def _run(self, case):
        sources = [Source.from_dict(s) for s in case["sources"]]
        return verify(case["answer"], sources, enable_model=False)

    def test_two_cases_exist(self):
        self.assertEqual([c["id"] for c in self.cases], [
            "houmuwu_added_significance", "potala_four_values",
        ])
        for case in self.cases:
            self.assertIn("重构", case["provenance"])

    def test_expected_labels_and_scores(self):
        for case in self.cases:
            with self.subTest(case=case["id"]):
                rep = self._run(case)
                self.assertEqual([r.label for r in rep.results], case["expected_labels"])
                self.assertEqual(rep.score, case["expected_score"])
                self.assertEqual(rep.mode, MODE_RULE)
                self.assertEqual(rep.model_calls, 0)
                self.assertEqual(rep.ledger, [])

    def test_out_of_source_evaluations_are_unsupported_not_contradicted(self):
        for case in self.cases:
            rep = self._run(case)
            unsupported = [r for r in rep.results if r.label == LABEL_UNSUPPORTED]
            self.assertTrue(unsupported, case["id"])
            for r in unsupported:
                self.assertEqual(r.snippets, [])
                self.assertLess(r.retrieval_max_score, RETRIEVAL_MIN_SIMILARITY)
                self.assertIn("不等于断言为假", r.reason)
            self.assertNotIn("矛盾", [r.label for r in rep.results])

    def test_in_source_facts_remain_supported(self):
        for case in self.cases:
            rep = self._run(case)
            self.assertEqual(rep.results[0].label, LABEL_SUPPORTED)
            self.assertTrue(rep.results[0].snippets)


if __name__ == "__main__":
    unittest.main()
