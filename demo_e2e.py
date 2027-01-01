"""端到端演示（批 6）：Agent 回答 → SDK 核查 → MCP 核查 → 审计导出，一条命令跑通。

流程：
  1. 模拟 Agent 产出的两组回答（取自 samples/real_world_cases.json，与测试同一数据源），
     用 SDK `verify()` 规则模式核查并写入演示历史库；
  2. 用 MCP 客户端（官方 SDK，stdio 子进程）真实连接本仓库 mcp_server.py，
     调用 verify_answer 核查第二组回答，与 SDK 结果对账后同样写入历史库；
     未安装 mcp 包时跳过此段并如实提示（其余步骤照常）；
  3. 【仅当环境变量 ZHIPU_API_KEY 存在且未加 --rule-only】封顶演示：一个 3 句回答 +
     max_model_calls=2，展示「第 3 句被预算阻塞 → rule_degraded」；会发起 **2 次真实
     模型调用**（免费档）。无 Key 时跳过并明示，不冒充；
  4. 用 audit.export 把演示历史导出为 JSON + CSV，当场读回核对字段与计数，
     并检查导出文件不含 Key 材质。

输出末尾的摘要块可直接截图放进 README。演示全程使用独立的演示历史库
（默认 data/demo/ 下），不读写页面默认历史 data/audit_history.db。
每次运行先清空演示目录，结果只反映本次运行。

用法：
    python demo_e2e.py                    # 完整演示（有 Key 时含封顶演示）
    python demo_e2e.py --rule-only        # 强制纯规则模式，0 次模型调用
    python demo_e2e.py --out-dir PATH     # 指定演示输出目录（默认 data/demo）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from ai_answer_verifier import verify
from audit import export, store
from config import API_KEY_ENV
from models import VerifyReport

REAL_CASES_PATH = PROJECT_ROOT / "samples" / "real_world_cases.json"

# 封顶演示素材：三句均为「相似度达标但规则判不清」的改写断言（实测相似度
# 0.565 / 0.608 / 0.375，规则模式全标不确定），配合 max_model_calls=2 可靠触发预算阻塞。
CAP_ANSWER = "该湖的湖面面积大约为6.38平方千米。这片湖的平均水深约为2.3米。湖里散布着三座小岛。"
CAP_SOURCES: List[Dict[str, str]] = [
    {"title": "湖泊简介", "content": "湖面面积约6.38平方千米，平均水深约2.3米，湖中有三座小岛。", "url": ""}
]
CAP_BUDGET = 2  # 封顶演示的模型 HTTP 尝试上限（第 3 句会被阻塞，真实调用 2 次）


def _load_real_cases() -> List[Dict[str, Any]]:
    with REAL_CASES_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _env_without_key() -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != API_KEY_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def step_sdk(out: List[str], cases: List[Dict[str, Any]], db_path: Path) -> None:
    """步骤 1：SDK 规则模式核查两组真实场景样本并入库。"""
    print("-" * 64)
    print("步骤 1/4  SDK 核查（规则模式，0 次网络请求）")
    for case in cases:
        report = verify(case["answer"], case["sources"], enable_model=False)
        run_id = store.save_run(
            report,
            sample_id=case["id"],
            sample_name=f'{case["name"]}（SDK·规则模式）',
            db_path=db_path,
        )
        counts = report.label_counts
        print(f"  #{run_id} [{case['name']}] 分数 {report.score} | "
              f"有支撑 {counts.get('有支撑', 0)} / 无支撑 {counts.get('无支撑', 0)} / "
              f"矛盾 {counts.get('矛盾', 0)} / 不确定 {counts.get('不确定', 0)} | "
              f"模式 {report.mode} | 调用 {report.model_calls}/{report.budget_limit}")
        out.append(("sdk", case["id"], report))


def step_mcp(out: List[str], cases: List[Dict[str, Any]], db_path: Path, stderr_log: Path) -> bool:
    """步骤 2：MCP 客户端真实连接服务器核查第二组样本并入库。返回是否执行。"""
    print("-" * 64)
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp_server import unwrap_structured_payload
    except ImportError:
        print("步骤 2/4  MCP 核查：未安装 mcp 包，跳过"
              "（安装：pip install \"ai-answer-verifier[mcp]\"；其余步骤照常）")
        return False

    case = cases[1]  # 布达拉宫：四类价值
    sdk_report = next(rep for _, cid, rep in out if cid == case["id"])

    async def _run() -> Dict[str, Any]:
        errlog = open(stderr_log, "w", encoding="utf-8")
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(PROJECT_ROOT / "mcp_server.py")],
            cwd=str(PROJECT_ROOT),
            env=_env_without_key(),  # 演示用规则模式，不向子进程传 Key
        )
        stdio = stdio_client(params, errlog=errlog)
        try:
            read, write = await stdio.__aenter__()
            session = ClientSession(read, write)
            try:
                await session.__aenter__()
                await session.initialize()
                tools = await session.list_tools()
                tool_names = sorted(t.name for t in tools.tools)
                res = await session.call_tool("verify_answer", {
                    "answer": case["answer"],
                    "sources": case["sources"],
                    "enable_model": False,
                })
                payload = getattr(res, "structured_content", None)
                if not isinstance(payload, dict):
                    payload = json.loads(res.content[0].text)
                # 兼容旧版 mcp 库的 {"result": ...} 包裹形态（CI 3.10 发现）
                payload = unwrap_structured_payload(payload)
                return {"tools": tool_names, "payload": payload, "is_error": res.is_error}
            finally:
                await session.__aexit__(None, None, None)
        finally:
            await stdio.__aexit__(None, None, None)
            errlog.close()

    print("步骤 2/4  MCP 核查（stdio 子进程真实连接，规则模式）")
    result = asyncio.run(_run())
    if result["is_error"]:
        raise RuntimeError("MCP verify_answer 返回协议级错误")
    payload = result["payload"]
    report = VerifyReport.from_dict(payload)
    mcp_labels = [r["label"] for r in payload["results"]]
    sdk_labels = [r.label for r in sdk_report.results]
    match = (payload["score"] == sdk_report.score and mcp_labels == sdk_labels)
    run_id = store.save_run(
        report,
        sample_id=case["id"],
        sample_name=f'{case["name"]}（MCP·规则模式）',
        db_path=db_path,
    )
    counts = report.label_counts
    print(f"  工具列表：{result['tools']}")
    print(f"  #{run_id} [{case['name']}] 分数 {report.score} | "
          f"有支撑 {counts.get('有支撑', 0)} / 无支撑 {counts.get('无支撑', 0)} / "
          f"矛盾 {counts.get('矛盾', 0)} / 不确定 {counts.get('不确定', 0)} | "
          f"模式 {report.mode} | 调用 {report.model_calls}/{report.budget_limit}")
    print(f"  与 SDK 对账：分数 {'一致' if match else '不一致'}"
          f"{'，逐句判定一致' if mcp_labels == sdk_labels else '，判定不一致！'}")
    if not match:
        raise RuntimeError("MCP 结果与 SDK 不一致，演示终止")
    out.append(("mcp", case["id"], report))
    return True


def step_budget_cap(out: List[str], db_path: Path, rule_only: bool) -> None:
    """步骤 3：有 Key 时演示单次核查调用封顶（2 次真实调用）；无 Key 如实跳过。"""
    print("-" * 64)
    has_key = bool(os.environ.get(API_KEY_ENV, "").strip())
    if rule_only or not has_key:
        reason = "已加 --rule-only" if rule_only else f"未配置环境变量 {API_KEY_ENV}"
        print(f"步骤 3/4  调用封顶演示：{reason}，跳过模型演示（本次 0 次模型调用）")
        return
    print(f"步骤 3/4  调用封顶演示（真实模型调用：3 句模糊改写断言 + max_model_calls={CAP_BUDGET}）")
    report = verify(CAP_ANSWER, CAP_SOURCES, enable_model=True, max_model_calls=CAP_BUDGET)
    run_id = store.save_run(
        report,
        sample_id="budget_cap_demo",
        sample_name="封顶演示（SDK·模型模式）",
        db_path=db_path,
    )
    counts = report.label_counts
    print(f"  #{run_id} 封顶演示 分数 {report.score} | "
          f"有支撑 {counts.get('有支撑', 0)} / 无支撑 {counts.get('无支撑', 0)} / "
          f"矛盾 {counts.get('矛盾', 0)} / 不确定 {counts.get('不确定', 0)}")
    print(f"  封顶生效：HTTP 尝试 {report.model_calls}（上限 {report.budget_limit}），"
          f"被阻塞断言 {report.blocked_calls} 条，模式 {report.mode}")
    if report.degrade_reason:
        print(f"  降级原因：{report.degrade_reason}")
    out.append(("model", "budget_cap_demo", report))


def step_export(db_path: Path, out_dir: Path) -> Dict[str, Any]:
    """步骤 4：导出 JSON+CSV 并当场读回核对字段、计数与隐私。"""
    print("-" * 64)
    json_path = out_dir / "demo_audit_export.json"
    csv_path = out_dir / "demo_audit_export.csv"
    export.export_history_json(json_path, db_path=db_path)
    export.export_history_csv(csv_path, db_path=db_path)

    summary_rows = store.list_runs(limit=store.count_runs(db_path), db_path=db_path)
    json_records = export._read_exported(json_path)
    csv_records = export._read_exported(csv_path)

    # 字段核对：条数一致、字段齐全、逐条四类计数与总分对得上
    fields_ok = all(set(rec.keys()) == set(export.EXPORT_FIELDS) for rec in json_records)
    counts_ok = len(json_records) == len(csv_records) == len(summary_rows)
    detail_ok = True
    for rec, row in zip(json_records, sorted(summary_rows, key=lambda r: r["id"])):
        detail_ok &= (
            rec["run_id"] == row["id"]
            and rec["score"] == float(row["score"])
            and rec["mode"] == row["mode"]
            and rec["count_supported"] == row["count_supported"]
            and rec["count_uncertain"] == row["count_uncertain"]
            and rec["count_unsupported"] == row["count_unsupported"]
            and rec["count_contradicted"] == row["count_contradicted"]
            and rec["model_calls"] == row["model_calls"]
        )
    for rec, crow in zip(json_records, csv_records):
        detail_ok &= (
            rec["run_id"] == int(crow["run_id"])
            and rec["score"] == float(crow["score"])
            and rec["count_supported"] == int(crow["count_supported"])
            and rec["count_contradicted"] == int(crow["count_contradicted"])
        )

    # 隐私核对：导出文件不含 Key 材质
    privacy_ok = True
    for path in (json_path, csv_path):
        text = path.read_text(encoding="utf-8-sig").lower()
        privacy_ok &= not any(tok in text for tok in ("zhipu_api_key", "bearer", "authorization", "sk-"))

    print("步骤 4/4  审计导出与核对")
    print(f"  JSON：{json_path}（{len(json_records)} 条 × {len(export.EXPORT_FIELDS)} 字段）")
    print(f"  CSV ：{csv_path}（{len(csv_records)} 条，表头 {len(export.EXPORT_FIELDS)} 列，UTF-8 带 BOM）")
    print(f"  字段核对：{'全部一致' if (fields_ok and counts_ok and detail_ok) else '不一致！'}"
          f" | 隐私检查：{'通过（不含 Key 材质）' if privacy_ok else '不通过！'}")
    if not (fields_ok and counts_ok and detail_ok):
        raise RuntimeError("导出字段核对失败，演示终止")
    if not privacy_ok:
        raise RuntimeError("导出隐私检查失败，演示终止")
    return {
        "json_path": json_path,
        "csv_path": csv_path,
        "records": json_records,
        "fields_ok": fields_ok and counts_ok and detail_ok,
        "privacy_ok": privacy_ok,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python demo_e2e.py", description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", default=str(PROJECT_ROOT / "data" / "demo"), help="演示输出目录（默认 data/demo）")
    parser.add_argument("--rule-only", action="store_true", help="强制纯规则模式，0 次模型调用")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "demo_audit_history.db"
    stderr_log = out_dir / "mcp_server_stderr.log"
    # 可复现：清掉上次演示产物
    for stale in (db_path, stderr_log,
                  out_dir / "demo_audit_export.json", out_dir / "demo_audit_export.csv"):
        if stale.exists():
            stale.unlink()

    has_key = bool(os.environ.get(API_KEY_ENV, "").strip())
    print("=" * 64)
    print("AI 回答核查器 · 端到端演示")
    print(f"工作目录：{out_dir}（演示专用历史库，不读写页面默认历史）")
    print(f"模型 Key：{'已配置（存在性检查，不读取值）' if has_key else '未配置（规则模式）'}")
    print("=" * 64)

    cases = _load_real_cases()
    done: List[tuple] = []
    step_sdk(done, cases, db_path)
    mcp_ran = step_mcp(done, cases, db_path, stderr_log)
    step_budget_cap(done, db_path, args.rule_only)
    export_result = step_export(db_path, out_dir)

    # ---------- 可截图摘要 ----------
    print("=" * 64)
    print("端到端演示完成 · 摘要")
    print("=" * 64)
    total_real_calls = sum(rep.model_calls for _, _, rep in done)
    total_blocked = sum(rep.blocked_calls for _, _, rep in done)
    modes = "、".join(dict.fromkeys(rep.mode for _, _, rep in done))
    for kind, cid, rep in done:
        name = {"sdk": "SDK", "mcp": "MCP", "model": "SDK"}.get(kind, kind)
        print(f"  [{name}] {cid:<26} 分数 {rep.score:>5} | 模式 {rep.mode:<14} | "
              f"调用 {rep.model_calls}（阻塞 {rep.blocked_calls}）/ 预算 {rep.budget_limit}")
    print(f"  核查记录：{len(done)} 条（MCP 段{'已执行' if mcp_ran else '未执行：未安装 mcp 包'}）")
    print(f"  本次真实模型调用：{total_real_calls} 次（阻塞 {total_blocked} 条）"
          + ("，全部走单次核查 ≤5 次封顶" if total_real_calls else "，规则模式 0 次网络请求"))
    print(f"  实际模式：{modes}")
    print(f"  审计导出：JSON + CSV 各 1 份，{len(export_result['records'])} 条 × "
          f"{len(export.EXPORT_FIELDS)} 字段，字段核对{'通过' if export_result['fields_ok'] else '失败'}，"
          f"隐私检查{'通过' if export_result['privacy_ok'] else '失败'}")
    print(f"  导出文件：{export_result['json_path']}")
    print(f"            {export_result['csv_path']}")
    print("  判定口径：无支撑 = 出处里找不到依据，不等于断言为假；分数不是正确概率")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
