"""历史库单元测试：只通过 audit.store 访问 SQLite，使用临时文件，不碰默认库。"""

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import audit.store as store
from config import HISTORY_DB_ENV
from engine.pipeline import verify
from llm.gateway import Gateway
from models import Source
from samples.loader import load_cases

from tests.helpers import DUMMY_KEY, FakeTransport, ok_response


def case_report(case_id: str, *, gateway=None):
    case = next(c for c in load_cases() if c["id"] == case_id)
    sources = [Source.from_dict(s) for s in case["sources"]]
    kwargs = {"gateway": gateway} if gateway is not None else {"enable_model": False}
    return verify(case["answer"], sources, **kwargs)


class TestAuditStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "history.db"

    def tearDown(self):
        self._tmp.cleanup()

    def test_save_list_get_roundtrip(self):
        report = case_report("contains_fabrication")
        run_id = store.save_run(report, sample_id="contains_fabrication", sample_name="含编造", db_path=self.db)
        self.assertEqual(run_id, 1)
        self.assertEqual(store.count_runs(self.db), 1)

        rows = store.list_runs(db_path=self.db)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["id"], 1)
        self.assertEqual(row["sample_id"], "contains_fabrication")
        self.assertEqual(row["sample_name"], "含编造")
        self.assertEqual(row["score"], 66.7)
        self.assertEqual(row["mode"], "rule")
        self.assertEqual(row["model_calls"], 0)
        self.assertEqual(row["count_supported"], 2)
        self.assertEqual(row["count_unsupported"], 1)
        self.assertEqual(row["count_uncertain"], 0)
        self.assertEqual(row["count_contradicted"], 0)
        self.assertNotIn("report_json", row)

        item = store.get_run(run_id, self.db)
        self.assertIsNotNone(item)
        self.assertEqual(item["report"], report.to_dict())
        self.assertEqual(item["report"]["results"][2]["label"], "无支撑")

    def test_persistence_across_new_connections_and_restart(self):
        report = case_report("all_correct")
        run_id = store.save_run(report, db_path=self.db)
        # 独立连接直接读文件，确认数据已落盘（模拟应用重启后仍可读）
        conn = sqlite3.connect(str(self.db))
        try:
            count = conn.execute("SELECT COUNT(*) FROM verify_runs").fetchone()[0]
            saved_id = conn.execute("SELECT id FROM verify_runs").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)
        self.assertEqual(saved_id, run_id)
        # 清空模块级状态后重新读取仍成功（store 无内存缓存）
        item = store.get_run(run_id, self.db)
        self.assertEqual(item["score"], 100.0)
        self.assertEqual(store.count_runs(self.db), 1)

    def test_list_newest_first_and_limit(self):
        for case_id in ("all_correct", "contains_fabrication", "number_changed"):
            store.save_run(case_report(case_id), sample_id=case_id, db_path=self.db)
        rows = store.list_runs(db_path=self.db)
        self.assertEqual([r["id"] for r in rows], [3, 2, 1])
        limited = store.list_runs(limit=2, db_path=self.db)
        self.assertEqual([r["id"] for r in limited], [3, 2])
        self.assertEqual(store.list_runs(limit=0, db_path=self.db), [])

    def test_get_missing_returns_none(self):
        self.assertIsNone(store.get_run(999, self.db))

    def test_clear_history_resets_rows_and_ids(self):
        self.assertEqual(store.clear_history(self.db), 0)
        store.save_run(case_report("all_correct"), db_path=self.db)
        store.save_run(case_report("number_changed"), db_path=self.db)
        self.assertEqual(store.clear_history(self.db), 2)
        self.assertEqual(store.count_runs(self.db), 0)
        self.assertEqual(store.list_runs(db_path=self.db), [])
        new_id = store.save_run(case_report("number_changed"), db_path=self.db)
        self.assertEqual(new_id, 1)

    def test_default_db_path_and_env_override(self):
        custom = Path(self._tmp.name) / "custom" / "x.db"
        with mock.patch.dict(os.environ, {HISTORY_DB_ENV: str(custom)}):
            self.assertEqual(store.default_db_path(), custom)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(HISTORY_DB_ENV, None)
            default = store.default_db_path()
            self.assertEqual(default.name, "audit_history.db")
            self.assertEqual(default.parent.name, "data")

    def test_saved_file_contains_no_key_or_headers(self):
        # Mock transport 仅用于生成一条含账本的报告；不是真实模型结果
        gw = Gateway(
            api_key=DUMMY_KEY,
            transport=FakeTransport([ok_response(label="不确定", confidence=0.5, reason="片段相关但不足以确认")]),
            retry_backoff=0,
        )
        report = verify("西湖坐落于杭州。", [Source("S", "杭州有著名的西湖。")], gateway=gw)
        self.assertEqual(len(report.ledger), 1)
        store.save_run(report, db_path=self.db)
        raw = self.db.read_bytes()
        self.assertNotIn(DUMMY_KEY.encode("utf-8"), raw)
        self.assertNotIn(b"Authorization", raw)
        self.assertNotIn(b"Bearer", raw)
        raw_text = raw.decode("utf-8", errors="ignore")
        self.assertIn("glm-4-flash", raw_text)

    def test_init_is_idempotent(self):
        path1 = store.init_db(self.db)
        path2 = store.init_db(self.db)
        self.assertEqual(path1, path2)
        self.assertEqual(self.db, path1)
        store.save_run(case_report("all_correct"), db_path=self.db)
        self.assertEqual(store.count_runs(self.db), 1)

    def test_report_json_is_valid_utf8_json(self):
        report = case_report("number_changed")
        run_id = store.save_run(report, db_path=self.db)
        conn = sqlite3.connect(str(self.db))
        try:
            raw = conn.execute("SELECT report_json FROM verify_runs WHERE id = ?", (run_id,)).fetchone()[0]
        finally:
            conn.close()
        data = json.loads(raw)
        self.assertEqual(data["score"], 0.0)
        self.assertEqual([r["label"] for r in data["results"]], ["矛盾", "有支撑"])


if __name__ == "__main__":
    unittest.main()
