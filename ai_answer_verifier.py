"""ai-answer-verifier 公共 API 门面（SDK）。

设计约定：
- 本模块是 SDK 的**唯一推荐入口**：只暴露 `verify()` 与数据结构，
  不引导用户依赖 engine/llm 内部模块细节（内部模块签名可能随版本调整）。
- `sources` 接受三种形式，语义与网页版一致：
    * str：直接作为一条出处正文（标题、链接为空）；
    * dict：{"title": str, "content": str, "url": str}，content 必填非空；
    * Source：内部结构化对象（可选进阶用法）。
- `max_model_calls` 是单次核查的模型 HTTP 尝试上限（重试也占额度）。
  硬约束为 ≤5 次：传入 >5 的值会被钳制为 5，<1 会被钳制为 1。
- Key 只从环境变量 ZHIPU_API_KEY 读取；无 Key 时规则模式完整可跑，
  且报告的 mode/mode_display 永远明示本次实际模式。
- 判定语义与网页版完全一致：「无支撑」只表示出处里找不到依据，不等于断言为假。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Sequence, Union

from engine.pipeline import verify as _pipeline_verify
from llm.gateway import Gateway
from models import (
    ALL_LABELS,
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LABEL_UNSUPPORTED,
    MODE_DISPLAY,
    MODE_MODEL,
    MODE_RULE,
    MODE_RULE_DEGRADED,
    ClaimResult,
    LedgerEntry,
    Snippet,
    Source,
    VerifyReport,
)

__all__ = [
    "verify",
    "VerifyReport",
    "ClaimResult",
    "Snippet",
    "Source",
    "LedgerEntry",
    "LABEL_SUPPORTED",
    "LABEL_UNSUPPORTED",
    "LABEL_CONTRADICTED",
    "LABEL_UNCERTAIN",
    "ALL_LABELS",
    "MODE_RULE",
    "MODE_MODEL",
    "MODE_RULE_DEGRADED",
    "MODE_DISPLAY",
    "MAX_MODEL_CALLS_LIMIT",
    "report_to_json",
]

#: 单次核查模型 HTTP 尝试的硬上限（重试也占额度）。
MAX_MODEL_CALLS_LIMIT = 5

#: SDK 接受的出处输入形式。
SourceInput = Union[str, Dict[str, Any], Source]


def _clamp_max_model_calls(value: Any) -> int:
    """把调用上限钳制到 [1, MAX_MODEL_CALLS_LIMIT]；非法类型抛 TypeError。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"max_model_calls 必须是 int（1–{MAX_MODEL_CALLS_LIMIT}），"
            f"实际收到 {type(value).__name__}"
        )
    return max(1, min(MAX_MODEL_CALLS_LIMIT, int(value)))


def _coerce_one_source(item: Any) -> Source:
    """把单条出处输入转换为 Source；无法识别或内容为空抛 TypeError/ValueError。"""
    if isinstance(item, Source):
        if not item.content.strip():
            raise ValueError("Source.content 不能为空")
        return item
    if isinstance(item, str):
        if not item.strip():
            raise ValueError("字符串出处内容不能为空")
        return Source(title="", content=item, url="")
    if isinstance(item, dict):
        content = str(item.get("content", ""))
        if not content.strip():
            raise ValueError('结构化出处必须提供非空的 "content" 字段')
        return Source.from_dict(item)
    raise TypeError(
        f"sources 元素必须是 str / dict / Source，实际收到 {type(item).__name__}"
    )


def _coerce_sources(sources: Sequence[SourceInput]) -> List[Source]:
    if sources is None:
        raise TypeError("sources 必须是列表（可为空列表），不能是 None")
    if isinstance(sources, (str, dict, Source)):
        raise TypeError(
            "sources 必须是列表（每项为 str / dict / Source），"
            "不能直接传单个字符串或字典"
        )
    return [_coerce_one_source(item) for item in sources]


def verify(
    answer: str,
    sources: Sequence[SourceInput],
    *,
    enable_model: bool = True,
    max_model_calls: int = MAX_MODEL_CALLS_LIMIT,
) -> VerifyReport:
    """核查一段 AI 回答在给定出处中的支撑情况，返回结构化报告。

    参数
    ----
    answer:
        待核查的 AI 回答原文（含至少一句可核查断言效果最佳；
        空字符串会得到 0 条断言、0.0 分并在备注中说明）。
    sources:
        出处列表，每项为 str / {"title","content","url"} dict / Source。
        语义与网页版一致：出处为空列表时所有断言判「无支撑」。
    enable_model:
        是否允许调用模型（GLM-4-Flash）。False 时不发任何网络请求，
        纯规则模式；True 但未配置 Key 时同样走规则模式并在备注中说明。
    max_model_calls:
        单次核查的模型 HTTP 尝试上限（重试也占额度），硬约束 ≤5：
        传入 >5 的值会被钳制为 5，<1 会被钳制为 1。

    返回
    ----
    VerifyReport:
        结构化报告，含逐句判定（标签/置信度/理由/命中片段/相似度）、
        总分、四类计数、实际模式与模型调用账本；`report.to_dict()`
        可直接 JSON 序列化。

    异常
    ----
    TypeError / ValueError:
        输入类型或内容不合法（例如 answer 不是 str、出处元素类型未知、
        结构化出处缺 content）。

    示例
    ----
    >>> from ai_answer_verifier import verify
    >>> report = verify("西湖坐落于杭州。", ["杭州有著名的西湖。"], enable_model=False)
    >>> report.score, report.mode
    (100.0, 'rule')
    """
    if isinstance(answer, bool) or not isinstance(answer, str):
        raise TypeError(
            f"answer 必须是 str，实际收到 {type(answer).__name__}"
        )
    normalized_sources = _coerce_sources(sources)
    budget = _clamp_max_model_calls(max_model_calls)

    # Gateway 只封装预算与参数，构造本身不发网络请求；
    # enable_model=False 时不调用模型、不读取不到 Key 也照常走规则模式。
    gateway = Gateway.from_env(budget=budget)
    return _pipeline_verify(answer, normalized_sources, gateway=gateway, enable_model=enable_model)


def report_to_json(report: VerifyReport, *, indent: int = 2, ensure_ascii: bool = False) -> str:
    """把核查报告序列化为 JSON 字符串（`VerifyReport.to_dict` 的便捷封装）。"""
    return json.dumps(report.to_dict(), ensure_ascii=ensure_ascii, indent=indent)
