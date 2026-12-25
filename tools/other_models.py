"""Single-call adapters for the synthetic comparison tool only, never the live CRM.

Input is the decoded, screened AXON model_transport._request body. Keep the
system instruction, untrusted input, JSON schema and output limit identical.
Use default sampling and disable optional thinking for Qwen. No tools, explicit caching,
streaming, redirects or POST retries. Connection setup shares the CRM turn budget.
"""
from http.client import HTTPSConnection
import json
import os
import re

from axon.core import deadline
from axon.core.openai_provider import check_wire_size, _exchange, _json, _require


class ProviderError(ValueError):
    """Expose usage and a bounded stop code, never a provider's explanation."""

    def __init__(self, usage, stop_reason=None, *, incomplete=False):
        super().__init__("provider_unavailable")
        self.usage = usage
        self.incomplete = incomplete
        allowed = ("max_output_tokens", "content_filter") if incomplete else ("max_tokens", "refusal")
        self.stop_reason = stop_reason if type(stop_reason) is str and stop_reason in allowed else None


def _model(provider, value):
    if provider == "qwen":
        return value == "qwen3.8-flash"
    prefix = {"gemini": "gemini-", "anthropic": "claude-"}[provider]
    return (type(value) is str and len(value) <= 128
            and re.fullmatch(prefix + r"[a-z0-9]+(?:[.-][a-z0-9]+)*", value) is not None)


def qwen_host():
    workspace = os.environ.get("AXON_PILOT_QWEN_WORKSPACE", "")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", workspace):
        raise ValueError("Set AXON_PILOT_QWEN_WORKSPACE to your Singapore workspace ID")
    return f"{workspace}.ap-southeast-1.maas.aliyuncs.com"


def _request(provider, model, key, payload):
    _require(_model(provider, model) and type(key) is str and re.fullmatch(r"[!-~]{1,512}", key))
    headers = {"Content-Type": "application/json"}
    if provider == "qwen":
        host, path = qwen_host(), "/compatible-mode/v1/chat/completions"
        headers["Authorization"] = "Bearer " + key
    elif provider == "gemini":
        host, path = "generativelanguage.googleapis.com", f"/v1beta/models/{model}:generateContent"
        headers["x-goog-api-key"] = key
    else:
        host, path = "api.anthropic.com", "/v1/messages"
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    return host, path, headers, wire_body(provider, model, payload)


def wire_body(provider, model, payload):
    """Build the exact JSON used by both budget preflight and HTTP submission."""
    _require(_model(provider, model))
    fmt = payload["text"]["format"]
    system, user, limit = payload["instructions"], payload["input"], payload["max_output_tokens"]
    _require(fmt["type"] == "json_schema" and fmt["strict"] is True and type(fmt["schema"]) is dict
             and type(limit) is int and (0 < limit <= 1024 or (provider == "anthropic" and limit == 2048))
             and type(system) is str and system and type(user) is str and user)
    if provider == "qwen":
        data = {
            "model": model, "max_tokens": limit, "enable_thinking": False, "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": fmt["name"], "strict": True, "schema": fmt["schema"]}},
        }
    elif provider == "gemini":
        data = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": limit, "responseMimeType": "application/json",
                                 "responseJsonSchema": fmt["schema"]},
        }
    else:
        data = {
            "model": model, "system": system, "max_tokens": limit,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"format": {"type": "json_schema", "schema": fmt["schema"]}},
        }
    body = _json(data).encode("utf-8")
    check_wire_size(body, user)
    return body


def _count(data, name, default=None):
    value = data.get(name, default)
    return value if type(value) is int and 0 <= value < 2**31 else None


