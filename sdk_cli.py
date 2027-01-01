"""answer-verify 命令行入口（SDK 随附）。

输入方式（二选一）：
1. JSON 输入：``--input FILE``（FILE 为 ``-`` 时读标准输入）；
   未给出任何输入参数时也默认从标准输入读 JSON。
   JSON 结构：{"answer": str, "sources": [str 或 {"title","content","url"}],
   "enable_model": bool（可选，默认 true）}。
2. 纯文本输入：``--answer-file FILE`` + ``--sources-file FILE``
   （两者均可为 ``-`` 表示标准输入；出处文件中用只含 ``---`` 的行分隔多条出处）。

输出：默认人类可读摘要；``--json`` 输出完整结构化报告（与 SDK ``to_dict`` 一致）。

退出码：0 = 核查完成（判定结果好坏不影响退出码）；
2 = 输入错误（缺回答、空回答、文件不存在、JSON 不合法、参数非法等）；
1 = 未预期的内部错误。

Key 只从环境变量 ZHIPU_API_KEY 读取；本命令不打印 Key，也不打印含 Key 的任何内容。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    from ai_answer_verifier import MAX_MODEL_CALLS_LIMIT, verify
    from models import (
        LABEL_CONTRADICTED,
        LABEL_SUPPORTED,
        LABEL_UNCERTAIN,
        LABEL_UNSUPPORTED,
        VerifyReport,
    )
except ImportError:  # 允许在仓库根目录直接运行 python sdk_cli.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ai_answer_verifier import MAX_MODEL_CALLS_LIMIT, verify
    from models import (
        LABEL_CONTRADICTED,
        LABEL_SUPPORTED,
        LABEL_UNCERTAIN,
        LABEL_UNSUPPORTED,
        VerifyReport,
    )

__all__ = ["main", "build_parser", "load_input"]

EXIT_OK = 0
EXIT_INTERNAL_ERROR = 1
EXIT_INPUT_ERROR = 2
SOURCES_SEPARATOR = "---"


class InputError(Exception):
    """输入不合法；被 main 捕获后以退出码 2 结束。"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="answer-verify",
        description="AI 回答核查器 CLI：核查一段回答在给定出处中的支撑情况。",
        epilog=(
            '输入示例：echo \'{"answer":"西湖坐落于杭州。","sources":["杭州有著名的西湖。"]}\' '
            "| answer-verify --rule-only"
        ),
    )
    parser.add_argument("--version", action="version", version="answer-verify 0.2.0")
    parser.add_argument(
        "--input", metavar="FILE",
        help='JSON 输入文件路径；"-" 表示标准输入（未给任何输入参数时也读标准输入）',
    )
    parser.add_argument(
        "--answer-file", metavar="FILE",
        help='回答原文文件路径；"-" 表示标准输入',
    )
    parser.add_argument(
        "--sources-file", metavar="FILE",
        help='出处文件路径，多条出处用只含 "---" 的行分隔；"-" 表示标准输入',
    )
    parser.add_argument(
        "--json", action="store_true",
        help="输出完整 JSON 报告（与 SDK VerifyReport.to_dict 一致），而非人类可读摘要",
    )
    parser.add_argument(
        "--rule-only", action="store_true",
        help="强制规则模式，不发起任何网络请求",
    )
    parser.add_argument(
        "--max-model-calls", type=int, default=MAX_MODEL_CALLS_LIMIT,
        metavar="N",
        help=f"单次核查模型 HTTP 尝试上限（1–{MAX_MODEL_CALLS_LIMIT}，含重试；默认 {MAX_MODEL_CALLS_LIMIT}）",
    )
    return parser


def _read_text(path: str, *, use_stdin: bool = True) -> str:
    if path == "-":
        return sys.stdin.read()
    p = Path(path)
    if not p.is_file():
        raise InputError(f"文件不存在或不可读：{path}")
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"文件不是 UTF-8 编码：{path}") from exc


def _parse_sources_text(text: str) -> List[Dict[str, Any]]:
    """按只含 --- 的行切分出处文件；无分隔符时整份文件作为一条出处。"""
    chunks: List[List[str]] = [[]]
    for line in text.splitlines():
        if line.strip() == SOURCES_SEPARATOR:
            chunks.append([])
        else:
            chunks[-1].append(line)
    sources: List[Dict[str, Any]] = []
    for idx, chunk in enumerate(chunks, start=1):
        content = "\n".join(chunk).strip()
        if not content:
            continue
        sources.append({"title": f"出处{idx}", "content": content})
    return sources


def _parse_json_payload(raw: str) -> Dict[str, Any]:
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        raise InputError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(obj, dict):
        raise InputError("JSON 顶层必须是对象（含 answer / sources 字段）")
    return obj


