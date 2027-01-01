"""测试辅助：所有 transport 均为 Mock（假数据），不代表真实模型输出。"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Union

from llm.gateway import TransportResponse

DUMMY_KEY = "dummy-test-key-not-real"
MOCK_NOTE = "Mock transport：测试替身，不是真实模型结果"


def ok_response(label: str = "有支撑", confidence: float = 0.8,
                reason: str = "片段1直接支持该断言", content_override: Optional[str] = None) -> TransportResponse:
    if content_override is None:
        content = json.dumps({"label": label, "confidence": confidence, "reason": reason}, ensure_ascii=False)
    else:
        content = content_override
    body = json.dumps({
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }, ensure_ascii=False)
    return TransportResponse(status=200, body=body)


def error_response(status: int) -> TransportResponse:
    body = json.dumps({"error": {"code": f"mock_{status}", "message": "mock error"}})
    return TransportResponse(status=status, body=body)


class FakeTransport:
    """可脚本化的 Mock 传输：记录调用，按列表返回响应/抛异常（最后一项复用）。"""

    def __init__(self, responses: List[Union[TransportResponse, Exception]]):
        self.responses = list(responses)
        self.calls: List[Dict[str, Any]] = []

    def __call__(self, url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> TransportResponse:
        self.calls.append({"url": url, "headers": dict(headers), "payload": payload, "timeout": timeout})
        if not self.responses:
            raise AssertionError("FakeTransport 未配置响应")
        if len(self.responses) > 1:
            item = self.responses.pop(0)
        else:
            item = self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


# 一组"规则判不清但检索能命中"的模糊断言（用于预算/模式测试）
FUZZY_ANSWER = (
    "西湖坐落于杭州。"
    "《将进酒》的作者是李白。"
    "中国首都是北京。"
    "中国最长的河流是长江。"
    "地球绕着太阳转。"
    "光的速度大约是每秒30万千米。"
    "周树人是鲁迅的原名。"
)

FUZZY_SOURCE_TEXT = (
    "杭州有著名的西湖。"
    "李白创作了《将进酒》。"
    "北京是中国的首都。"
    "长江是中国最长的河流。"
    "地球围绕太阳公转。"
    "光速约为每秒30万千米。"
    "鲁迅原名周树人。"
)
