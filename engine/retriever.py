"""出处片段检索：句子级切片 + 关键词/相似度打分 + 最低相关性门槛。

门槛之下视为"没有找到相关片段"（由判定层走无支撑）；不依赖向量库或外部依赖。
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import List, Sequence, Tuple

from config import RETRIEVAL_MIN_SIMILARITY, TOP_K_SNIPPETS
from models import Snippet, Source

from .textutil import clause_spans, coverage_ratio, sentence_spans

MAX_SNIPPET_CHARS = 300


def _split_long_span(text: str, start: int, end: int) -> List[Tuple[int, int, str]]:
    """超长句按逗号小句贪心合并成 <=300 字的片段，保留原文偏移。"""
    if end - start <= MAX_SNIPPET_CHARS:
        return [(start, end, text[start:end])]
    pieces = clause_spans(text[start:end])
    chunks: List[Tuple[int, int, str]] = []
    buf_s = None
    buf_e = None
    for cs, ce, _ in pieces:
        abs_s, abs_e = start + cs, start + ce
        if buf_s is None:
            buf_s, buf_e = abs_s, abs_e
        elif abs_e - buf_s <= MAX_SNIPPET_CHARS:
            buf_e = abs_e
        else:
            chunks.append((buf_s, buf_e, text[buf_s:buf_e]))
            buf_s, buf_e = abs_s, abs_e
    if buf_s is not None and buf_e is not None:
        chunks.append((buf_s, buf_e, text[buf_s:buf_e]))
    # 单小句仍超长时硬切
    final: List[Tuple[int, int, str]] = []
    for s, e, piece in chunks:
        while e - s > MAX_SNIPPET_CHARS:
            final.append((s, s + MAX_SNIPPET_CHARS, text[s:s + MAX_SNIPPET_CHARS]))
            s += MAX_SNIPPET_CHARS
        if e > s:
            final.append((s, e, text[s:e]))
    return final


def build_snippets(sources: Sequence[Source]) -> List[Snippet]:
    """把每条出处的正文切成句子级片段（长句再按小句切）。"""
    snippets: List[Snippet] = []
    for source_index, source in enumerate(sources or []):
        content = source.content or ""
        if not content.strip():
            continue
        raw_spans = sentence_spans(content)
        for s, e, _ in raw_spans:
            for cs, ce, piece in _split_long_span(content, s, e):
                piece_clean = piece.strip()
                if not piece_clean:
                    continue
                # 校准偏移
                lead = len(piece) - len(piece.lstrip())
                sn_s, sn_e = cs + lead, ce - (len(piece) - len(piece.rstrip()))
                if not any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in content[sn_s:sn_e]):
                    continue
                snippets.append(Snippet(
                    source_index=source_index,
                    source_title=source.title,
                    source_url=source.url,
                    text=content[sn_s:sn_e],
                    start=sn_s,
                    end=sn_e,
                    score=0.0,
                ))
    return snippets


def retrieve(
    claim_text: str,
    snippets: Sequence[Snippet],
    *,
    threshold: float = RETRIEVAL_MIN_SIMILARITY,
    top_k: int = TOP_K_SNIPPETS,
) -> Tuple[List[Snippet], float]:
    """返回 (达到门槛的 top_k 片段, 最高原始相似度)。

    最高相似度即使在门槛之下也会返回，仅用于解释"为什么判无支撑"。
    """
    best = 0.0
    scored: List[Snippet] = []
    for snippet in snippets:
        score = coverage_ratio(claim_text, snippet.text)
        if score > best:
            best = score
        if score >= threshold and score > 0.0:
            scored.append(replace(snippet, score=round(score, 4)))
    scored.sort(key=lambda s: (-s.score, s.source_index, s.start))
    return scored[:top_k], round(best, 4)
