"""批 5：MCP 服务器协议级与单元测试。

协议级测试通过官方 MCP Python SDK 客户端（stdio_client + ClientSession）真实
连接子进程服务器：列工具、调用两个工具、与 SDK 结果对账、无 Key 场景、日志隐私。

说明：所有核查调用均为 enable_model=False 或无 Key 环境，不发起任何真实模型请求。
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SAMPLES_PATH = PROJECT_ROOT / "samples" / "real_world_cases.json"


def _load_cases():
    with SAMPLES_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _env_without_key() -> dict:
    env = {k: v for k, v in os.environ.items() if k != "ZHIPU_API_KEY"}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _default_env() -> dict:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class McpSession:
    """真实 stdio MCP 客户端会话（子进程服务器）；服务器 stderr 捕获到临时文件。

    用法：``async with McpSession() as m: await m.call_tool(...)``；
    `m.call_tool` / `m.list_tools` 委托给内部 ClientSession，`m.log_text()` 读服务器 stderr。
    """

    def __init__(self, env: "dict | None" = None):
        self.env = env or _default_env()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.log_path = Path(self._tmpdir.name) / "server_stderr.log"
        self._errlog = None
        self._stdio = None
        self.session = None

    def __getattr__(self, name):
        # 未显式定义的方法/属性委托给内部 ClientSession（call_tool / list_tools / initialize ...）
        return getattr(self.session, name)

    async def __aenter__(self) -> "McpSession":
        self._errlog = open(self.log_path, "w", encoding="utf-8")
        params = StdioServerParameters(
            command=sys.executable, args=["mcp_server.py"],
            cwd=str(PROJECT_ROOT), env=self.env,
        )
        self._stdio = stdio_client(params, errlog=self._errlog)
        read, write = await self._stdio.__aenter__()
        self.session = ClientSession(read, write)
        await self.session.__aenter__()
        await self.session.initialize()
        return self

    async def __aexit__(self, *exc):
        try:
            await self.session.__aexit__(*exc)
        finally:
            await self._stdio.__aexit__(*exc)
            self._errlog.close()
            self._tmpdir.cleanup()

    def log_text(self) -> str:
        return self.log_path.read_text(encoding="utf-8")


def _result_payload(res) -> dict:
    """优先取 structured_content，否则解析 JSON 文本内容。

    兼容两种 mcp 库返回形态（Python 3.10 上装到的旧版 mcp 会把工具结构化
    输出包一层 {"result": ...}）：有包裹则解包，没有则直接用。
    见 mcp_server.unwrap_structured_payload。
    """
    from mcp_server import unwrap_structured_payload

    sc = getattr(res, "structured_content", None)
    if not isinstance(sc, dict):
        sc = json.loads(res.content[0].text)
    return unwrap_structured_payload(sc)


class McpServerTestCase(unittest.TestCase):
    """每个用例独立开一个真实协议会话（服务器启动约 0.5–1s，可接受）。"""

    def _run(self, coro_fn):
        return asyncio.run(coro_fn())

    def test_exactly_two_tools(self):
        async def _case():
            async with McpSession() as session:
                tools = await session.list_tools()
                return sorted(t.name for t in tools.tools)
        self.assertEqual(self._run(_case), ["explain_verdicts", "verify_answer"])

    def test_tool_descriptions_cover_contract(self):
        async def _case():
            async with McpSession() as session:
                tools = await session.list_tools()
                return {t.name: (t.description or "") for t in tools.tools}
        descs = self._run(_case)
        v = descs["verify_answer"]
        for token in ("enable_model", "无支撑", "矛盾", "不确定", "HTTP", "429", "降级", "mode"):
            self.assertIn(token, v, token)
        self.assertIn("不作为自动事实裁决", v)
        self.assertIn("无支撑 ≠ 错误", descs["explain_verdicts"])
        self.assertIn("verify_answer", descs["explain_verdicts"])

    def test_verify_result_structure_and_samples_match_sdk(self):
        from ai_answer_verifier import verify
        cases = _load_cases()

        async def _case():
            out = {}
            async with McpSession() as session:
                for case in cases:
                    res = await session.call_tool("verify_answer", {
                        "answer": case["answer"],
                        "sources": case["sources"],
                        "enable_model": False,
                    })
                    self.assertFalse(res.is_error)
                    out[case["id"]] = _result_payload(res)
            return out

        mcp_results = self._run(_case)
        self.assertEqual(set(mcp_results.keys()),
                         {"houmuwu_added_significance", "potala_four_values"})
        for case in cases:
            mcp_payload = mcp_results[case["id"]]
            for key in ("answer", "sources", "results", "score", "label_counts", "mode",
                        "mode_display", "model_calls", "blocked_calls", "budget_limit",
                        "ledger", "degrade_reason", "notes"):
                self.assertIn(key, mcp_payload)
            # 与 SDK 直接调用对账
            sdk_payload = verify(case["answer"], case["sources"], enable_model=False).to_dict()
            self.assertEqual(mcp_payload["score"], sdk_payload["score"], case["id"])
            self.assertEqual(mcp_payload["score"], 50.0, case["id"])
            self.assertEqual(mcp_payload["mode"], sdk_payload["mode"], case["id"])
            self.assertEqual(mcp_payload["model_calls"], sdk_payload["model_calls"], case["id"])
            self.assertEqual(
                [r["label"] for r in mcp_payload["results"]],
                [r["label"] for r in sdk_payload["results"]],
                case["id"],
            )
            self.assertEqual([r["label"] for r in mcp_payload["results"]],
                             ["有支撑", "无支撑"], case["id"])
            self.assertEqual(mcp_payload["label_counts"].get("矛盾", 0), 0, case["id"])

    def test_explain_verdicts_content(self):
        async def _case():
            async with McpSession() as session:
                res = await session.call_tool("explain_verdicts", {})
                self.assertFalse(res.is_error)
                return _result_payload(res)
        explain = self._run(_case)
        self.assertEqual(set(explain["verdicts"].keys()),
                         {"有支撑", "无支撑", "矛盾", "不确定"})
        self.assertIn("不等于这句话是错的", explain["verdicts"]["无支撑"])
        self.assertIn("「无支撑」≠「错误」", explain["key_point"])
        self.assertEqual(explain["score"]["weights"], {
            "有支撑": 1.0, "不确定": 0.5, "无支撑": 0.0, "矛盾": -1.0,
        })
        self.assertIn("max(0, avg)", explain["score"]["formula"])
        self.assertEqual(explain["model_calls"]["hard_limit"], 5)
        self.assertIn("不是「正确概率」", explain["score"]["disclaimer"])

    def test_no_key_rule_mode_callable(self):
        # 无 Key 环境下仍请求模型增强（enable_model=True），必须降级规则模式且 0 调用
        async def _case():
            async with McpSession(env=_env_without_key()) as session:
                res = await session.call_tool("verify_answer", {
                    "answer": "西湖位于浙江省杭州市。",
                    "sources": ["西湖位于浙江省杭州市。"],
                    "enable_model": True,
                })
                self.assertFalse(res.is_error)
                return _result_payload(res)
        payload = self._run(_case)
        self.assertEqual(payload["mode"], "rule")
        self.assertEqual(payload["model_calls"], 0)
        self.assertEqual(payload["blocked_calls"], 0)
        self.assertTrue(any("ZHIPU_API_KEY" in n for n in payload["notes"]))
        self.assertEqual(payload["score"], 100.0)

    def test_invalid_sources_rejected_at_protocol(self):
        async def _case():
            async with McpSession() as session:
                res = await session.call_tool("verify_answer", {
                    "answer": "abc", "sources": "wrong-type",
                })
                return res.is_error, res.content[0].text
        is_error, text = self._run(_case)
        self.assertTrue(is_error)
        # 协议层 schema 校验错误不回显用户输入内容
        self.assertNotIn("abc", text)

    def test_server_log_privacy(self):
        secret_sentence = "布达拉宫位于西藏拉萨红山之上"

        async def _case(session):
            await session.call_tool("verify_answer", {
                "answer": secret_sentence + "，海拔约3700米。",
                "sources": ["布达拉宫位于西藏拉萨红山之上，海拔约3700米。"],
                "enable_model": False,
            })
            await session.call_tool("explain_verdicts", {})

        async def _run():
            async with McpSession(env=_env_without_key()) as session:
                await _case(session)
                return session.log_text()

        log_text = self._run(_run)
        # 只记长度与计数，不回显完整用户输入
        self.assertIn("answer_len=", log_text)
        self.assertIn("verify_answer:", log_text)
        self.assertNotIn(secret_sentence, log_text)
        self.assertNotIn("海拔约3700米", log_text)
        # 不含 Key 材质
        self.assertNotIn("Bearer", log_text)
        self.assertNotIn("ZHIPU_API_KEY", log_text)
        self.assertNotIn("sk-", log_text)


class McpServerUnitTestCase(unittest.TestCase):
    """不经协议直接调用工具实现（输入校验分支）。"""

    def test_invalid_answer_returns_error_dict(self):
        from mcp_server import verify_answer_tool
        out = verify_answer_tool(123, ["x"], enable_model=False)
        self.assertIn("error", out)
        self.assertIn("answer", out["error"])

    def test_invalid_sources_returns_error_dict(self):
        from mcp_server import verify_answer_tool
        out = verify_answer_tool("abc", [{"title": "no content"}], enable_model=False)
        self.assertIn("error", out)
        self.assertIn("content", out["error"])

    def test_explain_verdicts_tool_shape(self):
        from mcp_server import explain_verdicts_tool
        out = explain_verdicts_tool()
        self.assertEqual(len(out["verdicts"]), 4)
        self.assertEqual(out["model_calls"]["hard_limit"], 5)


if __name__ == "__main__":
    unittest.main()
