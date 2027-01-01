"""批 6：审计导出单元测试（JSON/CSV/CLI/隐私/只读）。

说明：生成历史记录用固定样本规则模式或测试内 Mock transport（假数据，非真实模型输出）。
"""

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from audit import export, store
from engine.pipeline import verify
from llm.gateway import Gateway
from models import Source

from tests.helpers import DUMMY_KEY, FakeTransport, ok_response
from tests.test_store import case_report


class AuditExportTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.db = self.dir / "history.db"

    def tearDown(self):
        self._tmp.cleanup()

    def _seed_three_runs(self):
        store.save_run(case_report("all_correct"), sample_id="all_correct", db_path=self.db)
        store.save_run(case_report("contains_fabrication"), sample_id="contains_fabrication", db_path=self.db)
        store.save_run(case_report("number_changed"), sample_id="number_changed", db_path=self.db)
        return store.list_runs(db_path=self.db)

    def test_json_export_roundtrip_fields_and_counts(self):
        rows = self._seed_three_runs()
        out = export.export_history_json(self.dir / "out.json", db_path=self.db)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], export.EXPORT_SCHEMA_VERSION)
        self.assertEqual(data["count"], 3)
        self.assertEqual(len(data["runs"]), 3)
        # 时间正序（id 升序）
        self.assertEqual([r["run_id"] for r in data["runs"]], [1, 2, 3])
        for rec in data["runs"]:
            self.assertEqual(set(rec.keys()), set(export.EXPORT_FIELDS))
        row2 = next(r for r in rows if r["id"] == 2)
        rec2 = next(r for r in data["runs"] if r["run_id"] == 2)
        self.assertEqual(rec2["score"], 66.7)
        self.assertEqual(rec2["mode"], "rule")
        self.assertEqual(rec2["model_calls"], 0)
        self.assertEqual(rec2["count_supported"], row2["count_supported"])
        self.assertEqual(rec2["count_unsupported"], row2["count_unsupported"])
        self.assertEqual(rec2["count_uncertain"], row2["count_uncertain"])
        self.assertEqual(rec2["count_contradicted"], row2["count_contradicted"])
        self.assertTrue(rec2["created_at"])  # created_at 字段存在且非空

    def test_csv_export_header_and_values(self):
        rows = self._seed_three_runs()
        out = export.export_history_csv(self.dir / "out.csv", db_path=self.db)
        text = out.read_text(encoding="utf-8-sig")
        reader = csv.DictReader(text.splitlines())
        self.assertEqual(reader.fieldnames, export.EXPORT_FIELDS)
        records = list(reader)
        self.assertEqual(len(records), 3)
        row3 = next(r for r in rows if r["id"] == 3)
        rec3 = next(r for r in records if r["run_id"] == "3")
        self.assertEqual(float(rec3["score"]), row3["score"])  # 改数字矛盾 = 0.0
        self.assertEqual(int(rec3["count_contradicted"]), row3["count_contradicted"])
        self.assertEqual(int(rec3["count_supported"]), row3["count_supported"])
        self.assertEqual(rec3["mode"], row3["mode"])

    def test_export_excludes_answer_text_and_key_material(self):
        # Mock transport 生成一条含账本与 Key 的报告；Mock 数据不是真实模型结果
        gw = Gateway(
            api_key=DUMMY_KEY,
            transport=FakeTransport([ok_response(label="不确定", confidence=0.5, reason="片段相关但不足以确认")]),
            retry_backoff=0,
        )
        answer = "西湖坐落于杭州。"
        report = verify(answer, [Source("S", "杭州有著名的西湖。")], gateway=gw)
        store.save_run(report, db_path=self.db)
        for suffix, maker in (
            ("json", export.export_history_json),
            ("csv", export.export_history_csv),
        ):
            path = self.dir / f"privacy.{suffix}"
            maker(path, db_path=self.db)
            raw = path.read_bytes()
            self.assertNotIn(DUMMY_KEY.encode("utf-8"), raw, suffix)
            for token in (b"Bearer", b"Authorization", b"ZHIPU_API_KEY", b"sk-"):
                self.assertNotIn(token, raw, suffix)
            text = raw.decode("utf-8-sig")
            self.assertNotIn("西湖坐落于杭州", text, suffix)  # 默认不导出回答正文
            self.assertNotIn("杭州有著名的西湖", text, suffix)  # 出处正文同样不导出

    def test_empty_db_export(self):
        store.init_db(self.db)
        out = export.export_history_json(self.dir / "empty.json", db_path=self.db)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["count"], 0)
        self.assertEqual(data["runs"], [])
        out_csv = export.export_history_csv(self.dir / "empty.csv", db_path=self.db)
        reader = csv.DictReader(out_csv.read_text(encoding="utf-8-sig").splitlines())
        self.assertEqual(reader.fieldnames, export.EXPORT_FIELDS)
        self.assertEqual(list(reader), [])

    def test_limit_exports_latest_n_in_chronological_order(self):
        self._seed_three_runs()
        out = export.export_history_json(self.dir / "limit.json", db_path=self.db, limit=2)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual([r["run_id"] for r in data["runs"]], [2, 3])

    def test_desc_order(self):
        self._seed_three_runs()
        out = export.export_history_json(self.dir / "desc.json", db_path=self.db, order="desc")
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual([r["run_id"] for r in data["runs"]], [3, 2, 1])
        with self.assertRaises(ValueError):
            export.export_history_json(self.dir / "bad.json", db_path=self.db, order=" sideways ")

    def test_export_is_read_only(self):
        self._seed_three_runs()
        before = store.count_runs(self.db)
        export.export_history_json(self.dir / "ro.json", db_path=self.db)
        export.export_history_csv(self.dir / "ro.csv", db_path=self.db)
        self.assertEqual(store.count_runs(self.db), before)

    def test_collect_records_normalizes_fields(self):
        self._seed_three_runs()
        records = export.collect_records(self.db)
        self.assertEqual(len(records), 3)
        for rec in records:
            self.assertEqual(set(rec.keys()), set(export.EXPORT_FIELDS))
            self.assertIsInstance(rec["run_id"], int)


class AuditExportCliTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.db = self.dir / "history.db"
        store.save_run(case_report("all_correct"), sample_id="all_correct", db_path=self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def _run_cli(self, *cli_args):
        return subprocess.run(
            [sys.executable, "-m", "audit.export", *cli_args],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )

    def test_cli_json_and_csv(self):
        out_json = self.dir / "cli.json"
        proc = self._run_cli("--format", "json", "--out", str(out_json), "--db", str(self.db))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("1 条记录", proc.stdout)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["runs"][0]["score"], 100.0)

        out_csv = self.dir / "cli.csv"
        proc = self._run_cli("--format", "csv", "--out", str(out_csv), "--db", str(self.db), "--limit", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = list(csv.DictReader(out_csv.read_text(encoding="utf-8-sig").splitlines()))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sample_id"], "all_correct")

    def test_cli_invalid_format_fails_with_input_error(self):
        proc = self._run_cli("--format", "xml", "--out", str(self.dir / "x.xml"), "--db", str(self.db))
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotEqual(proc.returncode, 1)  # 参数错误应归为输入错误类（argparse 退出码 2）

    def test_cli_missing_db_reports_input_error(self):
        proc = self._run_cli("--format", "json", "--out", str(self.dir / "y.json"),
                             "--db", str(self.dir / "no_such.db"))
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("历史库不存在", proc.stderr)


if __name__ == "__main__":
    unittest.main()
