"""逐句判定：规则先行（数字/日期/专名精确匹配、否定极性、词面高覆盖），
模糊句才交给注入的模型判定函数（由 pipeline 接到 gateway）；模型不可用时保守标不确定。

口径（固定）：
- 无支撑：出处里找不到任何达到相关性门槛的片段（检索层已过滤）。
- 不确定：找得到相关片段，但规则判不清、模型不可用/失败/预算用尽，或拆句不可靠。
- 矛盾：相关片段给出与断言冲突的数字/日期/专名/否定极性。
- 有支撑：相关片段词面高度覆盖，且数字/日期/专名无冲突、无未证实的精确事实。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from config import (
    NEGATION_OVERLAP_MIN,
    SUPPORT_MIN_COVERAGE,
    RETRIEVAL_MIN_SIMILARITY,
)
from models import (
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LABEL_UNSUPPORTED,
    METHOD_DEGRADED,
    METHOD_MODEL,
    METHOD_RULE,
    METHOD_SPLIT_UNCERTAIN,
    Claim,
    ClaimResult,
    ModelJudgment,
    Snippet,
)
from .textutil import (
    DateFact,
    NumberFact,
    ProperNoun,
    clause_spans,
    compare_date,
    coverage_ratio,
    extract_dates,
    extract_numbers,
    extract_proper_nouns,
    negation_count,
    normalize_for_match,
    numbers_compatible,
    numbers_equal,
    proper_nouns_compatible,
)

ModelJudgeFn = Callable[[str, List[Snippet]], ModelJudgment]
_MODEL_ALLOWED_LABELS = {LABEL_SUPPORTED, LABEL_CONTRADICTED, LABEL_UNCERTAIN}


@dataclass
class _SnippetFacts:
    snippet: Snippet
    numbers: List[NumberFact]
    dates: List[DateFact]
    proper_nouns: List[ProperNoun]
    norm_text: str


def _bundle(snippet: Snippet) -> _SnippetFacts:
    text = snippet.text
    return _SnippetFacts(
        snippet=snippet,
        numbers=extract_numbers(text),
        dates=extract_dates(text),
        proper_nouns=extract_proper_nouns(text),
        norm_text=normalize_for_match(text),
    )


def _pn_present(claim_pn: ProperNoun, bundle: _SnippetFacts) -> bool:
    if claim_pn.term in bundle.norm_text:
        return True
    return any(proper_nouns_compatible(claim_pn, sp) for sp in bundle.proper_nouns)


def _make_result(
    claim: Claim, index: int, snippets: List[Snippet], label: str, confidence: float,
    reason: str, method: str, max_score: float,
) -> ClaimResult:
    return ClaimResult(
        index=index,
        claim=claim,
        label=label,
        confidence=max(0.0, min(1.0, float(confidence))),
        reason=reason,
        method=method,
        snippets=list(snippets),
        retrieval_max_score=float(max_score),
    )


def judge_claim(
    claim: Claim,
    index: int,
    snippets: Sequence[Snippet],
    *,
    retrieval_max_score: float = 0.0,
    model_judge: Optional[ModelJudgeFn] = None,
    retrieval_threshold: float = RETRIEVAL_MIN_SIMILARITY,
    support_threshold: float = SUPPORT_MIN_COVERAGE,
) -> ClaimResult:
    rel_snippets = list(snippets or [])

    # 1) 拆句规则认为复合句不可靠：直接不确定，不消耗模型预算
    if claim.split_uncertain:
        note = claim.split_note or "复合句结构无法可靠拆分"
        return _make_result(
            claim, index, rel_snippets, LABEL_UNCERTAIN, 0.3,
            f"拆句规则：{note}（按保守策略标为不确定，不调用模型）",
            METHOD_SPLIT_UNCERTAIN, retrieval_max_score,
        )

    # 2) 没有任何达到相关性门槛的片段 -> 无支撑（定义固定，不进入模型）
    if not rel_snippets:
        return _make_result(
            claim, index, [], LABEL_UNSUPPORTED, 0.75,
            f"规则：出处中没有达到相关性门槛（{retrieval_threshold:.2f}）的片段"
            f"（最高相似度 {retrieval_max_score:.2f}），按无支撑处理；"
            f"这只表示所给出处未提供依据，不等于断言为假",
            METHOD_RULE, retrieval_max_score,
        )

    bundles = [_bundle(s) for s in rel_snippets]
    claim_numbers = extract_numbers(claim.text)
    claim_dates = extract_dates(claim.text)
    claim_pns = extract_proper_nouns(claim.text)

    # 3) 数字精确匹配：不等且同维度同单位（或 万/亿 与带单位可比）-> 矛盾
    for cn in claim_numbers:
        if any(numbers_equal(cn, sn) for b in bundles for sn in b.numbers):
            continue
        for b in bundles:
            for sn in b.numbers:
                if numbers_compatible(cn, sn) and not numbers_equal(cn, sn):
                    return _make_result(
                        claim, index, rel_snippets, LABEL_CONTRADICTED, 0.85,
                        f"规则：数字不一致——断言写「{cn.raw}」，"
                        f"出处片段写「{sn.raw}」（{b.snippet.source_title}）",
                        METHOD_RULE, retrieval_max_score,
                    )

    # 4) 日期精确匹配：无匹配且共有分量冲突 -> 矛盾；片段更粗只算未证实
    for cd in claim_dates:
        statuses = [compare_date(cd, b.dates) for b in bundles]
        if "match" in statuses:
            continue
        for b, status in zip(bundles, statuses):
            if status != "conflict":
                continue
            conflicting = None
            for sd in b.dates:
                shared = [(cd.year, sd.year), (cd.month, sd.month), (cd.day, sd.day)]
                relevant = [(a, bb) for a, bb in shared if a is not None and bb is not None]
                if relevant and any(a != bb for a, bb in relevant):
                    conflicting = sd
                    break
            if conflicting is not None:
                return _make_result(
                    claim, index, rel_snippets, LABEL_CONTRADICTED, 0.85,
                    f"规则：日期不一致——断言写「{cd.raw}」，"
                    f"出处片段写「{conflicting.raw}」（{b.snippet.source_title}）",
                    METHOD_RULE, retrieval_max_score,
                )

    # 5) 专名：断言专名未在相关片段出现，且片段中有同类不同专名 -> 矛盾
    for cp in claim_pns:
        if any(_pn_present(cp, b) for b in bundles):
            continue
        for b in bundles:
            same_category = [sp for sp in b.proper_nouns if sp.category == cp.category]
            if same_category:
                sp = same_category[0]
                return _make_result(
                    claim, index, rel_snippets, LABEL_CONTRADICTED, 0.75,
                    f"规则：专名不一致——断言提到「{cp.raw}」，"
                    f"出处片段为「{sp.raw}」（{b.snippet.source_title}）",
                    METHOD_RULE, retrieval_max_score,
                )

    # 6) 否定极性：在词面重合最高的小句上比较，极性相反 -> 矛盾
    claim_neg = negation_count(claim.text)
    best_clause: Optional[Tuple[float, str, int, _SnippetFacts]] = None
    for b in bundles:
        for _, _, clause in clause_spans(b.snippet.text):
            cov = coverage_ratio(claim.text, clause)
            if best_clause is None or cov > best_clause[0]:
                best_clause = (cov, clause, negation_count(clause), b)
    if best_clause is not None:
        cov, clause, clause_neg, b = best_clause
        if cov >= NEGATION_OVERLAP_MIN and ((claim_neg > 0) != (clause_neg > 0)):
            return _make_result(
                claim, index, rel_snippets, LABEL_CONTRADICTED, 0.65,
                f"规则：否定极性冲突——断言{'含' if claim_neg > 0 else '不含'}否定，"
                f"出处小句「{clause[:40]}」{'含' if clause_neg > 0 else '不含'}否定"
                f"（词面覆盖 {cov:.2f}）",
                METHOD_RULE, retrieval_max_score,
            )

    # 7) 未证实的精确事实（无冲突但也没被片段覆盖）
    unverified: List[str] = []
    for cn in claim_numbers:
        if not any(numbers_equal(cn, sn) for b in bundles for sn in b.numbers):
            unverified.append(f"数字「{cn.raw}」未在相关片段中出现")
    for cd in claim_dates:
        if not any(compare_date(cd, b.dates) == "match" for b in bundles):
            unverified.append(f"日期「{cd.raw}」未在相关片段中完整出现")
    for cp in claim_pns:
        if not any(_pn_present(cp, b) for b in bundles):
            unverified.append(f"专名「{cp.raw}」未在相关片段中出现")

    # 8) 词面覆盖足够高且无未证实精确事实 -> 有支撑
    best_cov = max(coverage_ratio(claim.text, b.snippet.text) for b in bundles)
    if not unverified and best_cov >= support_threshold:
        span = max(1.0 - support_threshold, 1e-6)
        confidence = min(0.95, 0.70 + 0.25 * (best_cov - support_threshold) / span)
        return _make_result(
            claim, index, rel_snippets, LABEL_SUPPORTED, round(confidence, 3),
            f"规则：词面覆盖 {best_cov:.2f} ≥ 有支撑阈值 {support_threshold:.2f}，"
            f"数字/日期/专名/否定均未发现冲突（词面重合不等于语义蕴含，保留不确定性）",
            METHOD_RULE, retrieval_max_score,
        )

    if unverified:
        gap_desc = "；".join(unverified)
    else:
        gap_desc = f"词面覆盖 {best_cov:.2f} 低于有支撑阈值 {support_threshold:.2f}"

    # 9) 模糊句：有模型判定函数则交给模型；否则保守标不确定
    if model_judge is not None:
        outcome = model_judge(claim.text, rel_snippets)
        if outcome.ok and outcome.label in _MODEL_ALLOWED_LABELS:
            reason = (outcome.reason or "模型未给出理由").strip()
            if len(reason) > 300:
                reason = reason[:300] + "…"
            return _make_result(
                claim, index, rel_snippets, outcome.label, outcome.confidence,
                f"模型判定：{reason}",
                METHOD_MODEL, retrieval_max_score,
            )
        err = outcome.error or "模型返回无效结果"
        return _make_result(
            claim, index, rel_snippets, LABEL_UNCERTAIN, 0.3,
            f"模型未完成判定（{err}），规则证据不足（{gap_desc}）；降级为不确定",
            METHOD_DEGRADED, retrieval_max_score,
        )

    return _make_result(
        claim, index, rel_snippets, LABEL_UNCERTAIN, 0.35,
        f"规则模式未能确认（{gap_desc}），按保守策略标为不确定",
        METHOD_RULE, retrieval_max_score,
    )
