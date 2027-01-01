"""批 4：answer-verify CLI 测试。

说明：全部用例使用 --rule-only / enable_model=False 或确定性规则输入，
不发起任何真实模型请求。CLI 通过 sdk_cli.main(argv) 直接调用。
"""

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from sdk_cli import EXIT_INPUT_ERROR, EXIT_OK, build_parser, main


def run_cli(argv):
    """运行 CLI，捕获 stdout/stderr，返回 (code, stdout, stderr)。"""
    out, err = io.StringIO(), io.StringIO()
    code = None
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
    except SystemExit as exc:  # argparse 出错路径
        code = exc.code
    return code, out.getvalue(), err.getvalue()


class TestFileInputMode(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        (self.dir / "answer.txt").write_text("西湖位于浙江省杭州市。西湖面积约6.38平方千米。", encoding="utf-8")
        (self.dir / "sources.txt").write_text(
            "西湖位于浙江省杭州市。西湖湖面面积约为6.38平方千米，平均水深约2.3米。\n"
            "---\n"
            "完全无关的另一条出处，用于测试多条出处切分。",
            encoding="utf-8",
        )

    def test_file_mode_human_summary(self):
        code, out, err = run_cli([
            "--answer-file", str(self.dir / "answer.txt"),
            "--sources-file", str(self.dir / "sources.txt"),
            "--rule-only",
        ])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("核查完成", out)
        self.assertIn("模式: 规则模式 (rule)", out)
        self.assertIn("有支撑 2 / 无支撑 0 / 矛盾 0 / 不确定 0", out)
        self.assertIn("逐句判定:", out)
        self.assertIn("无支撑」只表示出处里找不到依据", out)

    def test_file_mode_json_output(self):
        code, out, err = run_cli([
            "--answer-file", str(self.dir / "answer.txt"),
            "--sources-file", str(self.dir / "sources.txt"),
            "--rule-only", "--json",
        ])
        self.assertEqual(code, EXIT_OK, err)
        d = json.loads(out)
        self.assertEqual(d["score"], 100.0)
        self.assertEqual(d["mode"], "rule")
        self.assertEqual(len(d["sources"]), 2)

    def test_answer_file_without_sources_file(self):
        code, out, err = run_cli([
            "--answer-file", str(self.dir / "answer.txt"), "--rule-only",
        ])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("无支撑 2", out)  # 无出处 → 全部无支撑

    def test_sources_separator_splits_two(self):
        code, out, err = run_cli([
            "--answer-file", str(self.dir / "answer.txt"),
            "--sources-file", str(self.dir / "sources.txt"),
            "--rule-only", "--json",
        ])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(len(json.loads(out)["sources"]), 2)


class TestJsonInputMode(unittest.TestCase):
    def _run_stdin_json(self, payload, extra=None):
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload, ensure_ascii=False))
        try:
            return run_cli(["--rule-only", "--json"] + (extra or []))
        finally:
            sys.stdin = old

    def test_stdin_json_string_sources(self):
        code, out, err = self._run_stdin_json({
            "answer": "西湖位于浙江省杭州市。",
            "sources": ["西湖位于浙江省杭州市。"],
        })
        self.assertEqual(code, EXIT_OK, err)
        d = json.loads(out)
        self.assertEqual(d["score"], 100.0)
        self.assertEqual(d["mode"], "rule")

    def test_stdin_json_structured_sources(self):
        code, out, err = self._run_stdin_json({
            "answer": "西湖位于浙江省杭州市。",
            "sources": [{"title": "T", "content": "西湖位于浙江省杭州市。", "url": "https://example.com/a"}],
        })
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(json.loads(out)["sources"][0]["url"], "https://example.com/a")

    def test_stdin_json_enable_model_false_field(self):
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({
            "answer": "西湖位于浙江省杭州市。",
            "sources": ["西湖位于浙江省杭州市。"],
            "enable_model": False,
        }))
        try:
            code, out, err = run_cli(["--json"])  # 不加 --rule-only，靠 JSON 字段关闭模型
        finally:
            sys.stdin = old
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(json.loads(out)["mode"], "rule")

    def test_missing_answer_field(self):
        code, out, err = self._run_stdin_json({"sources": []})
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("answer", err)

    def test_sources_not_list(self):
        code, out, err = self._run_stdin_json({"answer": "x", "sources": "not-a-list"})
        self.assertEqual(code, EXIT_INPUT_ERROR)

    def test_top_level_not_object(self):
        old = sys.stdin
        sys.stdin = io.StringIO("[1,2,3]")
        try:
            code, out, err = run_cli(["--rule-only"])
        finally:
            sys.stdin = old
        self.assertEqual(code, EXIT_INPUT_ERROR)

    def test_invalid_json(self):
        old = sys.stdin
        sys.stdin = io.StringIO("{not json")
        try:
            code, out, err = run_cli(["--rule-only"])
        finally:
            sys.stdin = old
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("输入错误", err)


class TestInputErrors(unittest.TestCase):
    def test_empty_stdin(self):
        old = sys.stdin
        sys.stdin = io.StringIO("")
        try:
            code, out, err = run_cli([])
        finally:
            sys.stdin = old
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("输入错误", err)

    def test_missing_file(self):
        code, out, err = run_cli(["--answer-file", "no_such_file_xyz.txt"])
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("文件不存在", err)

    def test_empty_answer_file(self):
        with TemporaryDirectory() as td:
            p = Path(td) / "empty.txt"
            p.write_text("   \n", encoding="utf-8")
            code, out, err = run_cli(["--answer-file", str(p), "--rule-only"])
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("回答原文为空", err)

    def test_both_input_modes_rejected(self):
        code, out, err = run_cli(["--input", "a.json", "--answer-file", "b.txt"])
        self.assertEqual(code, EXIT_INPUT_ERROR)

    def test_max_model_calls_out_of_range(self):
        for bad in ("0", "6", "99"):
            code, out, err = run_cli(["--max-model-calls", bad])
            self.assertEqual(code, EXIT_INPUT_ERROR, bad)
            self.assertIn("1–5", err)

    def test_unknown_flag_is_input_error(self):
        code, out, err = run_cli(["--no-such-flag"])
        self.assertEqual(code, EXIT_INPUT_ERROR)


class TestParserShape(unittest.TestCase):
    def test_version_string(self):
        parser = build_parser()
        out = io.StringIO()
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(out):
            parser.parse_args(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("0.2.0", out.getvalue())

    def test_defaults(self):
        args = build_parser().parse_args([])
        self.assertFalse(args.json)
        self.assertFalse(args.rule_only)
        self.assertEqual(args.max_model_calls, 5)


if __name__ == "__main__":
    unittest.main()
