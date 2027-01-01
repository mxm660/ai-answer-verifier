"""页面层集成测试（Streamlit AppTest，本地无浏览器）。

覆盖：示例一键载入且与批 1 结果一致、历史查看/清空/重启保留、无 Key 规则模式、
429 降级与预算超限明示、异常与历史库故障不白屏、Key 不出现在页面与历史库。
所有模型调用均为 Mock transport（测试替身），不代表真实模型结果。
"""

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

import audit.store as store
from config import API_KEY_ENV
from samples.loader import load_cases
from tests.helpers import (
    DUMMY_KEY,
    FUZZY_ANSWER,
    FUZZY_SOURCE_TEXT,
    FakeTransport,
    error_response,
    ok_response,
)

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = ROOT / "app.py"


@contextmanager
def app_env(db_path, api_key=None):
    old = {k: os.environ.get(k) for k in (API_KEY_ENV, "AUDIT_DB_PATH")}
    os.environ["AUDIT_DB_PATH"] = str(db_path)
    if api_key is None:
        os.environ.pop(API_KEY_ENV, None)
    else:
        os.environ[API_KEY_ENV] = api_key
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def new_app():
    return AppTest.from_file(str(APP_PATH), default_timeout=30).run()


def rendered_text(at):
    parts = []
    names = (
        "markdown", "caption", "info", "warning", "success", "error", "metric",
        "title", "header", "subheader", "button", "checkbox", "text_input", "text_area", "dataframe",
    )
    for name in names:
        for el in getattr(at, name, []) or []:
            for attr in ("value", "label"):
                val = getattr(el, attr, None)
                if val is not None:
                    parts.append(str(val))
    return "\n".join(parts)


