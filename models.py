"""数据模型：输入输出全部结构化，页面层只需要序列化/反序列化，不做解析推断。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

# ---- 判定标签（固定四种，互斥） ----
LABEL_SUPPORTED = "有支撑"
LABEL_UNSUPPORTED = "无支撑"
LABEL_CONTRADICTED = "矛盾"
LABEL_UNCERTAIN = "不确定"
ALL_LABELS = (LABEL_SUPPORTED, LABEL_UNSUPPORTED, LABEL_CONTRADICTED, LABEL_UNCERTAIN)

# ---- 核查模式（批 2 页面明示用） ----
MODE_RULE = "rule"                    # 规则模式（无 Key，或本次未触发模型）
MODE_MODEL = "model"                  # 模型辅助模式（有 Key 且正常调用）
MODE_RULE_DEGRADED = "rule_degraded"  # 有 Key 但限流/超限/失败，降级规则模式
MODE_DISPLAY = {
    MODE_RULE: "规则模式",
    MODE_MODEL: "模型辅助模式",
    MODE_RULE_DEGRADED: "规则模式（模型已降级）",
}

# ---- 判定方式（每条断言结果） ----
METHOD_RULE = "rule"                          # 纯规则判定（含规则模式下证据不足的保守不确定）
METHOD_MODEL = "model"                        # 模型判定
METHOD_DEGRADED = "degraded"                  # 模型本可用但失败/超限/限流，降级
METHOD_SPLIT_UNCERTAIN = "split_uncertain"    # 拆句规则发现复合句不可靠，直接不确定

# ---- 评分权重（写死，改公式必须同步改说明与测试） ----
LABEL_WEIGHTS: Dict[str, float] = {
    LABEL_SUPPORTED: 1.0,
    LABEL_UNCERTAIN: 0.5,
    LABEL_UNSUPPORTED: 0.0,
    LABEL_CONTRADICTED: -1.0,
}


@dataclass
class Source:
    title: str
    content: str
    url: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Source":
        return cls(
            title=str(data.get("title", "")),
            content=str(data.get("content", "")),
            url=str(data.get("url", "")),
        )


@dataclass
class Snippet:
    """出处片段：保留在原文中的起止偏移，供批 2 页面高亮。"""
    source_index: int
    source_title: str
    source_url: str
    text: str
    start: int
    end: int
    score: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Snippet":
        return cls(**data)


@dataclass
class Claim:
    text: str
    start: int
    end: int
    split_uncertain: bool = False
    split_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ClaimResult:
    index: int
    claim: Claim
    label: str
    confidence: float
    reason: str
    method: str
    snippets: List[Snippet] = field(default_factory=list)
    retrieval_max_score: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "claim": self.claim.to_dict(),
            "label": self.label,
            "confidence": round(float(self.confidence), 3),
            "reason": self.reason,
            "method": self.method,
            "snippets": [s.to_dict() for s in self.snippets],
            "retrieval_max_score": round(float(self.retrieval_max_score), 4),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ClaimResult":
        return cls(
            index=int(data["index"]),
            claim=Claim(**data["claim"]),
            label=str(data["label"]),
            confidence=float(data.get("confidence", 0.0)),
            reason=str(data.get("reason", "")),
            method=str(data.get("method", METHOD_RULE)),
            snippets=[Snippet.from_dict(s) for s in data.get("snippets", [])],
            retrieval_max_score=float(data.get("retrieval_max_score", 0.0)),
        )


@dataclass
class ModelJudgment:
    """模型判定调用的结构化结果（成功或失败），供 judge 层消费。"""
    ok: bool
    label: str = ""
    confidence: float = 0.0
    reason: str = ""
    error: str = ""
    error_kind: str = ""


@dataclass
class LedgerEntry:
    """一次真实 HTTP 尝试的账本记录。绝不含 Key 与请求头。"""
    seq: int
    purpose: str
    attempt: int
    status: str
    http_status: Optional[int] = None
    latency_ms: int = 0
    model: str = ""
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LedgerEntry":
        return cls(**data)


@dataclass
class VerifyReport:
    answer: str
    sources: List[Source]
    results: List[ClaimResult]
    score: float
    average_weight: float
    label_counts: Dict[str, int]
    mode: str
    mode_display: str
    degrade_reason: str = ""
    ledger: List[LedgerEntry] = field(default_factory=list)
    model_calls: int = 0
    blocked_calls: int = 0
    budget_limit: int = 5
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "answer": self.answer,
            "sources": [s.to_dict() for s in self.sources],
            "results": [r.to_dict() for r in self.results],
            "score": self.score,
            "average_weight": self.average_weight,
            "label_counts": dict(self.label_counts),
            "mode": self.mode,
            "mode_display": self.mode_display,
            "degrade_reason": self.degrade_reason,
            "ledger": [e.to_dict() for e in self.ledger],
            "model_calls": self.model_calls,
            "blocked_calls": self.blocked_calls,
            "budget_limit": self.budget_limit,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VerifyReport":
        return cls(
            answer=str(data.get("answer", "")),
            sources=[Source.from_dict(s) for s in data.get("sources", [])],
            results=[ClaimResult.from_dict(r) for r in data.get("results", [])],
            score=float(data.get("score", 0.0)),
            average_weight=float(data.get("average_weight", 0.0)),
            label_counts={str(k): int(v) for k, v in data.get("label_counts", {}).items()},
            mode=str(data.get("mode", MODE_RULE)),
            mode_display=str(data.get("mode_display", MODE_DISPLAY.get(MODE_RULE, "规则模式"))),
            degrade_reason=str(data.get("degrade_reason", "")),
            ledger=[LedgerEntry.from_dict(e) for e in data.get("ledger", [])],
            model_calls=int(data.get("model_calls", 0)),
            blocked_calls=int(data.get("blocked_calls", 0)),
            budget_limit=int(data.get("budget_limit", 5)),
            notes=list(data.get("notes", [])),
        )
