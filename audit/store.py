"""历史库访问层：SQLite 的唯一读写入口。

约束：
- 只有本模块 import sqlite3；页面层和引擎层都通过这里保存/读取历史；
- 报告以结构化 JSON 原样保存（VerifyReport.to_dict()），不保存请求头与 API Key；
- 默认数据库为项目 data/audit_history.db，可用环境变量 AUDIT_DB_PATH 覆盖（测试用临时库）；
- 每次操作独立连接并提交，重启后数据保留。
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from config import HISTORY_DB_ENV, HISTORY_DB_FILENAME, HISTORY_LIST_LIMIT
from models import (
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LABEL_UNSUPPORTED,
    VerifyReport,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SCHEMA = """
CREATE TABLE IF NOT EXISTS verify_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    sample_id TEXT NOT NULL DEFAULT '',
    sample_name TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL,
    score REAL NOT NULL,
    average_weight REAL NOT NULL,
    mode TEXT NOT NULL,
    mode_display TEXT NOT NULL,
    degrade_reason TEXT NOT NULL DEFAULT '',
    model_calls INTEGER NOT NULL DEFAULT 0,
    blocked_calls INTEGER NOT NULL DEFAULT 0,
    budget_limit INTEGER NOT NULL DEFAULT 5,
    count_supported INTEGER NOT NULL DEFAULT 0,
    count_uncertain INTEGER NOT NULL DEFAULT 0,
    count_unsupported INTEGER NOT NULL DEFAULT 0,
    count_contradicted INTEGER NOT NULL DEFAULT 0,
    report_json TEXT NOT NULL
);
"""
_SUMMARY_COLUMNS = (
    "id, created_at, sample_id, sample_name, answer, score, average_weight, "
    "mode, mode_display, degrade_reason, model_calls, blocked_calls, budget_limit, "
    "count_supported, count_uncertain, count_unsupported, count_contradicted"
)


def default_db_path() -> Path:
    """历史库默认路径；每次调用读取环境变量，便于测试隔离。"""
    override = (os.environ.get(HISTORY_DB_ENV) or "").strip()
    if override:
        return Path(override)
    return _PROJECT_ROOT / "data" / HISTORY_DB_FILENAME


def _resolve_path(db_path: Optional[Path | str]) -> Path:
    return Path(db_path) if db_path is not None else default_db_path()


@contextmanager
def _connect(db_path: Optional[Path | str] = None) -> Iterator[sqlite3.Connection]:
    path = _resolve_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Path | str] = None) -> Path:
    """创建数据库文件与表（幂等），返回实际路径。"""
    path = _resolve_path(db_path)
    with _connect(path) as conn:
        conn.execute(_SCHEMA)
    return path


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def save_run(
    report: VerifyReport,
    *,
    sample_id: str = "",
    sample_name: str = "",
    db_path: Optional[Path | str] = None,
    created_at: Optional[str] = None,
) -> int:
    """保存一次核查报告，返回自增 id。只接收结构化 VerifyReport。"""
    with _connect(db_path) as conn:
        conn.execute(_SCHEMA)
        counts = report.label_counts or {}
        report_json = json.dumps(report.to_dict(), ensure_ascii=False)
        cur = conn.execute(
            """
            INSERT INTO verify_runs (
                created_at, sample_id, sample_name, answer, score, average_weight,
                mode, mode_display, degrade_reason, model_calls, blocked_calls, budget_limit,
                count_supported, count_uncertain, count_unsupported, count_contradicted,
                report_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                created_at or _now_iso(),
                sample_id or "",
                sample_name or "",
                report.answer,
                float(report.score),
                float(report.average_weight),
                report.mode,
                report.mode_display,
                report.degrade_reason or "",
                int(report.model_calls),
                int(report.blocked_calls),
                int(report.budget_limit),
                int(counts.get(LABEL_SUPPORTED, 0)),
                int(counts.get(LABEL_UNCERTAIN, 0)),
                int(counts.get(LABEL_UNSUPPORTED, 0)),
                int(counts.get(LABEL_CONTRADICTED, 0)),
                report_json,
            ),
        )
        return int(cur.lastrowid)


def list_runs(
    limit: int = HISTORY_LIST_LIMIT,
    db_path: Optional[Path | str] = None,
) -> List[Dict[str, Any]]:
    """按时间倒序列出历史摘要（不含完整报告 JSON）。"""
    with _connect(db_path) as conn:
        conn.execute(_SCHEMA)
        cur = conn.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM verify_runs ORDER BY id DESC LIMIT ?",
            (max(0, int(limit)),),
        )
        return [dict(row) for row in cur.fetchall()]


def count_runs(db_path: Optional[Path | str] = None) -> int:
    with _connect(db_path) as conn:
        conn.execute(_SCHEMA)
        cur = conn.execute("SELECT COUNT(*) AS n FROM verify_runs")
        row = cur.fetchone()
        return int(row["n"]) if row else 0


def get_run(run_id: int, db_path: Optional[Path | str] = None) -> Optional[Dict[str, Any]]:
    """读取单条历史：摘要字段 + 解析后的 report 字典；不存在返回 None。"""
    with _connect(db_path) as conn:
        conn.execute(_SCHEMA)
        cur = conn.execute(
            f"SELECT {_SUMMARY_COLUMNS}, report_json FROM verify_runs WHERE id = ?",
            (int(run_id),),
        )
        row = cur.fetchone()
        if row is None:
            return None
        item = dict(row)
        raw = item.pop("report_json", "{}")
        try:
            item["report"] = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            item["report"] = {}
        return item


def clear_history(db_path: Optional[Path | str] = None) -> int:
    """清空全部历史记录，返回删除条数；自增序号一并复位。"""
    with _connect(db_path) as conn:
        conn.execute(_SCHEMA)
        cur = conn.execute("DELETE FROM verify_runs")
        deleted = int(cur.rowcount if cur.rowcount is not None else 0)
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'verify_runs'")
        return deleted
