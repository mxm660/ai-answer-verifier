"""唯一模型调用入口 Gateway。

职责：
- 只从环境变量 ZHIPU_API_KEY 读取 Key，Key 不进入代码、日志、账本、异常文本；
- 每次核查一个实例，预算按 **HTTP 尝试次数** 计数（含重试），硬上限默认 5；
- 429 限流如实记录且不重试，直接降级（内置熔断，后续断言不再请求）；
- 5xx/超时/网络错误每断言最多重试 1 次，重试同样占预算；
- 账本逐次记录用途、状态、HTTP 状态码、耗时、token 用量（若接口返回）；
- 只返回结构化 ModelJudgment，不返回自由文本给上层解析。
"""

from __future__ import annotations

import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

from config import (
    API_KEY_ENV,
    API_URL,
    MAX_MODEL_CALLS_PER_VERIFY,
    MAX_RETRY_PER_CLAIM,
    MAX_SNIPPETS_PER_CLAIM,
    MAX_SNIPPET_CHARS_IN_PROMPT,
    MODEL_MAX_TOKENS,
    MODEL_NAME,
    MODEL_TEMPERATURE,
    MODEL_TIMEOUT_SECONDS,
    MODEL_TOP_P,
    RETRY_BACKOFF_SECONDS,
)
from models import (
    LABEL_CONTRADICTED,
    LABEL_SUPPORTED,
    LABEL_UNCERTAIN,
    LedgerEntry,
    ModelJudgment,
    Snippet,
)

SYSTEM_PROMPT = (
    "你是中立的核查判定员。你只能依据用户给出的「出处片段」判断「断言」，"
    "禁止使用片段之外的知识，禁止猜测。\n"
    "只输出一个 JSON 对象，不要输出 Markdown 代码块或任何额外解释，格式：\n"
    '{"label": "有支撑"|"矛盾"|"不确定", "confidence": 0到1之间的数字, "reason": "一到三句中文理由，引用片段编号"}\n'
    "判定口径：\n"
    "- 有支撑：片段直接、明确地支持断言的要点；\n"
    "- 矛盾：片段给出了与断言冲突的信息（不同数字、日期、地点、专名或否定关系）；\n"
    "- 不确定：片段相关但信息不足以确认或否定，或表述含糊。\n"
    "不得输出「无支撑」（没有相关片段的情况已由系统先行判为无支撑）；拿不准必须输出「不确定」。"
)

_ALLOWED_MODEL_LABELS = {LABEL_SUPPORTED, LABEL_CONTRADICTED, LABEL_UNCERTAIN}


@dataclass
class TransportResponse:
    status: int
    body: str


class TransportError(Exception):
    """传输层错误（超时/网络）。message 只含类型，不含请求头或 Key。"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def urllib_transport(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> TransportResponse:
    """默认传输实现：仅标准库 urllib。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return TransportResponse(status=int(resp.getcode() or 200), body=body)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return TransportResponse(status=int(exc.code), body=body)
    except (socket.timeout, TimeoutError) as exc:
        raise TransportError("timeout", "请求超时") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise TransportError("timeout", "请求超时") from exc
        raise TransportError("network_error", "网络错误") from exc
    except Exception as exc:  # noqa: BLE001 - 统一收敛为不带敏感信息的传输错误
        raise TransportError("network_error", f"传输异常：{type(exc).__name__}") from exc


