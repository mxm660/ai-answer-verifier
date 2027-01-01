import json
import unittest
from pathlib import Path

from engine.pipeline import verify
from llm.gateway import Gateway
from models import (
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNSUPPORTED,
    MODE_RULE,
    Source,
    VerifyReport,
)

SAMPLES_PATH = Path(__file__).resolve().parent.parent / "samples" / "sample_cases.json"


def load_cases():
    with SAMPLES_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


class TestFixedSamplesRuleMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases()

    def _sources(self, case):
        return [Source.from_dict(s) for s in case["sources"]]

    def test_three_samples_exist_with_expected_shape(self):
        self.assertEqual([c["id"] for c in self.cases], [
            "all_correct", "contains_fabrication", "number_changed",
        ])

    def test_rule_mode_labels_and_scores_match_expected(self):
        for case in self.cases:
            with self.subTest(case=case["id"]):
                rep = verify(case["answer"], self._sources(case), enable_model=False)
                labels = [r.label for r in rep.results]
                self.assertEqual(labels, case["expected_labels"])
                self.assertEqual(rep.score, case["expected_score"])
                self.assertEqual(rep.mode, MODE_RULE)
                self.assertEqual(rep.model_calls, 0)
                self.assertEqual(rep.ledger, [])

    def test_no_key_mode_is_rule_and_notes_env_var_name(self):
        case = self.cases[0]
        gw = Gateway(api_key=None)
        rep = verify(case["answer"], self._sources(case), gateway=gw)
        self.assertEqual(rep.mode, MODE_RULE)
        self.assertEqual(rep.model_calls, 0)
        self.assertTrue(any("ZHIPU_API_KEY" in n for n in rep.notes))

    def test_sample_semantics(self):
        by_id = {c["id"]: c for c in self.cases}
        # 含编造：第三句无支撑且最高相似度低于门槛
        c2 = by_id["contains_fabrication"]
        rep2 = verify(c2["answer"], self._sources(c2), enable_model=False)
        third = rep2.results[2]
        self.assertEqual(third.label, LABEL_UNSUPPORTED)
        self.assertEqual(third.snippets, [])
        self.assertLess(third.retrieval_max_score, 0.30)
        self.assertIn("不等于断言为假", third.reason)
        # 改数字矛盾：第一句矛盾且理由写出两个数字
        c3 = by_id["number_changed"]
        rep3 = verify(c3["answer"], self._sources(c3), enable_model=False)
        first = rep3.results[0]
        self.assertEqual(first.label, LABEL_CONTRADICTED)
        self.assertIn("15亿元", first.reason)
        self.assertIn("12.5亿元", first.reason)
        self.assertTrue(first.snippets)

    def test_evidence_offsets_and_structured_fields(self):
        for case in self.cases:
            rep = verify(case["answer"], self._sources(case), enable_model=False)
            sources = self._sources(case)
            for r in rep.results:
                self.assertTrue(r.reason.strip())
                self.assertGreaterEqual(r.confidence, 0.0)
                self.assertLessEqual(r.confidence, 1.0)
                if r.label in (LABEL_SUPPORTED, LABEL_CONTRADICTED):
                    self.assertTrue(r.snippets, f"{case['id']} 断言{r.index} 缺少证据片段")
                for sn in r.snippets:
                    src = sources[sn.source_index]
                    self.assertEqual(src.content[sn.start:sn.end], sn.text)
                    self.assertEqual(sn.source_title, src.title)
                    self.assertGreaterEqual(sn.score, 0.30)

    def test_report_serialization_roundtrip(self):
        case = self.cases[2]
        rep = verify(case["answer"], self._sources(case), enable_model=False)
        data = rep.to_dict()
        text = json.dumps(data, ensure_ascii=False)
        restored = VerifyReport.from_dict(json.loads(text))
        self.assertEqual(restored.to_dict(), data)
        self.assertEqual(restored.score, rep.score)
        self.assertEqual([r.label for r in restored.results], [r.label for r in rep.results])


if __name__ == "__main__":
    unittest.main()
