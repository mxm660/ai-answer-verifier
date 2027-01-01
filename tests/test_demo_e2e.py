"""批 6：端到端演示脚本测试。

以子进程真实运行 demo_e2e.py（无 Key 环境，0 次真实模型调用），
核对退出码、步骤输出、历史库条数与导出文件。
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

try:
    import mcp  # noqa: F401
    MCP_AVAILABLE = True
except ImportError:
    MCP_AVAILABLE = False


class DemoE2ETestCase(unittest.TestCase):
    def test_demo_run_without_key(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            out_dir = Path(tmp.name) / "demo_out"
            env = {k: v for k, v in os.environ.items() if k != "ZHIPU_API_KEY"}
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, "demo_e2e.py", "--out-dir", str(out_dir)],
                cwd=str(PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=180,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            stdout = proc.stdout
            # 关键步骤与结论可见
            for token in ("步骤 1/4", "SDK 核查", "审计导出与核对",
                          "端到端演示完成", "无支撑 = 出处里找不到依据"):
                self.assertIn(token, stdout, token)
            self.assertIn(f"未配置环境变量 {'ZHIPU_API_KEY'}，跳过模型演示", stdout)
            self.assertNotIn("Bearer", stdout)
            self.assertNotIn("sk-", stdout)

            # 演示历史库：SDK 两组 + MCP 一组（若 mcp 可用）
            sys.path.insert(0, str(PROJECT_ROOT))
            from audit import store
            db = out_dir / "demo_audit_history.db"
            expected_runs = 3 if MCP_AVAILABLE else 2
            self.assertEqual(store.count_runs(db), expected_runs)
            rows = store.list_runs(db_path=db)
            self.assertTrue(all(r["mode"] == "rule" for r in rows))
            self.assertTrue(all(r["model_calls"] == 0 for r in rows))
            names = {r["sample_name"] for r in rows}
            self.assertIn("后母戊鼎：模型自加意义（SDK·规则模式）", names)
            if MCP_AVAILABLE:
                self.assertIn("布达拉宫：四类价值（MCP·规则模式）", names)

            # 导出文件与条数
            export_json = out_dir / "demo_audit_export.json"
            data = json.loads(export_json.read_text(encoding="utf-8"))
            self.assertEqual(data["count"], expected_runs)
            self.assertTrue((out_dir / "demo_audit_export.csv").exists())
            self.assertIn("字段核对：全部一致", stdout)
            self.assertIn("隐私检查：通过", stdout)

            # 两组真实样本判定与既有验收一致
            runs_by_id = {r["sample_id"]: r for r in rows}
            self.assertEqual(runs_by_id["houmuwu_added_significance"]["score"], 50.0)
            self.assertEqual(runs_by_id["potala_four_values"]["score"], 50.0)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