def _extract_json_object(content: str) -> Optional[Dict[str, Any]]:
    if not content or not isinstance(content, str):
        return None
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
    except (json.JSONDecodeError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def parse_model_content(content: str) -> Optional[ModelJudgment]:
    """解析并严格校验模型输出；不合法返回 None（上层按 invalid_response 处理）。"""
    obj = _extract_json_object(content)
    if obj is None:
        return None
    label = obj.get("label")
    if label not in _ALLOWED_MODEL_LABELS:
        return None
    conf = obj.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        return None
    conf = float(conf)
    if not (0.0 <= conf <= 1.0):
        return None
    reason = obj.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        return None
    return ModelJudgment(ok=True, label=label, confidence=conf, reason=reason.strip()[:300])


class Gateway:
    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        budget: int = MAX_MODEL_CALLS_PER_VERIFY,
        transport: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], TransportResponse]] = None,
        model: str = MODEL_NAME,
        api_url: str = API_URL,
        timeout: float = MODEL_TIMEOUT_SECONDS,
        max_retries_per_claim: int = MAX_RETRY_PER_CLAIM,
        retry_backoff: float = RETRY_BACKOFF_SECONDS,
        sleep_fn: Callable[[float], None] = time.sleep,
        temperature: float = MODEL_TEMPERATURE,
        top_p: float = MODEL_TOP_P,
        max_tokens: int = MODEL_MAX_TOKENS,
    ) -> None:
        key = (api_key or "").strip()
        self._api_key: Optional[str] = key or None
        self.budget = int(budget)
        self.model = model
        self.api_url = api_url
        self.timeout = float(timeout)
        self.max_retries_per_claim = max(0, int(max_retries_per_claim))
        self.retry_backoff = float(retry_backoff)
        self._sleep = sleep_fn
        self.temperature = temperature
        self.top_p = top_p
        self.max_tokens = int(max_tokens)
        self._transport = transport or urllib_transport
        self._ledger: List[LedgerEntry] = []
        self.attempts = 0
        self.blocked_calls = 0
        self.budget_exhausted = False
        self.trip_reason = ""
        self.last_failure = ""

    @classmethod
    def from_env(cls, **kwargs: Any) -> "Gateway":
        """Key 只从环境变量读取。"""
        return cls(api_key=os.environ.get(API_KEY_ENV), **kwargs)

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    @property
    def has_key(self) -> bool:
        return bool(self._api_key)

    @property
    def remaining(self) -> int:
        return max(0, self.budget - self.attempts)

    @property
    def ledger(self) -> List[LedgerEntry]:
        return list(self._ledger)

    def __repr__(self) -> str:
        # 绝不暴露 Key
        return (f"Gateway(configured={self.configured}, budget={self.budget}, "
                f"attempts={self.attempts}, ledger={len(self._ledger)})")

    # ------------------------------------------------------------------
    def _build_payload(self, claim_text: str, snippets: Sequence[Snippet]) -> Dict[str, Any]:
        lines = []
        for i, sn in enumerate(list(snippets)[:MAX_SNIPPETS_PER_CLAIM], start=1):
            title = sn.source_title or "未命名出处"
            text = (sn.text or "")[:MAX_SNIPPET_CHARS_IN_PROMPT]
            lines.append(f"[{i}]（{title}）{text}")
        user_prompt = f"【断言】\n{claim_text}\n\n【出处片段】\n" + "\n".join(lines)
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_tokens": self.max_tokens,
            "stream": False,
        }

    def _append_ledger(self, entry: LedgerEntry) -> None:
        self._ledger.append(entry)

    @staticmethod
    def _parse_usage(body_obj: Optional[Dict[str, Any]]) -> Dict[str, Optional[int]]:
        usage = (body_obj or {}).get("usage") or {}
        out: Dict[str, Optional[int]] = {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            val = usage.get(key)
            out[key] = int(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None
        return out

    @staticmethod
    def _parse_choice_content(body_obj: Optional[Dict[str, Any]]) -> Optional[str]:
        if not isinstance(body_obj, dict):
            return None
        choices = body_obj.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = message.get("content")
        return content if isinstance(content, str) else None

    # ------------------------------------------------------------------
    def judge(self, claim_text: str, snippets: Sequence[Snippet]) -> ModelJudgment:
        """对一条模糊断言调用模型判定；返回结构化结果，失败不抛异常。"""
        if not self._api_key:
            return ModelJudgment(ok=False, error="未配置环境变量 ZHIPU_API_KEY，不发起请求", error_kind="no_key")
        if self.trip_reason:
            self.blocked_calls += 1
            return ModelJudgment(ok=False, error=self.trip_reason, error_kind="circuit_open")

        payload = self._build_payload(claim_text, snippets)
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        attempt_no = 0
        while True:
            if self.attempts >= self.budget:
                self.budget_exhausted = True
                self.blocked_calls += 1
                reason = f"调用预算已用尽（上限 {self.budget} 次 HTTP 尝试）"
                self.last_failure = reason
                return ModelJudgment(ok=False, error=reason, error_kind="budget_exhausted")

            attempt_no += 1
            self.attempts += 1
            seq = self.attempts
            start = time.perf_counter()
            transport_err: Optional[TransportError] = None
            resp: Optional[TransportResponse] = None
            try:
                resp = self._transport(self.api_url, headers, payload, self.timeout)
            except TransportError as exc:
                transport_err = exc
            except Exception as exc:  # noqa: BLE001
                transport_err = TransportError("network_error", f"传输异常：{type(exc).__name__}")
            latency_ms = int((time.perf_counter() - start) * 1000)

            if transport_err is not None:
                self._append_ledger(LedgerEntry(
                    seq=seq, purpose="judge", attempt=attempt_no, status=transport_err.kind,
                    http_status=None, latency_ms=latency_ms, model=self.model,
                    detail=transport_err.message,
                ))
                if attempt_no <= self.max_retries_per_claim and self.attempts < self.budget:
                    if self.retry_backoff > 0:
                        self._sleep(self.retry_backoff)
                    continue
                self.last_failure = "请求超时" if transport_err.kind == "timeout" else "网络错误"
                return ModelJudgment(ok=False, error=self.last_failure, error_kind=transport_err.kind)

            status = int(resp.status)
            body_obj: Optional[Dict[str, Any]] = None
            try:
                parsed = json.loads(resp.body) if resp.body else None
                body_obj = parsed if isinstance(parsed, dict) else None
            except (json.JSONDecodeError, ValueError):
                body_obj = None
            usage = self._parse_usage(body_obj)

            if status == 200:
                content = self._parse_choice_content(body_obj)
                judgment = parse_model_content(content) if content is not None else None
                if judgment is not None:
                    self._append_ledger(LedgerEntry(
                        seq=seq, purpose="judge", attempt=attempt_no, status="ok",
                        http_status=200, latency_ms=latency_ms, model=self.model, detail="", **usage,
                    ))
                    return judgment
                self._append_ledger(LedgerEntry(
                    seq=seq, purpose="judge", attempt=attempt_no, status="invalid_response",
                    http_status=200, latency_ms=latency_ms, model=self.model,
                    detail="响应缺少合法 JSON 判定（label/confidence/reason）", **usage,
                ))
                self.last_failure = "模型返回内容不合法（非法或缺失 JSON 判定字段）"
                return ModelJudgment(ok=False, error=self.last_failure, error_kind="invalid_response")

            if status == 429:
                self._append_ledger(LedgerEntry(
                    seq=seq, purpose="judge", attempt=attempt_no, status="http_429",
                    http_status=429, latency_ms=latency_ms, model=self.model,
                    detail="限流，不重试，直接降级",
                ))
                self.trip_reason = "HTTP 429 限流，按约定不重试并降级规则模式"
                self.last_failure = self.trip_reason
                return ModelJudgment(ok=False, error=self.trip_reason, error_kind="rate_limited")

            if status in (401, 403):
                self._append_ledger(LedgerEntry(
                    seq=seq, purpose="judge", attempt=attempt_no, status=f"http_{status}",
                    http_status=status, latency_ms=latency_ms, model=self.model,
                    detail="认证/权限失败，不重试，已停止后续模型调用",
                ))
                self.trip_reason = f"HTTP {status} 认证或权限失败，已停止模型调用并降级规则模式"
                self.last_failure = self.trip_reason
                return ModelJudgment(ok=False, error=self.trip_reason, error_kind="auth_error")

            if 500 <= status < 600:
                self._append_ledger(LedgerEntry(
                    seq=seq, purpose="judge", attempt=attempt_no, status=f"http_{status}",
                    http_status=status, latency_ms=latency_ms, model=self.model,
                    detail="服务端错误",
                ))
                if attempt_no <= self.max_retries_per_claim and self.attempts < self.budget:
                    if self.retry_backoff > 0:
                        self._sleep(self.retry_backoff)
                    continue
                self.last_failure = f"模型服务端错误 HTTP {status}"
                return ModelJudgment(ok=False, error=self.last_failure, error_kind="http_5xx")

            self._append_ledger(LedgerEntry(
                seq=seq, purpose="judge", attempt=attempt_no, status=f"http_{status}",
                http_status=status, latency_ms=latency_ms, model=self.model,
                detail="请求被拒绝，不重试",
            ))
            self.last_failure = f"模型请求失败 HTTP {status}"
            return ModelJudgment(ok=False, error=self.last_failure, error_kind="http_4xx")
