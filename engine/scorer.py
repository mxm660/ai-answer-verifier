"""整体评分：固定公式，不调参黑箱。

公式（审核修订版，批 2 起生效，权重不变）：
  每条断言权重：有支撑 = 1，不确定 = 0.5，无支撑 = 0，矛盾 = -1
  平均权重 avg = 权重之和 / 断言条数（范围 [-1, 1]）
  可信度分数 score = max(0, avg) * 100（范围 [0, 100]，保留 1 位小数）
说明：负的 avg 统一截断为 0，因此“全部矛盾”或“矛盾条数多于有支撑条数”时记 0.0 分。
边界：没有可核查断言时不评分，记 0.0 分并在 note 中说明。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Sequence

from models import ALL_LABELS, LABEL_WEIGHTS, ClaimResult


@dataclass
class ScoreSummary:
    score: float
    average_weight: float
    label_counts: Dict[str, int]
    note: str = ""


def _score_from_average(avg: float) -> float:
    score = round(max(0.0, avg) * 100.0, 1)
    return 0.0 if score == -0.0 else score


def score_results(results: Sequence[ClaimResult]) -> ScoreSummary:
    counts: Dict[str, int] = {label: 0 for label in ALL_LABELS}
    for r in results:
        if r.label in counts:
            counts[r.label] += 1
    if not results:
        return ScoreSummary(
            score=0.0,
            average_weight=0.0,
            label_counts=counts,
            note="无可核查断言，不评分（按保守约定记 0.0 分）",
        )
    total = sum(float(LABEL_WEIGHTS.get(r.label, 0.0)) for r in results)
    avg = total / len(results)
    return ScoreSummary(
        score=_score_from_average(avg),
        average_weight=round(avg, 4),
        label_counts=counts,
        note="",
    )


def score_from_labels(labels: Sequence[str]) -> float:
    """便捷函数：仅根据标签序列计算分数（测试与文档展示用）。"""
    if not labels:
        return 0.0
    avg = sum(float(LABEL_WEIGHTS.get(label, 0.0)) for label in labels) / len(labels)
    return _score_from_average(avg)
