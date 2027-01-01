"""AI 回答核查器 · 本地 stdio MCP 服务器（批 5）。

- 只监听 stdio（不监听任何公网端口/本地 TCP 端口）；
- 只暴露两个工具：``verify_answer`` 与 ``explain_verdicts``（不做其他扩展）；
- ``verify_answer`` 复用 SDK 门面 ``ai_answer_verifier.verify``，返回与 SDK
  ``VerifyReport.to_dict()`` 完全一致的结构化结果（含模式与模型调用次数）；
- 工具描述写明何时调用、输入格式、判定语义、调用封顶与降级行为，不夸大准确率；
- 日志只走 stderr（stdout 是 JSON-RPC 协议通道），只记录输入长度与判定计数，
  **不含 Key、不回显完整用户输入**；
- Key 只从环境变量 ZHIPU_API_KEY 读取；无 Key 时规则模式完整可调用。

运行方式：
    answer-verify-mcp            # pip install "ai-answer-verifier[mcp]" 后的入口命令
    python mcp_server.py         # 仓库内直接运行

客户端配置示例见 README「MCP 服务器」一节。
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from ai_answer_verifier import MAX_MODEL_CALLS_LIMIT, verify
    from engine.pipeline import SCORE_FORMULA_NOTE
    from models import (
        LABEL_CONTRADICTED,
        LABEL_SUPPORTED,
        LABEL_UNCERTAIN,
        LABEL_UNSUPPORTED,
        LABEL_WEIGHTS,
    )
except ImportError:  # 允许在仓库根目录直接运行 python mcp_server.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ai_answer_verifier import MAX_MODEL_CALLS_LIMIT, verify
    from engine.pipeline import SCORE_FORMULA_NOTE
    from models import (
        LABEL_CONTRADICTED,
        LABEL_SUPPORTED,
        LABEL_UNCERTAIN,
        LABEL_UNSUPPORTED,
        LABEL_WEIGHTS,
    )

from mcp.server.mcpserver import MCPServer

# ---- 日志：只写 stderr；只记长度与计数，不记 Key、不记用户原文 ----
logger = logging.getLogger("ai_answer_verifier.mcp")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.addHandler(_handler)
logger.propagate = False

SERVER_VERSION = "0.2.0"


def unwrap_structured_payload(sc: Any) -> Any:
    """兼容不同 mcp 库版本的结构化返回形态（CI 首跑在 Python 3.10 发现）。

    部分 mcp 库 2.x 版本会把工具的结构化输出包一层 ``{"result": ...}``，
    另一些版本直接返回工具字典。有包裹则解包，没有则原样返回；
    工具负载的字段名与判定语义不受影响。

    判断标准：dict 且仅含 "result" 一个键、其值也是 dict 时视为包裹层
    （本仓库两个工具的负载均不含名为 "result" 的顶层键，不会误伤）。
    """
    if (
        isinstance(sc, dict)
        and set(sc.keys()) == {"result"}
        and isinstance(sc["result"], dict)
    ):
        return sc["result"]
    return sc

server = MCPServer(
    name="ai-answer-verifier",
    version=SERVER_VERSION,
    instructions=(
        "中立核查层：依据调用方给出的出处逐句核查 AI 回答，输出四种判定"
        "（有支撑/无支撑/矛盾/不确定）、可解释分数与证据片段。"
        "「无支撑」只表示出处里找不到依据，不等于断言为假。"
    ),
)

VERIFY_TOOL_DESCRIPTION = (
    "核查一段 AI 回答在给定出处资料中是否有支撑。何时调用：当 Agent 生成或转述了一段"
    "带事实断言的回答、且手头有该回答应依据的出处资料（检索片段、文档、知识库摘录）时，"
    "调用本工具做逐句核查。\n"
    "输入格式：answer 为回答原文（字符串）；sources 为出处列表，每项可以是字符串，"
    '或 {"title": 标题, "content": 正文, "url": 链接（可选）} 结构；enable_model 为'
    "是否允许调用模型增强（默认 false，纯规则模式，不发网络请求）。\n"
    "判定语义：有支撑（出处片段直接支持）、无支撑（出处里找不到依据，**不等于断言为假**）、"
    "矛盾（出处给出冲突的数字/日期/地点/专名/否定）、不确定（有相关片段但判不清）。\n"
    f"模型调用：单次核查模型 HTTP 尝试硬上限 {MAX_MODEL_CALLS_LIMIT} 次（重试占额度）；"
    "429 限流不重试直接降级；超限自动降级规则模式。返回结果中 mode 与 model_calls 字段"
    "明示实际模式与调用次数。\n"
    "能力边界：本工具不联网检索，只核查给出的出处；不输出绝对对错结论；"
    "分数是固定公式指数，不是正确概率。准确率没有经过大规模评测，结果供人工复核，不作为自动事实裁决。"
)

EXPLAIN_TOOL_DESCRIPTION = (
    "返回本核查器四种判定（有支撑/无支撑/矛盾/不确定）的准确定义与评分口径，"
    "重点说明「无支撑 ≠ 错误」。何时调用：在向用户解释核查结果、或在把 verify_answer 的"
    "输出转述给用户之前，调用本工具获取权威口径，避免把「无支撑」错误转述成「这句话是假的」。"
    "本工具不消耗模型调用额度。"
)


def _log_verify_outcome(answer_len: int, n_sources: int, report_dict: Dict[str, Any]) -> None:
    counts = report_dict["label_counts"]
    logger.info(
        "verify_answer: answer_len=%d sources=%d results=%d supported=%d unsupported=%d "
        "contradicted=%d uncertain=%d mode=%s model_calls=%d blocked=%d budget=%d",
        answer_len, n_sources, len(report_dict["results"]),
        counts.get(LABEL_SUPPORTED, 0), counts.get(LABEL_UNSUPPORTED, 0),
        counts.get(LABEL_CONTRADICTED, 0), counts.get(LABEL_UNCERTAIN, 0),
        report_dict["mode"], report_dict["model_calls"],
        report_dict["blocked_calls"], report_dict["budget_limit"],
    )


@server.tool(
    name="verify_answer",
    description=VERIFY_TOOL_DESCRIPTION,
    structured_output=True,
)
def verify_answer_tool(
    answer: str,
    sources: List[Any],
    enable_model: bool = False,
) -> Dict[str, Any]:
    """核查一段 AI 回答在给定出处中的支撑情况（工具实现，见模块 docstring）。"""
    try:
        report = verify(answer, sources, enable_model=enable_model)
    except (TypeError, ValueError) as exc:
        # 输入不合法：返回结构化错误，不向 Agent 泄露内部堆栈
        logger.warning("verify_answer: invalid input (%s), answer_len=%s sources_type=%s",
                       type(exc).__name__, len(answer) if isinstance(answer, str) else "?",
                       type(sources).__name__)
        return {"error": f"输入不合法：{exc}"}
    report_dict = report.to_dict()
    _log_verify_outcome(
        len(answer) if isinstance(answer, str) else 0,
        len(report_dict["sources"]),
        report_dict,
    )
    return report_dict


@server.tool(
    name="explain_verdicts",
    description=EXPLAIN_TOOL_DESCRIPTION,
    structured_output=True,
)
def explain_verdicts_tool() -> Dict[str, Any]:
    """返回四种判定的定义与评分口径（工具实现，见模块 docstring）。"""
    logger.info("explain_verdicts: called (no model budget consumed)")
    return {
        "verdicts": {
            LABEL_SUPPORTED: "有支撑：出处片段直接、明确地支持该断言的要点（规则模式下要求词面高度覆盖且数字/日期/专名/否定无冲突；模型模式下由模型依据片段确认）。",
            LABEL_CONTRADICTED: "矛盾：出处给出了与断言冲突的信息（不同的数字、日期、地点、专名，或否定关系相反）。",
            LABEL_UNSUPPORTED: "无支撑：出处里找不到任何达到相关性门槛的片段。**这只表示所给出的出处没有提供依据，不等于这句话是错的、是假的**；没有出处或出处不全时系统只能给这个结论，不能据此断言回答有错。",
            LABEL_UNCERTAIN: "不确定：找得到相关片段但不足以确认或否定（包括复合句拆句不可靠、模型不可用/限流/超限降级的情况）。拿不准时宁可标不确定，不做绝对断言。",
        },
        "key_point": "「无支撑」≠「错误」。无支撑只说明证据不足：出处没提、出处不完整、或表述方式与出处不同都可能判无支撑。",
        "score": {
            "weights": {k: float(v) for k, v in LABEL_WEIGHTS.items()},
            "formula": SCORE_FORMULA_NOTE,
            "disclaimer": "分数是固定公式的指数，不是「正确概率」；全部无支撑得 0.0，全部不确定得 50.0。",
        },
        "model_calls": {
            "hard_limit": MAX_MODEL_CALLS_LIMIT,
            "note": "单次核查模型 HTTP 尝试硬上限（重试占额度）；429 限流不重试直接降级；超限降级规则模式并在结果中明示。",
        },
        "disclaimer": "本工具不联网检索，只核查调用方给出的出处；判定供人工复核，不作为自动事实裁决。",
    }


def main() -> None:
    """启动 stdio MCP 服务器（阻塞运行；不监听任何网络端口）。"""
    logger.info("starting stdio MCP server name=ai-answer-verifier version=%s", SERVER_VERSION)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
