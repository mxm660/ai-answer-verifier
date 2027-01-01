"""命令行演示：运行三组固定样本，打印逐句判定、分数、模式与账本摘要。

用法：
  python cli.py                     # 跑全部 3 组样本（有 ZHIPU_API_KEY 则模型辅助，无则规则模式）
  python cli.py --sample all_correct
  python cli.py --rule-only         # 强制规则模式，不发起任何网络请求
  python cli.py --json              # 输出结构化 JSON
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional, Tuple

from engine.pipeline import verify
from models import Source, VerifyReport
from samples.loader import load_cases


def _format_ledger(report: VerifyReport) -> List[str]:
    if not report.ledger:
        return ["账本: 本次核查 0 次 HTTP 尝试（未调用模型）"]
    lines = [f"账本: 共 {report.model_calls} 次 HTTP 尝试（预算上限 {report.budget_limit}）"]
    for e in report.ledger:
        tokens = ""
        if e.prompt_tokens is not None or e.completion_tokens is not None:
            tokens = f" tokens={e.prompt_tokens}/{e.completion_tokens}/{e.total_tokens}"
        http = f" http={e.http_status}" if e.http_status is not None else ""
        detail = f" detail={e.detail}" if e.detail else ""
        lines.append(
            f"  - seq={e.seq} purpose={e.purpose} attempt={e.attempt} status={e.status}"
            f"{http} latency={e.latency_ms}ms model={e.model}{tokens}{detail}"
        )
    return lines


def print_case(case: Dict[str, Any], report: VerifyReport, labels_match: bool, score_match: bool) -> None:
    print("=" * 72)
    print(f"样本: {case['name']} ({case['id']})")
    print(f"说明: {case.get('description', '')}")
    print(f"模式: {report.mode_display} [{report.mode}]  分数: {report.score:.1f}  "
          f"(平均权重 {report.average_weight})  模型尝试: {report.model_calls}/{report.budget_limit}  "
          f"被阻塞调用: {report.blocked_calls}")
    if report.degrade_reason:
        print(f"降级原因: {report.degrade_reason}")
    print(f"分项: {report.label_counts.get('有支撑', 0)} 有支撑 / "
          f"{report.label_counts.get('不确定', 0)} 不确定 / "
          f"{report.label_counts.get('无支撑', 0)} 无支撑 / "
          f"{report.label_counts.get('矛盾', 0)} 矛盾")
    for r in report.results:
        print(f"[{r.index + 1}] {r.label} (置信度 {r.confidence:.2f}, 方式 {r.method}) {r.claim.text}")
        print(f"    理由: {r.reason}")
        if r.snippets:
            for s in r.snippets:
                preview = s.text if len(s.text) <= 80 else s.text[:80] + "…"
                print(f"    命中(相似度 {s.score:.2f}, 出处《{s.source_title}》偏移 {s.start}-{s.end}): {preview}")
        else:
            print(f"    命中: 无（最高相似度 {r.retrieval_max_score:.2f}）")
    expected = case.get("expected_labels", [])
    actual = [r.label for r in report.results]
    print(f"期望标签: {expected}")
    print(f"实际标签: {actual}  -> 标签一致: {'是' if labels_match else '否'}；"
          f"期望分数: {case.get('expected_score')} -> 分数一致: {'是' if score_match else '否'}")
    for note in report.notes:
        print(f"备注: {note}")
    for line in _format_ledger(report):
        print(line)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AI 回答核查器 · 批 1 命令行演示")
    parser.add_argument("--sample", default="all", help="样本 id（all_correct / contains_fabrication / number_changed）或 all")
    parser.add_argument("--rule-only", action="store_true", help="强制规则模式，不发起模型请求")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    cases = load_cases()
    if args.sample != "all":
        cases = [c for c in cases if c.get("id") == args.sample]
        if not cases:
            print(f"未找到样本: {args.sample}", file=sys.stderr)
            return 2

    all_ok = True
    json_cases: List[Dict[str, Any]] = []
    for case in cases:
        sources = [Source.from_dict(s) for s in case.get("sources", [])]
        # 每次 verify 独立构造 Gateway（独立预算 5 次）；--rule-only 强制不调用模型
        report = verify(case.get("answer", ""), sources, enable_model=not args.rule_only)
        actual = [r.label for r in report.results]
        expected = list(case.get("expected_labels", []))
        labels_match = actual == expected
        score_match = (case.get("expected_score") is None) or (abs(report.score - float(case["expected_score"])) < 1e-6)
        ok = labels_match and score_match
        all_ok = all_ok and ok
        if args.json:
            json_cases.append({
                "case_id": case.get("id"),
                "name": case.get("name"),
                "expected_labels": expected,
                "actual_labels": actual,
                "labels_match": labels_match,
                "expected_score": case.get("expected_score"),
                "actual_score": report.score,
                "score_match": score_match,
                "report": report.to_dict(),
            })
        else:
            print_case(case, report, labels_match, score_match)

    if args.json:
        print(json.dumps({"all_expected_match": all_ok, "cases": json_cases}, ensure_ascii=False, indent=2))
    else:
        print("=" * 72)
        print("样本期望核对总结:", "全部通过" if all_ok else "存在不一致")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
