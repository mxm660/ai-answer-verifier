"""核查编排：串联拆句 -> 检索 -> 判定 -> 评分，并确定本次核查模式。

这里不直接发网络请求（只通过注入的 Gateway），不写历史库、不依赖页面。
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence

from config import (
    API_KEY_ENV,
    RETRIEVAL_MIN_SIMILARITY,
    SUPPORT_MIN_COVERAGE,
    TOP_K_SNIPPETS,
)
from llm.gateway import Gateway
from models import (
    METHOD_DEGRADED,
    METHOD_MODEL,
    MODE_DISPLAY,
    MODE_MODEL,
    MODE_RULE,
    MODE_RULE_DEGRADED,
    ClaimResult,
    Source,
    VerifyReport,
)

from .judge import judge_claim
from .retriever import build_snippets, retrieve
from .scorer import score_results
from .splitter import split_claims

SCORE_FORMULA_NOTE = (
    "评分公式：有支撑=1、不确定=0.5、无支撑=0、矛盾=-1；"
    "平均权重 avg 后按 max(0, avg)*100 映射到 0–100"
)


def _coerce_sources(sources: Sequence[Any]) -> List[Source]:
    out: List[Source] = []
    for item in sources or []:
        if isinstance(item, Source):
            out.append(item)
        elif isinstance(item, dict):
            out.append(Source.from_dict(item))
    return out


def verify(
    answer: str,
    sources: Sequence[Any],
    *,
    gateway: Optional[Gateway] = None,
    enable_model: bool = True,
    retrieval_threshold: float = RETRIEVAL_MIN_SIMILARITY,
    support_threshold: float = SUPPORT_MIN_COVERAGE,
    top_k: int = TOP_K_SNIPPETS,
) -> VerifyReport:
    """执行一次完整核查。

    gateway 不传时自动从环境变量构造（每次核查独立预算，上限 5 次 HTTP 尝试）。
    传入 gateway 时应保证是本次核查专用实例。
    """
    answer_text = answer or ""
    normalized_sources = _coerce_sources(sources)
    if gateway is None:
        gateway = Gateway.from_env()

    model_configured = bool(enable_model and gateway.configured)

    def _model_judge(claim_text: str, rel_snippets: List[Any]):
        return gateway.judge(claim_text, rel_snippets)

    snippets = build_snippets(normalized_sources)
    claims = split_claims(answer_text)
    results: List[ClaimResult] = []
    for index, claim in enumerate(claims):
        related, max_score = retrieve(
            claim.text, snippets, threshold=retrieval_threshold, top_k=top_k,
        )
        result = judge_claim(
            claim,
            index,
            related,
            retrieval_max_score=max_score,
            model_judge=_model_judge if model_configured else None,
            retrieval_threshold=retrieval_threshold,
            support_threshold=support_threshold,
        )
        results.append(result)

    score_summary = score_results(results)

    notes: List[str] = [SCORE_FORMULA_NOTE]
    if score_summary.note:
        notes.append(score_summary.note)
    degrade_reason = ""
    if not enable_model:
        mode = MODE_RULE
        notes.append("模型已被显式关闭（仅规则模式），未发起任何网络请求")
    elif not gateway.configured:
        mode = MODE_RULE
        notes.append(f"未配置环境变量 {API_KEY_ENV}：本次为规则模式，未发起任何网络请求")
    else:
        degraded_results = [r for r in results if r.method == METHOD_DEGRADED]
        if degraded_results:
            mode = MODE_RULE_DEGRADED
            primary = gateway.trip_reason or (
                f"调用预算已用尽（上限 {gateway.budget} 次 HTTP 尝试）"
                if gateway.budget_exhausted
                else (gateway.last_failure or "模型调用失败")
            )
            degrade_reason = f"{primary}；{len(degraded_results)} 条断言降级为规则保守判定"
            notes.append(f"模型已降级：{degrade_reason}")
        elif any(r.method == METHOD_MODEL for r in results):
            mode = MODE_MODEL
            notes.append(
                f"模型辅助模式：本次核查 HTTP 尝试 {len(gateway.ledger)} 次（上限 {gateway.budget}）"
            )
        else:
            mode = MODE_RULE
            notes.append("已配置模型，但本次没有需要模型判定的断言，未发起模型调用")

    ledger = list(gateway.ledger)
    return VerifyReport(
        answer=answer_text,
        sources=normalized_sources,
        results=results,
        score=score_summary.score,
        average_weight=score_summary.average_weight,
        label_counts=score_summary.label_counts,
        mode=mode,
        mode_display=MODE_DISPLAY.get(mode, mode),
        degrade_reason=degrade_reason,
        ledger=ledger,
        model_calls=len(ledger),
        blocked_calls=gateway.blocked_calls,
        budget_limit=gateway.budget,
        notes=notes,
    )
