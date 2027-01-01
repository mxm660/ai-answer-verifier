"""审计导出：把历史库中的核查记录导出为 JSON / CSV 文件（批 6）。

约束与口径：
- **只读**：导出只经 audit.store 读取历史，不修改任何历史记录；
- **不含 Key**：导出字段为结构化摘要（时间、模式、总分、四类判定计数、模型调用
  账目等），不含 Key、请求头、Authorization，也**不含回答与出处正文**
  （正文仍完整保存在历史库中，需要时可在页面逐条查看）；
- **字段向后兼容**：schema_version 从 1 起；新增字段只增不改名；
- CSV 采用 UTF-8（带 BOM，便于 Excel 直接打开中文不乱码）；
- 排序默认按记录 id 升序（时间正序，便于回放）；可用 --order desc 反转。

命令行：
    python -m audit.export --format json --out audit_export.json
    python -m audit.export --format csv --out audit_export.csv [--db PATH] [--limit N] [--order desc]

退出码：0 = 导出成功；2 = 参数/输入错误；1 = 内部错误。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from audit import store
    from config import HISTORY_DB_ENV
except ImportError:  # 允许从其他目录以 python -m 方式运行（已 pip install 或在仓库根）
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from audit import store
    from config import HISTORY_DB_ENV

#: 导出 schema 版本：字段集合变更时递增，只增不改名。
EXPORT_SCHEMA_VERSION = 1

#: 导出字段与 CSV 表头（固定顺序）。时间 = created_at（带时区的 ISO 8601）。
EXPORT_FIELDS = [
    "run_id",          # 历史库自增 id（同库内唯一，可回放定位）
    "created_at",      # 核查时间（ISO 8601，含本地时区）
    "sample_id",       # 样本标识（手动输入为空）
    "sample_name",     # 样本名称（手动输入为空）
    "mode",            # rule / model / rule_degraded
    "mode_display",    # 模式中文展示名
    "degrade_reason",  # 降级原因（未降级为空字符串）
    "score",           # 总分 = max(0, avg) × 100
    "average_weight",  # 平均权重 avg（未评分时为 0）
    "count_supported",     # 有支撑句数
    "count_uncertain",     # 不确定句数
    "count_unsupported",   # 无支撑句数
    "count_contradicted",  # 矛盾句数
    "model_calls",     # 本次核查模型 HTTP 尝试次数（重试占额度）
    "blocked_calls",   # 因预算用尽/熔断被阻塞的断言数
    "budget_limit",    # 本次核查的调用预算上限（默认 5）
]

_ALLOWED_ORDERS = ("asc", "desc")


def _normalize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """把 store.list_runs 的一行映射为导出字段（显式白名单，杜绝多带字段）。"""
    out: Dict[str, Any] = {}
    for field in EXPORT_FIELDS:
        if field == "run_id":
            out[field] = int(row["id"])
        else:
            out[field] = row[field]
    return out


def collect_records(
    db_path: Optional[Path | str] = None,
    *,
    limit: Optional[int] = None,
    order: str = "asc",
) -> List[Dict[str, Any]]:
    """从历史库收集导出记录（只读）。order=asc 为时间正序（id 升序）。"""
    if order not in _ALLOWED_ORDERS:
        raise ValueError(f"order 只支持 {'/'.join(_ALLOWED_ORDERS)}，实际收到 {order!r}")
    effective_limit = store.count_runs(db_path) if limit is None else max(0, int(limit))
    rows = store.list_runs(limit=effective_limit, db_path=db_path)  # 新→旧
    if order == "asc":
        rows = list(reversed(rows))
    return [_normalize_row(row) for row in rows]


def export_history_json(
    out_path: Path | str,
    *,
    db_path: Optional[Path | str] = None,
    limit: Optional[int] = None,
    order: str = "asc",
) -> Path:
    """导出为 JSON 文件并返回路径。文件结构见模块 docstring 与 _write_json。"""
    records = collect_records(db_path, limit=limit, order=order)
    payload = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "order": order,
        "count": len(records),
        "runs": records,
    }
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out


def export_history_csv(
    out_path: Path | str,
    *,
    db_path: Optional[Path | str] = None,
    limit: Optional[int] = None,
    order: str = "asc",
) -> Path:
    """导出为 CSV 文件（UTF-8 带 BOM）并返回路径。表头固定为 EXPORT_FIELDS。"""
    records = collect_records(db_path, limit=limit, order=order)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=EXPORT_FIELDS, extrasaction="raise")
        writer.writeheader()
        for record in records:
            writer.writerow(record)
    return out


def _read_exported(path: Path | str) -> List[Dict[str, Any]]:
    """读回导出文件（JSON 或 CSV），用于核对字段与计数；不修改历史。"""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        return list(data["runs"])
    reader = csv.DictReader(text.splitlines())
    return list(reader)


def main(argv: Optional[List[str]] = None) -> int:
    """CLI 入口：python -m audit.export --format json|csv --out PATH [--db PATH] [--limit N] [--order asc|desc]"""
    parser = argparse.ArgumentParser(
        prog="python -m audit.export",
        description="把核查历史导出为 JSON/CSV 审计文件（只读，不含 Key 与正文）",
    )
    parser.add_argument("--format", choices=("json", "csv"), required=True, help="导出格式")
    parser.add_argument("--out", required=True, help="输出文件路径")
    parser.add_argument("--db", default=None, help=f"历史库路径（默认按环境变量 {HISTORY_DB_ENV} 或项目 data/ 下默认库）")
    parser.add_argument("--limit", type=int, default=None, help="只导出最近 N 条（默认全部）")
    parser.add_argument("--order", choices=_ALLOWED_ORDERS, default="asc", help="排序：asc=时间正序（默认），desc=新→旧")
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else None
    try:
        # 显式指定的 --db 不存在时报输入错误，避免 store 静默建空库掩盖路径拼写错误；
        # 未指定 --db 时沿用历史库默认行为（不存在则建空库，导出 0 条）。
        if db_path is not None and not db_path.exists():
            raise FileNotFoundError(db_path)
        if args.format == "json":
            out = export_history_json(args.out, db_path=db_path, limit=args.limit, order=args.order)
        else:
            out = export_history_csv(args.out, db_path=db_path, limit=args.limit, order=args.order)
        records = _read_exported(out)
        print(f"导出完成：{out}（{len(records)} 条记录，order={args.order}）")
        return 0
    except FileNotFoundError as exc:
        print(f"输入错误：历史库不存在 {exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI 顶层兜底，不泄露堆栈细节
        print(f"内部错误：{type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