def load_input(args: argparse.Namespace) -> Dict[str, Any]:
    """按参数读取输入，返回 {"answer": str, "sources": list, "enable_model": bool}。"""
    modes = sum(bool(x) for x in (args.input, args.answer_file))
    if modes > 1:
        raise InputError("--input 与 --answer-file 只能二选一")

    enable_model_flag: Optional[bool] = None

    if args.input is not None:
        raw = _read_text(args.input)
        payload = _parse_json_payload(raw)
        answer = payload.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise InputError('JSON 输入必须包含非空的字符串字段 "answer"')
        sources_in = payload.get("sources", [])
        if not isinstance(sources_in, list):
            raise InputError('JSON 字段 "sources" 必须是列表')
        if "enable_model" in payload:
            if not isinstance(payload["enable_model"], bool):
                raise InputError('JSON 字段 "enable_model" 必须是布尔值')
            enable_model_flag = payload["enable_model"]
        return {
            "answer": answer,
            "sources": sources_in,
            "enable_model": enable_model_flag,
        }

    if args.answer_file is not None:
        answer = _read_text(args.answer_file).strip()
        if not answer:
            raise InputError("回答原文为空（--answer-file 指向空文件或输入为空）")
        sources: List[Any] = []
        if args.sources_file is not None:
            sources = _parse_sources_text(_read_text(args.sources_file))
        return {"answer": answer, "sources": sources, "enable_model": None}

    # 未指定任何输入文件：从标准输入读 JSON
    raw = sys.stdin.read()
    if not raw.strip():
        raise InputError(
            "标准输入为空：请通过管道提供 JSON 输入，或使用 --input / --answer-file 指定文件"
        )
    payload = _parse_json_payload(raw)
    answer = payload.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise InputError('JSON 输入必须包含非空的字符串字段 "answer"')
    sources_in = payload.get("sources", [])
    if not isinstance(sources_in, list):
        raise InputError('JSON 字段 "sources" 必须是列表')
    if "enable_model" in payload:
        if not isinstance(payload["enable_model"], bool):
            raise InputError('JSON 字段 "enable_model" 必须是布尔值')
        enable_model_flag = payload["enable_model"]
    return {"answer": answer, "sources": sources_in, "enable_model": enable_model_flag}


def _human_summary(report: VerifyReport) -> str:
    counts = report.label_counts
    lines = [
        "核查完成 | 模式: {display} ({mode}) | 分数: {score:.1f}".format(
            display=report.mode_display, mode=report.mode, score=report.score
        ),
        "断言: {n} | 有支撑 {s} / 无支撑 {u} / 矛盾 {c} / 不确定 {x}".format(
            n=len(report.results),
            s=counts.get(LABEL_SUPPORTED, 0),
            u=counts.get(LABEL_UNSUPPORTED, 0),
            c=counts.get(LABEL_CONTRADICTED, 0),
            x=counts.get(LABEL_UNCERTAIN, 0),
        ),
        "模型 HTTP 尝试: {used}/{budget}（含重试） | 被阻塞: {blocked} 次".format(
            used=report.model_calls, budget=report.budget_limit, blocked=report.blocked_calls
        ),
    ]
    if report.degrade_reason:
        lines.append(f"降级原因: {report.degrade_reason}")
    lines.append("逐句判定:")
    for r in report.results:
        lines.append(f"  [{r.index + 1}] {r.label} (置信度 {r.confidence:.2f}) | {r.claim.text}")
        lines.append(f"      理由: {r.reason}")
        for sn in r.snippets:
            title = sn.source_title or f"出处{sn.source_index + 1}"
            lines.append(f"      片段: [{title}] 相似度 {sn.score:.4f} | {sn.text}")
    lines.append(
        "说明: 「无支撑」只表示出处里找不到依据，不等于断言为假；分数不是正确概率。"
    )
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 主入口；返回进程退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)

    if not (1 <= args.max_model_calls <= MAX_MODEL_CALLS_LIMIT):
        print(
            f"输入错误: --max-model-calls 必须在 1–{MAX_MODEL_CALLS_LIMIT} 之间"
            "（单次核查模型 HTTP 尝试硬上限为 5）",
            file=sys.stderr,
        )
        return EXIT_INPUT_ERROR

    try:
        payload = load_input(args)
        enable_model = False if args.rule_only else (payload["enable_model"] is not False)
        report = verify(
            payload["answer"],
            payload["sources"],
            enable_model=enable_model,
            max_model_calls=args.max_model_calls,
        )
    except InputError as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except (TypeError, ValueError) as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except Exception as exc:  # noqa: BLE001 - 内部错误不外泄堆栈细节
        print(f"内部错误: {type(exc).__name__}", file=sys.stderr)
        return EXIT_INTERNAL_ERROR

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(_human_summary(report))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
