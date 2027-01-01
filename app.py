"""AI 回答核查器 · Streamlit 单页（批 2）。

页面层只做三件事：收集输入、调用 engine.pipeline.verify、展示结构化结果与历史。
不包含任何判定规则、不直接访问 SQLite（只经 audit.store）、不直接发起 HTTP。
启动：python -m streamlit run app.py
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

import streamlit as st

import audit.store as store
from config import API_KEY_ENV, HISTORY_LIST_LIMIT
from engine.pipeline import verify
from models import Source
from samples.loader import load_cases
from ui.presentation import (
    answer_preview,
    counts_line,
    escape_html_text,
    highlighted_answer_html,
    ledger_rows,
    legend_html,
    method_display,
)

st.set_page_config(page_title="AI 回答核查器", layout="wide")

CASES: List[Dict[str, Any]] = load_cases()
CASES_BY_ID: Dict[str, Dict[str, Any]] = {c.get("id", ""): c for c in CASES}
SS = st.session_state

if "answer_text" not in SS:
    SS["answer_text"] = ""
if "source_count" not in SS:
    SS["source_count"] = 1


# ---------------------------------------------------------------------------
# 输入与示例回调（只改 session_state，不做判定）
# ---------------------------------------------------------------------------
def _case_source_tuples(case: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    out: List[Tuple[str, str, str]] = []
    for i, src in enumerate(case.get("sources") or []):
        title = str(src.get("title", "")).strip() or f"出处 {i + 1}"
        out.append((title, str(src.get("content", "")).strip(), str(src.get("url", "")).strip()))
    return out


def _clear_source_slot(index: int) -> None:
    SS[f"src_title_{index}"] = ""
    SS[f"src_url_{index}"] = ""
    SS[f"src_content_{index}"] = ""


def _load_sample(sample_id: str) -> None:
    case = CASES_BY_ID.get(sample_id)
    if case is None:
        return
    sources = case.get("sources") or []
    SS["answer_text"] = case.get("answer", "")
    SS["source_count"] = max(1, len(sources))
    for i, src in enumerate(sources):
        SS[f"src_title_{i}"] = src.get("title", "")
        SS[f"src_url_{i}"] = src.get("url", "")
        SS[f"src_content_{i}"] = src.get("content", "")
    for i in range(len(sources), len(sources) + 10):
        _clear_source_slot(i)
    SS["loaded_sample_id"] = case.get("id", "")
    SS["loaded_sample_name"] = case.get("name", "")
    SS["current_report_dict"] = None
    SS["current_run_id"] = None
    SS["current_save_message"] = ""


def _add_source() -> None:
    n = int(SS.get("source_count", 1) or 1)
    if n >= 10:
        return
    _clear_source_slot(n)
    SS["source_count"] = n + 1


def _remove_source() -> None:
    n = int(SS.get("source_count", 1) or 1)
    if n <= 1:
        return
    index = n - 1
    for key in ("title", "url", "content"):
        SS.pop(f"src_{key}_{index}", None)
    SS["source_count"] = n - 1


def _collect_sources() -> List[Source]:
    n = max(1, int(SS.get("source_count", 1) or 1))
    out: List[Source] = []
    for i in range(n):
        content = str(SS.get(f"src_content_{i}", "") or "").strip()
        if not content:
            continue
        title = str(SS.get(f"src_title_{i}", "") or "").strip() or f"出处 {len(out) + 1}"
        url = str(SS.get(f"src_url_{i}", "") or "").strip()
        out.append(Source(title=title, content=content, url=url))
    return out


def _sample_tag(answer: str, sources: List[Source]) -> Tuple[str, str]:
    """仅当当前输入与某组示例完全一致时，才标记来源示例。"""
    loaded = str(SS.get("loaded_sample_id") or "")
    case = CASES_BY_ID.get(loaded)
    if case is None:
        return "", ""
    if answer != case.get("answer", ""):
        return "", ""
    actual = [(s.title, s.content, s.url) for s in sources]
    if actual != _case_source_tuples(case):
        return "", ""
    return str(case.get("id", "")), str(case.get("name", ""))


# ---------------------------------------------------------------------------
# 展示函数（只读结构化报告，不推断判定）
# ---------------------------------------------------------------------------
def _render_report(report: Dict[str, Any]) -> None:
    if not isinstance(report, dict) or not report:
        st.info("没有可展示的核查结果。")
        return

    results = report.get("results") or []
    counts = report.get("label_counts") or {}
    try:
        score = float(report.get("score", 0.0) or 0.0)
    except (TypeError, ValueError):
        score = 0.0

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("可信度分数", f"{score:.1f}")
    c2.metric("有支撑", int(counts.get("有支撑", 0)))
    c3.metric("不确定", int(counts.get("不确定", 0)))
    c4.metric("无支撑", int(counts.get("无支撑", 0)))
    c5.metric("矛盾", int(counts.get("矛盾", 0)))
    st.caption(
        "分数口径：有支撑=1、不确定=0.5、无支撑=0、矛盾=-1；平均权重 avg 后 "
        "score = max(0, avg) × 100。分数是固定公式的指数，不是“正确概率”；"
        "「无支撑」只表示在所给出处中找不到依据，不等于断言为假。"
    )

    mode_display = str(report.get("mode_display") or report.get("mode") or "未知模式")
    degrade_reason = str(report.get("degrade_reason") or "")
    if degrade_reason:
        st.warning(f"核查模式：{mode_display}。降级原因：{degrade_reason}")
    else:
        st.info(f"核查模式：{mode_display}")

    calls = int(report.get("model_calls", 0) or 0)
    budget = int(report.get("budget_limit", 5) or 5)
    blocked = int(report.get("blocked_calls", 0) or 0)
    if calls == 0:
        st.caption(f"调用摘要：本次未发起模型请求（0/{budget} 次 HTTP 尝试）；被阻塞调用 {blocked} 次。")
    else:
        st.caption(
            f"调用摘要：模型 HTTP 尝试 {calls}/{budget} 次；"
            f"因预算上限或限流熔断被阻塞的调用 {blocked} 次。"
        )

    st.markdown("**调用账本**")
    if report.get("ledger"):
        st.dataframe(ledger_rows(report), hide_index=True)
    else:
        st.caption("本次核查 0 次 HTTP 尝试（未调用模型），账本为空。")

    notes = report.get("notes") or []
    if notes:
        with st.expander("判定说明与备注", expanded=False):
            for note in notes:
                st.markdown(f"- {note}")

    st.markdown("**逐句标注**")
    st.markdown(legend_html(), unsafe_allow_html=True)
    if results:
        st.markdown(highlighted_answer_html(report), unsafe_allow_html=True)
    else:
        st.info("未识别出可核查断言（回答为空，或只有问候/疑问句）。")
        st.markdown(
            f'<div style="color:#111827;">{escape_html_text(report.get("answer", ""))}</div>',
            unsafe_allow_html=True,
        )

    st.markdown("**逐句明细**")
    if not results:
        st.caption("没有逐句结果。")
    for r in results:
        idx = int(r.get("index", 0)) + 1
        label = str(r.get("label", ""))
        claim = r.get("claim") or {}
        with st.container(border=True):
            st.markdown(
                f"**[{idx}] {label}** ｜ 判定方式：{method_display(str(r.get('method', '')))} "
                f"｜ 置信度 {float(r.get('confidence', 0.0) or 0.0):.2f}"
            )
            st.markdown(f"断言原文：{claim.get('text', '')}")
            st.markdown(f"判定理由：{r.get('reason', '')}")
            snippets = r.get("snippets") or []
            if not snippets:
                st.caption(
                    f"命中片段：无（检索最高相似度 "
                    f"{float(r.get('retrieval_max_score', 0.0) or 0.0):.2f}，低于门槛视为未找到）"
                )
            else:
                st.caption(f"命中片段（{len(snippets)} 条）：")
                for sn in snippets:
                    title = sn.get("source_title") or "未命名出处"
                    text = " ".join(str(sn.get("text", "")).split())
                    st.markdown(
                        f"- 出处《{title}》｜ 相似度 {float(sn.get('score', 0.0) or 0.0):.2f} "
                        f"｜ 偏移 {sn.get('start')}–{sn.get('end')}：{text}"
                    )


# ---------------------------------------------------------------------------
# 页面头部
# ---------------------------------------------------------------------------
st.title("AI 回答核查器")
st.markdown(
    "输入一段 **AI 回答** 和**多条出处资料**，程序会拆句、检索出处片段、逐句判定，"
    "并高亮标注每一句的依据状态。所有判定**只基于你给出的出处**，不联网检索、不替你做绝对对错结论。"
)
st.info(
    "重要口径：判定标签分四类——有支撑 / 不确定 / 无支撑 / 矛盾。"
    "「无支撑」只表示在所给出处里找不到依据，**不等于断言为假**；"
    "分数来自固定评分公式，**不是“正确概率”**。"
)

key_configured = bool((os.environ.get(API_KEY_ENV) or "").strip())
if key_configured:
    st.caption(f"模型 Key：已检测到环境变量 {API_KEY_ENV}（页面只显示配置状态，不显示 Key 内容）。")
else:
    st.caption(f"模型 Key：未检测到环境变量 {API_KEY_ENV}，将使用规则模式（0 次网络请求，功能完整可跑）。")

# ---------------------------------------------------------------------------
# 示例与输入
# ---------------------------------------------------------------------------
st.subheader("1. 载入示例或填写输入")
st.caption("三组示例直接读取 samples/sample_cases.json（与批 1 固定样本、测试同一数据源）。")
sample_cols = st.columns(len(CASES) if CASES else 1)
for col, case in zip(sample_cols, CASES):
    with col:
        st.button(
            f"载入示例：{case.get('name', case.get('id', ''))}",
            key=f"load_sample_{case.get('id', '')}",
            on_click=_load_sample,
            args=(case.get("id", ""),),
            help=case.get("description", ""),
        )
        st.caption(case.get("description", ""))

if SS.get("loaded_sample_name"):
    st.caption(f"当前已载入示例：{SS.get('loaded_sample_name')}（{SS.get('loaded_sample_id')}）")

st.text_area(
    "AI 回答",
    key="answer_text",
    height=150,
    placeholder="把需要核查的 AI 回答粘贴到这里……",
)

source_count = max(1, int(SS.get("source_count", 1) or 1))
head_cols = st.columns([5, 1.2, 1.2])
head_cols[0].markdown(f"**出处资料（共 {source_count} 条，可多条）**")
head_cols[1].button("添加出处", key="add_source", on_click=_add_source, disabled=source_count >= 10)
head_cols[2].button("删除最后一条", key="remove_source", on_click=_remove_source, disabled=source_count <= 1)

for i in range(source_count):
    SS.setdefault(f"src_title_{i}", "")
    SS.setdefault(f"src_url_{i}", "")
    SS.setdefault(f"src_content_{i}", "")
    with st.container(border=True):
        st.markdown(f"**出处 {i + 1}**")
        t_col, u_col = st.columns([1, 2])
        t_col.text_input("标题", key=f"src_title_{i}")
        u_col.text_input("链接（可选）", key=f"src_url_{i}")
        st.text_area("正文", key=f"src_content_{i}", height=110)

rule_col, action_col = st.columns([3, 1.2])
rule_only = rule_col.checkbox("仅用规则模式（不发起任何模型请求）", key="rule_only")
verify_clicked = action_col.button("开始核查", key="verify_button", type="primary")

if verify_clicked:
    answer = str(SS.get("answer_text", "") or "")
    if not answer.strip():
        st.warning("请先输入 AI 回答。")
    else:
        sources = _collect_sources()
        try:
            report = verify(answer, sources, enable_model=not rule_only)
            report_dict = report.to_dict()
        except Exception as exc:  # 页面不让异常冒泡成白屏
            report = None
            report_dict = None
            st.error(f"核查过程出现异常：{type(exc).__name__}。本次未生成结果，请检查输入后重试。")
        if report is not None and report_dict is not None:
            sample_id, sample_name = _sample_tag(answer, sources)
            run_id = None
            save_message = ""
            try:
                run_id = store.save_run(report, sample_id=sample_id, sample_name=sample_name)
                save_message = f"已保存到历史记录（编号 #{run_id}）。"
            except Exception as exc:
                save_message = (
                    f"核查已完成，但历史库写入失败（{type(exc).__name__}），本次结果仍可查看。"
                )
            SS["current_report_dict"] = report_dict
            SS["current_run_id"] = run_id
            SS["current_save_message"] = save_message
            SS["current_source_count"] = len(sources)
            SS["current_sample_name"] = sample_name
            if not sources:
                st.info(
                    "未填写任何出处正文：所有断言只能判为「无支撑」——"
                    "这只表示所给出处里没有依据，不等于断言为假。"
                )

st.divider()
st.subheader("2. 核查结果")
current_report = SS.get("current_report_dict")
if current_report:
    save_message = str(SS.get("current_save_message") or "")
    if save_message:
        if "失败" in save_message:
            st.warning(save_message)
        else:
            st.success(save_message)
    _render_report(current_report)
else:
    st.caption("尚无核查结果。填写回答与出处后点击「开始核查」，或先载入上方示例。")

# ---------------------------------------------------------------------------
# 历史记录
# ---------------------------------------------------------------------------
st.divider()
st.subheader("3. 历史记录")
st.caption(
    "历史保存在本地 SQLite（默认 data/audit_history.db，可用环境变量 AUDIT_DB_PATH 覆盖），"
    "关闭或重启后仍然保留；只有 audit/store.py 读写数据库。"
)

confirm_clear = st.checkbox("我确认清空全部历史记录", key="confirm_clear")
if st.button("清空历史", key="clear_history_button", disabled=not confirm_clear):
    try:
        deleted = store.clear_history()
        SS["viewing_run_id"] = None
        if SS.get("current_report_dict"):
            SS["current_run_id"] = None
            SS["current_save_message"] = "历史记录已清空；当前展示的结果仍可查看，但已不在历史中。"
        st.success(f"已清空 {deleted} 条历史记录。")
    except Exception as exc:
        st.error(f"清空历史失败：{type(exc).__name__}。历史记录未改动。")

try:
    runs = store.list_runs(limit=HISTORY_LIST_LIMIT)
    total_runs = store.count_runs()
    db_error = ""
except Exception as exc:
    runs = []
    total_runs = 0
    db_error = f"历史库读取失败：{type(exc).__name__}"

if db_error:
    st.warning(f"{db_error}。历史记录暂不可用，不影响本次核查。")
elif not runs:
    st.caption("暂无历史记录。每次核查成功后会自动保存一条。")
else:
    st.caption(f"共 {total_runs} 条，显示最近 {len(runs)} 条（按时间从新到旧）。")
    for run in runs:
        cols = st.columns([0.6, 1.6, 1.9, 2.9, 0.9, 1.6, 0.7])
        cols[0].markdown(f"**#{run['id']}**")
        cols[1].caption(str(run.get("created_at", "")).replace("T", " ")[:19])
        cols[2].markdown(f"{run.get('sample_name') or '手动输入'}")
        cols[2].caption(counts_line({
            "有支撑": run.get("count_supported", 0),
            "不确定": run.get("count_uncertain", 0),
            "无支撑": run.get("count_unsupported", 0),
            "矛盾": run.get("count_contradicted", 0),
        }))
        cols[3].markdown(answer_preview(str(run.get("answer", ""))))
        cols[4].markdown(f"**{float(run.get('score', 0.0)):.1f}** 分")
        cols[5].caption(f"{run.get('mode_display', '')}；调用 {run.get('model_calls', 0)}/{run.get('budget_limit', 5)}")
        if cols[6].button("查看", key=f"view_run_{run['id']}"):
            SS["viewing_run_id"] = int(run["id"])

viewing_id = SS.get("viewing_run_id")
if viewing_id is not None:
    try:
        item = store.get_run(int(viewing_id))
        read_error = ""
    except Exception as exc:
        item = None
        read_error = type(exc).__name__
    if read_error:
        st.error(f"读取历史记录失败：{read_error}。")
        SS["viewing_run_id"] = None
    elif item is None:
        st.info("该历史记录不存在（可能已被清空）。")
        SS["viewing_run_id"] = None
    else:
        st.markdown(
            f"### 历史记录 #{item['id']} · {str(item.get('created_at', '')).replace('T', ' ')[:19]}"
        )
        if item.get("sample_name"):
            st.caption(f"来源示例：{item['sample_name']}（{item.get('sample_id', '')}）")
        else:
            st.caption("来源：手动输入")
        _render_report(item.get("report") or {})