def _usage(provider, reply, key):
    gemini = provider == "gemini"
    resolved = reply.get("modelVersion" if gemini else "model")
    if not _model(provider, resolved) or key in resolved:
        resolved = None
    data = reply.get("usageMetadata" if gemini else "usage")
    if type(data) is not dict:
        data = {}
    if provider == "qwen":
        inputs = _count(data, "prompt_tokens")
        outputs = _count(data, "completion_tokens")
        details = data.get("prompt_tokens_details", {})
        read = _count(details, "cached_tokens", 0) if type(details) is dict else None
        write = 0
    elif gemini:
        # promptTokenCount already includes the cached portion.
        inputs = _count(data, "promptTokenCount")
        read, write = _count(data, "cachedContentTokenCount", 0), 0
        outputs = _count(data, "candidatesTokenCount")
        thoughts = _count(data, "thoughtsTokenCount", 0)
        outputs = outputs + thoughts if None not in (outputs, thoughts) else None
    else:
        # Messages API reports three disjoint input counters. Output includes thinking.
        inputs = _count(data, "input_tokens")
        read = _count(data, "cache_read_input_tokens", 0)
        write = _count(data, "cache_creation_input_tokens", 0)
        if inputs is not None:
            inputs = inputs + read + write if None not in (read, write) else None
        outputs = _count(data, "output_tokens")
    if read is None or write is None or (inputs is not None and read + write > inputs):
        inputs, read, write = None, 0, 0
    return {"input_tokens": inputs, "output_tokens": outputs, "cache_read_tokens": read,
            "cache_write_tokens": write, "resolved_model": resolved}


def _unique(pairs):
    data = dict(pairs)
    _require(len(pairs) == len(data))
    return data


def _answer(provider, reply, *, voice=False):
    if provider == "qwen":
        candidate, = reply["choices"]
        content = candidate["message"]
        _require(_model(provider, reply["model"]) and candidate["finish_reason"] == "stop"
                 and content["role"] == "assistant" and not content.get("refusal")
                 and not content.get("tool_calls") and not content.get("function_call"))
        block = {"text": content["content"]}
    elif provider == "gemini":
        _require(not reply.get("promptFeedback", {}).get("blockReason"))
        candidate, = reply["candidates"]
        content = candidate["content"]
        _require(candidate["finishReason"] == "STOP" and content["role"] == "model")
        parts = content["parts"]
        _require(type(parts) is list and all(
            type(part.get("text")) is str and type(part.get("thought", False)) is bool
            and part.keys() <= {"text", "thought", "thoughtSignature"} for part in parts))
        block, = [part for part in parts if part.get("thought", False) is False]
    else:
        _require(reply["type"] == "message" and reply["role"] == "assistant"
                 and reply["stop_reason"] == "end_turn")
        parts = reply["content"]
        _require(type(parts) is list and all(part["type"] in ("text", "thinking", "redacted_thinking")
                                             for part in parts))
        block, = [part for part in parts if part["type"] == "text"]
    _require(type(block["text"]) is str)
    data = json.loads(block["text"], object_pairs_hook=_unique)
    expected = {"intent", "changes", "ask"}
    if voice:
        expected.add("voice")
    _require(type(data) is dict and data.keys() == expected)
    return data


def call(provider, model, key, payload):
    """Return (answer, usage) or raise ProviderError with .usage and .stop_reason."""
    usage = {"input_tokens": None, "output_tokens": None, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "resolved_model": None}
    stop_reason = None
    timed_out = False
    turn_expired = False
    try:
        host, path, headers, body = _request(provider, model, key, payload)
        status, raw = _exchange(HTTPSConnection, host, path, headers, body, read_error=True)
        reply = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        usage = _usage(provider, reply, key)
        _require(status == 200 and not reply.get("error"))
        if (provider == "anthropic" and reply.get("error") is None and reply.get("type") == "message"
                and reply.get("role") == "assistant"):
            stop_reason = reply.get("stop_reason")
        schema = payload["text"]["format"]["schema"]
        return _answer(provider, reply, voice="voice" in schema.get("required", ())), usage
    except (deadline.CapacityError, deadline.ConnectFailed):
        raise
    except TimeoutError as exc:
        timed_out = True
        turn_expired = isinstance(exc, deadline.TurnExpired)
    except Exception:
        # Network and decoding exceptions can contain credentials or customer text.
        pass
    error = ProviderError(usage, stop_reason)
    error.timed_out = timed_out
    error.turn_expired = turn_expired
    raise error
