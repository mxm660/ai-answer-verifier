"""页面展示层的纯格式化工具：只做转义、配色、拼 HTML/表格行，不含任何判定逻辑。"""

from __future__ import annotations

import html
from typing import Any, Dict, List

from models import (
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LABEL_UNSUPPORTED,
    METHOD_DEGRADED,
    METHOD_MODEL,
    METHOD_RULE,
    METHOD_SPLIT_UNCERTAIN,
)

LABEL_ORDER = (LABEL_SUPPORTED, LABEL_UNCERTAIN, LABEL_UNSUPPORTED, LABEL_CONTRADICTED)

# 标签颜色（浅底深字，浅色/深色主题下都可读）
LABEL_STYLES: Dict[str, Dict[str, str]] = {
    LABEL_SUPPORTED: {"bg": "#d8f3dc", "fg": "#14532d", "border": "#2f9e44", "name": "有支撑"},
    LABEL_UNCERTAIN: {"bg": "#fff3cd", "fg": "#664d03", "border": "#e0a800", "name": "不确定"},
    LABEL_UNSUPPORTED: {"bg": "#ffe8cc", "fg": "#7c2d12", "border": "#e8590c", "name": "无支撑"},
    LABEL_CONTRADICTED: {"bg": "#f8d7da", "fg": "#842029", "border": "#dc3545", "name": "矛盾"},
}

METHOD_DISPLAY: Dict[str, str] = {
    METHOD_RULE: "规则判定",
    METHOD_MODEL: "模型判定",
    METHOD_DEGRADED: "降级规则判定",
    METHOD_SPLIT_UNCERTAIN: "拆句不确定（纯规则）",
}


def method_display(method: str) -> str:
    return METHOD_DISPLAY.get(str(method), str(method))


def escape_html_text(text: Any) -> str:
    """HTML 转义并保留换行。"""
    return html.escape(str(text or ""), quote=True).replace("\n", "<br>")


def _style_for(label: str) -> Dict[str, str]:
    return LABEL_STYLES.get(label, {"bg": "#e9ecef", "fg": "#343a40", "border": "#adb5bd", "name": str(label)})


def highlighted_answer_html(report: Dict[str, Any]) -> str:
    """按 ClaimResult 的原文偏移把回答渲染成带标签颜色的高亮 HTML。

    只信任 report 里的 offsets；对越界/重叠片段做跳过保护，不抛异常。
    """
    answer = str((report or {}).get("answer") or "")
    results = list((report or {}).get("results") or [])
    pieces: List[str] = []
    cursor = 0
    for r in sorted(results, key=lambda x: int((x.get("claim") or {}).get("start", 0))):
        claim = r.get("claim") or {}
        try:
            start = int(claim.get("start", -1))
            end = int(claim.get("end", -1))
        except (TypeError, ValueError):
            continue
        if not (cursor <= start < end <= len(answer)):
            continue
        label = str(r.get("label") or "")
        style = _style_for(label)
        pieces.append(escape_html_text(answer[cursor:start]))
        pieces.append(
            f'<span style="background-color:{style["bg"]};color:{style["fg"]};'
            f'border-bottom:3px solid {style["border"]};border-radius:4px;'
            f'padding:2px 4px;margin:0 1px;">'
            f'{escape_html_text(answer[start:end])}'
            f'<sup style="font-weight:700;margin-left:2px;">[{int(r.get("index", 0)) + 1}]</sup>'
            f"</span>"
        )
        cursor = end
    pieces.append(escape_html_text(answer[cursor:]))
    body = "".join(pieces)
    return (
        '<div style="line-height:2.1;font-size:16px;border:1px solid #d1d5db;'
        'border-radius:8px;padding:14px 16px;background:#f8fafc;color:#111827;">'
        f"{body}</div>"
    )


def legend_html() -> str:
    chips: List[str] = []
    for label in LABEL_ORDER:
        style = _style_for(label)
        chips.append(
            f'<span style="background-color:{style["bg"]};color:{style["fg"]};'
            f'border:1px solid {style["border"]};border-radius:10px;'
            f'padding:1px 9px;margin-right:6px;font-size:13px;">{style["name"]}</span>'
        )
    return "".join(chips)


def ledger_rows(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把账本条目转为页面表格行（纯展示，不含 Key/请求头）。"""
    rows: List[Dict[str, Any]] = []
    for e in (report or {}).get("ledger") or []:
        rows.append({
            "序号": e.get("seq"),
            "用途": e.get("purpose", ""),
            "尝试": e.get("attempt"),
            "状态": e.get("status", ""),
            "HTTP": e.get("http_status") if e.get("http_status") is not None else "-",
            "耗时(ms)": e.get("latency_ms", 0),
            "模型": e.get("model", ""),
            "prompt_tokens": e.get("prompt_tokens"),
            "completion_tokens": e.get("completion_tokens"),
            "total_tokens": e.get("total_tokens"),
            "说明": e.get("detail", ""),
        })
    return rows


def answer_preview(answer: str, limit: int = 42) -> str:
    text = " ".join(str(answer or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def counts_line(label_counts: Dict[str, Any]) -> str:
    counts = label_counts or {}
    return (
        f"有支撑 {int(counts.get(LABEL_SUPPORTED, 0))} / "
        f"不确定 {int(counts.get(LABEL_UNCERTAIN, 0))} / "
        f"无支撑 {int(counts.get(LABEL_UNSUPPORTED, 0))} / "
        f"矛盾 {int(counts.get(LABEL_CONTRADICTED, 0))}"
    )
