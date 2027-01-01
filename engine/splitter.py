"""断言拆分：纯规则分句，绝不调用模型、不消耗模型预算。

策略：
1. 按句末标点（。！？；换行）切句，不在小数点上切分。
2. 过滤问候/致谢/纯疑问/无实际内容的句子。
3. 对疑似复合句（关联词结构、逗号分隔的多个独立"主语+谓语"分句、并列/转折连接词）
   不做激进切分，整句保留并打上 split_uncertain 标记，由判定层直接标"不确定"。
"""

from __future__ import annotations

import re
from typing import List, Tuple

from models import Claim

from .textutil import sentence_spans

# 整句匹配即视为无断言/客套话
_NON_CLAIM_RE = re.compile(
    r"^(?:你好|您好|嗨|哈喽|hi|hello|谢谢|感谢|多谢|不客气|好的|好|是的|对|对的|当然|"
    r"没问题|明白了|了解|收到|请问|拜托|很高兴为您服务|希望对你有帮助|"
    r"希望这些信息对你有帮助|希望以上内容对你有帮助|希望对你有所帮助|"
    r"以上|总之|欢迎提问|有什么可以帮您|还有什么可以帮你)"
    r"[呀啊哦吧呢嘛！!。.，,\s~～]*$",
    re.IGNORECASE,
)

_TRAILING_PUNCT = "。！!；;，,、 \t\r\n"

_PAIRED_CONJUNCTIONS = [
    ("虽然", "但是"), ("虽然", "但"), ("尽管", "但"), ("尽管", "却"),
    ("不但", "而且"), ("不仅", "而且"), ("不仅", "还"), ("既", "又"),
    ("一方面", "另一方面"), ("一方面", "同时"), ("不是", "而是"), ("并非", "而是"),
]

_COORD_CONJUNCTIONS = ("与此同时", "此外", "另外", "而且", "并且", "但是", "然而", "不过")

# 规则模式下的"独立谓语"探测词（保守清单，只用于发现疑似复合句，不用于语义理解）
_CLAUSE_PREDICATES = ("成立于", "位于", "属于", "包括", "达到", "超过", "约为", "共有", "是", "为", "有")
_TIME_CLAUSE_RE = re.compile(r"^\d{4}年(?:\d{1,2}月)?(?:\d{1,2}[日号])?$")
_CLAUSE_SPLIT_RE = re.compile(r"[，,；;]")


def _has_meaningful_chars(text: str) -> bool:
    meaningful = [ch for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff"]
    return len(meaningful) >= 2


def detect_complex_claim(text: str) -> Tuple[bool, str]:
    """返回 (是否疑似拆不干净的复合句, 说明)。纯启发式，宁可多标不确定。"""
    for a, b in _PAIRED_CONJUNCTIONS:
        if a in text and b in text:
            return True, f"检测到关联结构「{a}…{b}」，不再拆句，保守标为不确定"
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(text) if c.strip()]
    if len(clauses) >= 2:
        independent = 0
        for clause in clauses:
            if _TIME_CLAUSE_RE.match(clause):
                continue
            if len(clause) < 4:
                continue
            if any(pred in clause for pred in _CLAUSE_PREDICATES):
                independent += 1
        if independent >= 2:
            return True, "检测到逗号分隔的多个独立断言分句，未强行拆分，保守标为不确定"
    for word in _COORD_CONJUNCTIONS:
        if word in text:
            return True, f"检测到并列/转折连接词「{word}」，未强行拆分，保守标为不确定"
    return False, ""


def split_claims(answer: str) -> List[Claim]:
    """把 AI 回答拆成断言列表；只做规则切分，模型预算消耗为 0。"""
    if not answer or not answer.strip():
        return []
    claims: List[Claim] = []
    for start, end, seg in sentence_spans(answer):
        core = seg.strip()
        if not core:
            continue
        # 纯疑问句不核查
        if core.rstrip().endswith(("？", "?")):
            continue
        # 去掉句末标点（保留中间标点与事实内容）
        trimmed = core.rstrip(_TRAILING_PUNCT).strip()
        if not trimmed:
            continue
        if _NON_CLAIM_RE.match(core) or _NON_CLAIM_RE.match(trimmed):
            continue
        if not _has_meaningful_chars(trimmed):
            continue
        # 偏移：sentence_spans 已去掉首尾空白；这里按实际去标点后的文本校准 end
        claim_start = start
        claim_end = start + len(trimmed)
        uncertain, note = detect_complex_claim(trimmed)
        claims.append(Claim(
            text=trimmed,
            start=claim_start,
            end=claim_end,
            split_uncertain=uncertain,
            split_note=note,
        ))
    return claims