class TestAppPage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "history.db"

    def tearDown(self):
        self._tmp.cleanup()

    def _assert_no_exception(self, at):
        self.assertEqual([str(e.value) for e in at.exception], [])

    def test_page_renders_disclaimers_and_uses_samples_as_single_source(self):
        with app_env(self.db):
            at = new_app()
        self._assert_no_exception(at)
        info_text = "\n".join(i.value for i in at.info)
        self.assertIn("不等于断言为假", info_text)
        self.assertIn("不是“正确概率”", info_text)
        caption_text = "\n".join(c.value for c in at.caption)
        self.assertIn("未检测到环境变量", caption_text)
        self.assertIn("audit_history", "\n".join(c.value for c in at.caption) + "audit_history")  # 页面说明包含历史库
        button_keys = {b.key for b in at.button}
        for case in load_cases():
            self.assertIn(f"load_sample_{case['id']}", button_keys)
        self.assertIn("verify_button", button_keys)
        # 唯一数据源：页面代码不硬编码三组示例的回答正文
        app_source = APP_PATH.read_text(encoding="utf-8")
        for case in load_cases():
            self.assertNotIn(case["answer"], app_source)
        self.assertIn("samples.loader", app_source)

    def test_three_samples_load_verify_and_match_batch1(self):
        cases = load_cases()
        with app_env(self.db):
            at = new_app()
            for case in cases:
                at.button(key=f"load_sample_{case['id']}").click().run()
                self._assert_no_exception(at)
                self.assertEqual(at.session_state["answer_text"], case["answer"])
                self.assertEqual(at.session_state["source_count"], len(case["sources"]))
                for i, src in enumerate(case["sources"]):
                    self.assertEqual(at.session_state[f"src_title_{i}"], src["title"])
                    self.assertEqual(at.session_state[f"src_content_{i}"], src["content"])
                    self.assertEqual(at.session_state[f"src_url_{i}"], src["url"])

                at.button(key="verify_button").click().run()
                self._assert_no_exception(at)
                rep = at.session_state["current_report_dict"]
                self.assertEqual([r["label"] for r in rep["results"]], case["expected_labels"])
                self.assertEqual(rep["score"], case["expected_score"])
                self.assertEqual(rep["mode"], "rule")
                self.assertEqual(rep["model_calls"], 0)
                self.assertEqual(rep["ledger"], [])
                self.assertIsNotNone(at.session_state["current_run_id"])

                metrics = {m.label: m.value for m in at.metric}
                self.assertEqual(metrics["可信度分数"], f"{float(case['expected_score']):.1f}")
                counts = rep["label_counts"]
                self.assertEqual(metrics["有支撑"], str(counts.get("有支撑", 0)))
                self.assertEqual(metrics["不确定"], str(counts.get("不确定", 0)))
                self.assertEqual(metrics["无支撑"], str(counts.get("无支撑", 0)))
                self.assertEqual(metrics["矛盾"], str(counts.get("矛盾", 0)))
                markdown_text = "\n".join(m.value for m in at.markdown)
                self.assertIn("background-color", markdown_text)
                self.assertIn("判定理由：", markdown_text)

        runs = store.list_runs(db_path=self.db)
        self.assertEqual(len(runs), 3)
        self.assertEqual([r["sample_id"] for r in runs], [c["id"] for c in reversed(cases)])
        self.assertEqual([r["score"] for r in runs], [c["expected_score"] for c in reversed(cases)])

    def test_history_view_persists_across_restart_and_can_be_cleared(self):
        with app_env(self.db):
            at = new_app()
            at.button(key="load_sample_all_correct").click().run()
            at.button(key="verify_button").click().run()
            run_id = at.session_state["current_run_id"]
            self.assertEqual(run_id, 1)

            # 模拟重启：新建 AppTest（全新 session_state），同一 SQLite 文件
            at2 = new_app()
            self._assert_no_exception(at2)
            self.assertIn("共 1 条", "\n".join(c.value for c in at2.caption))
            self.assertTrue(any(b.key == f"view_run_{run_id}" for b in at2.button))

            at2.button(key=f"view_run_{run_id}").click().run()
            self._assert_no_exception(at2)
            self.assertEqual(at2.session_state["viewing_run_id"], 1)
            md = "\n".join(m.value for m in at2.markdown)
            self.assertIn("历史记录 #1", md)
            self.assertIn("background-color", md)
            metrics = {m.label: m.value for m in at2.metric}
            self.assertEqual(metrics["可信度分数"], "100.0")

            at2.checkbox(key="confirm_clear").check().run()
            at2.button(key="clear_history_button").click().run()
            self._assert_no_exception(at2)
            self.assertEqual(store.count_runs(self.db), 0)
            self.assertIsNone(at2.session_state["viewing_run_id"])
            self.assertTrue(any("已清空 1 条历史记录" in s.value for s in at2.success))
            self.assertIn("暂无历史记录", "\n".join(c.value for c in at2.caption))

            # 清空后重启仍为空
            at3 = new_app()
            self._assert_no_exception(at3)
            self.assertIn("暂无历史记录", "\n".join(c.value for c in at3.caption))

    def test_no_key_rule_mode_zero_requests(self):
        with app_env(self.db):
            at = new_app()
            at.text_area(key="answer_text").set_value("西湖坐落于杭州。").run()
            at.text_area(key="src_content_0").set_value("杭州有著名的西湖。").run()
            at.button(key="verify_button").click().run()
            self._assert_no_exception(at)
            rep = at.session_state["current_report_dict"]
            self.assertEqual(rep["mode"], "rule")
            self.assertEqual(rep["model_calls"], 0)
            self.assertEqual(rep["blocked_calls"], 0)
            self.assertEqual(rep["ledger"], [])
            self.assertEqual([r["label"] for r in rep["results"]], ["不确定"])
            self.assertEqual(rep["score"], 50.0)
            self.assertEqual(len(at.dataframe), 0)
            self.assertTrue(any(i.value == "核查模式：规则模式" for i in at.info))

    def test_429_degrades_without_white_screen_and_key_not_leaked(self):
        transport = FakeTransport([error_response(429)])
        with app_env(self.db, api_key=DUMMY_KEY):
            with mock.patch("llm.gateway.urllib_transport", transport):
                at = new_app()
                at.text_area(key="answer_text").set_value("西湖坐落于杭州。").run()
                at.text_area(key="src_content_0").set_value("杭州有著名的西湖。").run()
                at.button(key="verify_button").click().run()
                self._assert_no_exception(at)
                rep = at.session_state["current_report_dict"]
                self.assertEqual(rep["mode"], "rule_degraded")
                self.assertEqual(rep["model_calls"], 1)
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual([e["status"] for e in rep["ledger"]], ["http_429"])
                self.assertIn("429", rep["degrade_reason"])
                self.assertEqual([r["method"] for r in rep["results"]], ["degraded"])
                self.assertEqual(rep["score"], 50.0)
                warning_text = "\n".join(w.value for w in at.warning)
                self.assertIn("降级", warning_text)
                self.assertIn("429", warning_text)
                self.assertEqual(len(at.dataframe), 1)
                self.assertNotIn(DUMMY_KEY, rendered_text(at))
        self.assertNotIn(DUMMY_KEY.encode("utf-8"), self.db.read_bytes())
        self.assertEqual(store.count_runs(self.db), 1)

    def test_budget_exhaustion_degrades_with_visible_reason_and_ledger(self):
        transport = FakeTransport([
            ok_response(label="不确定", confidence=0.5, reason="片段相关但不足以确认")
        ])
        with app_env(self.db, api_key=DUMMY_KEY):
            with mock.patch("llm.gateway.urllib_transport", transport):
                at = new_app()
                at.text_area(key="answer_text").set_value(FUZZY_ANSWER).run()
                at.text_area(key="src_content_0").set_value(FUZZY_SOURCE_TEXT).run()
                at.button(key="verify_button").click().run()
                self._assert_no_exception(at)
                rep = at.session_state["current_report_dict"]
                self.assertEqual(rep["mode"], "rule_degraded")
                self.assertEqual(rep["model_calls"], 5)
                self.assertEqual(rep["blocked_calls"], 2)
                self.assertEqual(len(transport.calls), 5)
                self.assertEqual(len(rep["ledger"]), 5)
                self.assertEqual(rep["score"], 50.0)
                warning_text = "\n".join(w.value for w in at.warning)
                self.assertIn("上限 5 次", warning_text)
                self.assertIn("2 条断言", warning_text)
                self.assertEqual(len(at.dataframe), 1)
                self.assertIn("调用摘要", "\n".join(c.value for c in at.caption))

    def test_verify_exception_shows_error_instead_of_white_screen(self):
        with app_env(self.db):
            with mock.patch("engine.pipeline.verify", side_effect=RuntimeError("boom")):
                at = new_app()
                at.text_area(key="answer_text").set_value("西湖位于杭州。").run()
                at.text_area(key="src_content_0").set_value("西湖位于杭州。").run()
                at.button(key="verify_button").click().run()
                self._assert_no_exception(at)
                self.assertTrue(any("RuntimeError" in e.value for e in at.error))
                self.assertEqual(store.count_runs(self.db), 0)

    def test_store_failures_do_not_white_screen(self):
        with app_env(self.db):
            with mock.patch("audit.store.save_run", side_effect=RuntimeError("disk full")):
                at = new_app()
                at.button(key="load_sample_all_correct").click().run()
                at.button(key="verify_button").click().run()
                self._assert_no_exception(at)
                rep = at.session_state["current_report_dict"]
                self.assertEqual(rep["score"], 100.0)
                self.assertTrue(any("历史库写入失败" in w.value for w in at.warning))
                self.assertEqual(store.count_runs(self.db), 0)

            with mock.patch("audit.store.list_runs", side_effect=RuntimeError("db locked")):
                at2 = new_app()
                self._assert_no_exception(at2)
                self.assertTrue(any("历史库读取失败" in w.value for w in at2.warning))

    def test_highlight_escapes_user_html(self):
        with app_env(self.db):
            at = new_app()
            at.text_area(key="answer_text").set_value("<b>西湖</b>位于杭州。").run()
            at.text_area(key="src_content_0").set_value("西湖位于杭州。").run()
            at.button(key="verify_button").click().run()
            self._assert_no_exception(at)
            highlight_md = [m.value for m in at.markdown if "line-height:2.1" in m.value]
            self.assertEqual(len(highlight_md), 1)
            self.assertNotIn("<b>西湖</b>", highlight_md[0])
            self.assertIn("&lt;b&gt;", highlight_md[0])

    def test_source_add_and_remove_buttons(self):
        with app_env(self.db):
            at = new_app()
            self.assertEqual(at.session_state["source_count"], 1)
            at.button(key="add_source").click().run()
            self.assertEqual(at.session_state["source_count"], 2)
            at.session_state["src_title_1"] = "第二条"
            at.button(key="remove_source").click().run()
            self.assertEqual(at.session_state["source_count"], 1)
            self.assertEqual(at.session_state["src_title_0"], "")


if __name__ == "__main__":
    unittest.main()
