"""OpenAI-compatible adapter with quirk flags (slice 6).

Every provider in the registry speaks (a dialect of) the OpenAI
chat/embeddings shape, including Gemini's OpenAI-compatible
endpoint and local llama.cpp/Ollama on localhost. One adapter,
thin quirk layer:

- ``named_tool_choice_unenforced``: some serves ignore a named
  tool_choice; downgrade to "auto" and validate the returned tool
  JSON locally instead of trusting enforcement.
- ``reasoning_effort_per_model``: send reasoning_effort only to
  models that accept it; a 400 naming an unsupported parameter
  strips that parameter once and records the quirk.
- ``max_completion_tokens``: rename max_tokens.
- ``input_type_embeddings``: embeddings need input_type
  query/passage.
- auth styles: bearer, x-api-key, query, none-local.

The transport is injectable. Tests use a fake transport: no real
keys, no network. The real transport is stdlib urllib, imported
lazily, and receives headers already built by the key vault -- the
adapter itself never holds a key value as an attribute, never logs
headers, and error messages never echo request payloads.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol

from friday.router.providers import ProviderSpec, Role, ROLE_BUDGETS


@dataclass
class TransportResponse:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)
    body: Any = None                # parsed JSON or None
    text: str = ""
    latency_s: float = 0.0

    def header(self, name: str) -> Optional[str]:
        for k, v in self.headers.items():
            if k.lower() == name.lower():
                return v
        return None


class Transport(Protocol):
    def __call__(self, method: str, url: str,
                 headers: Dict[str, str],
                 payload: Optional[Dict[str, Any]],
                 timeout_s: float) -> TransportResponse: ...


def urllib_transport(method: str, url: str,
                     headers: Dict[str, str],
                     payload: Optional[Dict[str, Any]],
                     timeout_s: float) -> TransportResponse:
    """Real transport (stdlib only). Never used in tests."""
    import urllib.error
    import urllib.request
    data = (json.dumps(payload).encode("utf-8")
            if payload is not None else None)
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return TransportResponse(
                status=resp.status, headers=dict(resp.headers),
                body=_maybe_json(raw), text=raw,
                latency_s=time.monotonic() - started)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return TransportResponse(
            status=exc.code,
            headers=dict(exc.headers or {}),
            body=_maybe_json(raw), text=raw,
            latency_s=time.monotonic() - started)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return TransportResponse(
            status=0, headers={}, body=None,
            text=f"transport error: {type(exc).__name__}",
            latency_s=time.monotonic() - started)


class StreamError(RuntimeError):
    """Stream failure carrying HTTP status/detail/headers so the
    router classifies it exactly like a sync failure (breaker
    quarantine, ledger, lifecycle) instead of a generic string."""

    def __init__(self, detail: str, *, status: int = 0,
                 headers: Optional[Dict[str, str]] = None):
        super().__init__(detail)
        self.detail = detail
        self.status = status
        self.headers = headers or {}


def parse_sse_lines(lines):
    """OpenAI SSE -> content deltas. Reasoning deltas dropped
    (thinking-off quirks already set; never speak reasoning)."""
    for line in lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        try:
            obj = json.loads(data)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict) and obj.get("error"):
            err = obj["error"]
            msg = err.get("message", "") if isinstance(err, dict) \
                else str(err)
            code = err.get("code", 0) if isinstance(err, dict) else 0
            try:
                status = int(code)
            except (TypeError, ValueError):
                status = 0
            raise StreamError(redact(str(msg))[:300], status=status)
        for choice in (obj.get("choices") or []):
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if content:
                yield content


def urllib_stream_transport(url, headers, payload, timeout_s):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        method="POST")
    for k, v in headers.items():
        req.add_header(k, v)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "text/event-stream")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if resp.status != 200:
                raise StreamError(
                    f"stream HTTP {resp.status}",
                    status=resp.status,
                    headers=dict(resp.headers or {}))
            yield from parse_sse_lines(resp)
    except urllib.error.HTTPError as exc:
        # Read the error body: "data policy" in it is what lets
        # the router quarantine the model instead of retrying
        # the dead route on every question.
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        raise StreamError(
            _error_detail(TransportResponse(
                status=exc.code, body=_maybe_json(raw),
                text=raw)) or f"stream HTTP {exc.code}",
            status=exc.code,
            headers=dict(exc.headers or {})) from None
    except StreamError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise StreamError(
            f"stream transport {type(exc).__name__}",
            status=0) from None


def _maybe_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


@dataclass
class ChatResult:
    ok: bool
    status: int
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    tool_json_valid: bool = True
    tokens_in: int = 0
    tokens_out: int = 0
    latency_s: float = 0.0
    headers: Dict[str, str] = field(default_factory=dict)
    error_kind: str = ""        # taxonomy label, set by lifecycle
    detail: str = ""            # plain language, never payload/keys
    stripped_params: List[str] = field(default_factory=list)
    response_model: str = ""
    degraded: bool = False


# Parameters a 400 may name as unsupported; stripped once, recorded.
_STRIPPABLE = ("reasoning_effort", "tool_choice", "tools",
               "response_format", "temperature", "max_tokens",
               "max_completion_tokens", "input_type")


class OpenAIAdapter:
    """Speaks to one provider. ``headers_fn`` is supplied by the
    key vault: it builds auth headers inside the broker sink so the
    key value never becomes an adapter attribute or return value.
    """

    def __init__(self, spec: ProviderSpec, base_url: str,
                 transport: Transport,
                 headers_fn: Optional[Callable[[], Dict[str, str]]]
                 = None, stream_transport=None) -> None:
        self.spec = spec
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._headers_fn = headers_fn or (lambda: {})
        self.learned_quirks: List[str] = []
        self._stream_transport = stream_transport

    # -- request building --------------------------------------------
    def _headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        headers.update(self._headers_fn())
        return headers

    def _url(self, path: str) -> str:
        return self.base_url + path

    def build_chat_payload(self, model_id: str, messages: List[dict],
                           *, role: Role = Role.EXECUTOR,
                           stream: bool = False,
                           tools: Optional[List[dict]] = None,
                           tool_choice: Any = None,
                           max_tokens: Optional[int] = None,
                           reasoning: Optional[str] = None,
                           structured: bool = False) -> Dict[str, Any]:
        # HARD free guard (owner rule: always free models).
        # OpenRouter paid ids never leave this process.
        from urllib.parse import urlparse as _up
        _host = (_up(self.base_url).hostname or "").lower()
        if (_host == "openrouter.ai"
                or "free_suffix_models" in self.spec.quirks) and \
                not (model_id.endswith(":free")
                     and len(model_id) > len(":free")):
            raise ValueError(
                f"refused non-free model for {self.spec.id}: "
                f"{model_id}")
        if "paid_frontier_blocklist" in self.spec.quirks:
            from friday.router.providers import (
                CLOUDFLARE_PAID_BLOCKLIST)
            if any(b in model_id.lower()
                   for b in CLOUDFLARE_PAID_BLOCKLIST):
                raise ValueError(
                    f"refused paid-billing model for "
                    f"{self.spec.id}: {model_id}")
        budget = ROLE_BUDGETS[role]
        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": bool(stream),
        }
        # Short factual answers at provider-default temperature
        # (~1.0) garble low-resource languages (measured live:
        # Hinglish/Marathi word salad). Answer/classifier roles
        # sample cool; planner/coder keep provider defaults.
        if role in (Role.ANSWER, Role.CLASSIFIER):
            payload["temperature"] = 0.2
        cap = max_tokens if max_tokens is not None \
            else int(budget["max_tokens"])
        if cap > 0:
            if "max_completion_tokens" in self.spec.quirks:
                payload["max_completion_tokens"] = cap
            else:
                payload["max_tokens"] = cap
        effort = reasoning or str(budget["reasoning"])
        # NV Qwen 400s on reasoning_effort (real test): never send.
        if ("reasoning_effort_per_model" in self.spec.quirks
                and "qwen" not in model_id.lower()):
            payload["reasoning_effort"] = effort
        # Real NVIDIA test 2026-12-20: reasoning_effort=low was
        # ignored and reasoning tokens ate max_tokens, returning
        # content=null. chat_template_kwargs enable_thinking=false
        # fixed it (classifier 0.51s, correct label).
        # Thinking-off also at planner/coder medium: reasoning
        # tokens ate max_tokens and returned empty content.
        if ("chat_template_thinking_off" in self.spec.quirks
                and effort in ("low", "medium")):
            payload["chat_template_kwargs"] = {
                "enable_thinking": False}
        # Real OpenRouter test 2026-12-20: NVIDIA Lightning via
        # OpenRouter ignored reasoning exclude/low and reasoning
        # tokens ate max_tokens (content empty). reasoning
        # effort=none fixed it: classifier 0.54s correct.
        if ("openrouter_reasoning_none" in self.spec.quirks
                and effort in ("low", "medium")):
            payload["reasoning"] = {"effort": "none"}
        if "data_collection_deny" in self.spec.quirks:
            payload["provider"] = {"data_collection": "deny"}
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                if ("named_tool_choice_unenforced" in self.spec.quirks
                        and isinstance(tool_choice, dict)):
                    # Serve may ignore the name; validate locally.
                    payload["tool_choice"] = "auto"
                else:
                    payload["tool_choice"] = tool_choice
        if structured:
            payload["response_format"] = {"type": "json_object"}
        return payload

    # -- calls ---------------------------------------------------------
    def list_models(self, timeout_s: float = 10.0) -> TransportResponse:
        return self._transport("GET", self._url(self.spec.catalogue_path),
                               self._headers(), None, timeout_s)

    def probe_model(self, model_id: str,
                    timeout_s: float = 10.0) -> TransportResponse:
        # Slash in the id is part of the path, not encoded.
        return self._transport(
            "GET", self._url(f"/models/{model_id}"),
            self._headers(), None, timeout_s)

    def chat(self, model_id: str, messages: List[dict], *,
             role: Role = Role.EXECUTOR,
             tools: Optional[List[dict]] = None,
             tool_choice: Any = None,
             max_tokens: Optional[int] = None,
             reasoning: Optional[str] = None,
             structured: bool = False,
             timeout_s: Optional[float] = None) -> ChatResult:
        deadline = timeout_s or float(ROLE_BUDGETS[role]["deadline_s"])
        payload = self.build_chat_payload(
            model_id, messages, role=role, tools=tools,
            tool_choice=tool_choice, max_tokens=max_tokens,
            reasoning=reasoning, structured=structured)
        _started = time.monotonic()
        resp = self._transport("POST", self._url("/chat/completions"),
                               self._headers(), payload, deadline)
        stripped: List[str] = []
        _detail = _error_detail(resp).lower() if resp.status == 400 \
            else ""
        if resp.status == 400 and "degraded" not in _detail:
            # Strip named param; NV Qwen 400 often does not name
            # reasoning_effort, so strip it unnamed once too.
            param = _unsupported_param(resp)
            if param is None and "reasoning_effort" in payload:
                param = "reasoning_effort" 
            if param and param in payload and param != "model":
                payload = {k: v for k, v in payload.items()
                           if k != param}
                stripped.append(param)
                if param not in self.learned_quirks:
                    self.learned_quirks.append(f"strip:{param}")
                _remaining = deadline - (time.monotonic() - _started)
                if _remaining > 0:
                    resp = self._transport(
                        "POST", self._url("/chat/completions"),
                        self._headers(), payload, _remaining)
        return _parse_chat(resp, stripped,
                           requested_model=model_id,
                           detect_reroute=(
                               "silent_reroute_detect"
                               in self.spec.quirks))

    def chat_stream(self, model_id: str, messages: List[dict], *,
                    role: Role = Role.EXECUTOR,
                    timeout_s: Optional[float] = None):
        """Yield content deltas (SSE). Raises RuntimeError with a
        plain detail on HTTP/transport failure before/without
        tokens; caller falls back only if nothing was yielded."""
        deadline = timeout_s or float(
            ROLE_BUDGETS[role]["deadline_s"])
        payload = self.build_chat_payload(
            model_id, messages, role=role, stream=True)
        transport = self._stream_transport or urllib_stream_transport
        yield from transport(
            self._url("/chat/completions"), self._headers(),
            payload, deadline)

    def embeddings(self, model_id: str, inputs: List[str], *,
                   input_type: str = "passage",
                   timeout_s: float = 10.0) -> ChatResult:
        from urllib.parse import urlparse as _up
        _host = (_up(self.base_url).hostname or "").lower()
        if (_host == "openrouter.ai"
                or "free_suffix_models" in self.spec.quirks) and \
                not (model_id.endswith(":free")
                     and len(model_id) > len(":free")):
            raise ValueError(
                f"refused non-free model for {self.spec.id}: "
                f"{model_id}")
        payload: Dict[str, Any] = {"model": model_id, "input": inputs}
        if "input_type_embeddings" in self.spec.quirks:
            payload["input_type"] = input_type
        resp = self._transport("POST", self._url("/embeddings"),
                               self._headers(), payload, timeout_s)
        result = ChatResult(ok=resp.status == 200, status=resp.status,
                            latency_s=resp.latency_s,
                            headers=dict(resp.headers))
        if resp.status == 200 and isinstance(resp.body, dict):
            data = resp.body.get("data") or []
            result.text = f"{len(data)} vectors"
            usage = resp.body.get("usage") or {}
            result.tokens_in = int(usage.get("prompt_tokens", 0))
        else:
            result.detail = _error_detail(resp)
        return result


def _unsupported_param(resp: TransportResponse) -> Optional[str]:
    blob = ""
    if isinstance(resp.body, dict):
        err = resp.body.get("error") or {}
        if isinstance(err, dict):
            blob = " ".join(str(err.get(k, "")) for k in
                            ("message", "param", "code"))
    blob = (blob + " " + (resp.text or "")).lower()
    if "unsupported" not in blob and "unknown" not in blob \
            and "not supported" not in blob and "invalid" not in blob:
        return None
    for param in _STRIPPABLE:
        if param in blob:
            return param
    return None


def _error_detail(resp: TransportResponse) -> str:
    """Plain-language detail from an error body, truncated. Error
    bodies come from the provider; they are never echoed with the
    request, and anything key-shaped is redacted defensively."""
    detail = ""
    if isinstance(resp.body, dict):
        err = resp.body.get("error")
        if isinstance(err, dict):
            detail = str(err.get("message", ""))
            meta = err.get("metadata") or {}
            raw = meta.get("raw") if isinstance(meta, dict) else ""
            if raw:
                # OpenRouter wraps upstream errors in metadata.raw
                # (e.g. DEGRADED); surface it, redacted.
                detail = (detail + " | " + str(raw)[:200]).strip(" |")
        elif isinstance(err, str):
            detail = err
        if not detail:
            detail = str(resp.body.get("detail", ""))
    if not detail:
        detail = (resp.text or "")[:200]
    return redact(detail)[:300]


def redact(text: str) -> str:
    """Defensive redaction of key-shaped strings in any text that
    might reach logs, panel or prompts."""
    import re
    text = re.sub(r"(nvapi|gsk|sk-or|sk|AIza)[-_A-Za-z0-9]{8,}",
                  r"\1-[redacted]", text)
    text = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", text)
    text = re.sub(r'(?i)("?(?:user_id|account_id|api_key|token)"?'
                  r'\s*[:=]\s*"?)[^"\s,}]+', r"\1[redacted]", text)
    return text


def _parse_chat(resp: TransportResponse,
                stripped: List[str], *,
                requested_model: str = "",
                detect_reroute: bool = False) -> ChatResult:
    result = ChatResult(ok=False, status=resp.status,
                        latency_s=resp.latency_s,
                        headers=dict(resp.headers),
                        stripped_params=list(stripped))
    if resp.status != 200 or not isinstance(resp.body, dict):
        result.detail = _error_detail(resp)
        return result
    result.response_model = str(resp.body.get("model") or "")
    blob = str(resp.body).lower()
    result.degraded = "degraded" in blob
    if detect_reroute and requested_model and \
            result.response_model and \
            result.response_model != requested_model:
        result.detail = (
            f"silent reroute detected: requested "
            f"{requested_model}, provider answered as "
            f"{result.response_model}; result rejected")
        result.error_kind = "silent_reroute"
        return result
    choices = resp.body.get("choices") or []
    if not choices:
        result.detail = "empty response (no choices)"
        return result
    message = (choices[0] or {}).get("message") or {}
    result.text = str(message.get("content") or "")
    calls = message.get("tool_calls") or []
    parsed: List[Dict[str, Any]] = []
    valid = True
    for call in calls:
        fn = (call or {}).get("function") or {}
        args_raw = fn.get("arguments", "{}")
        try:
            args = (json.loads(args_raw)
                    if isinstance(args_raw, str) else args_raw)
            if not isinstance(args, dict):
                valid = False
                args = {}
        except ValueError:
            valid = False
            args = {}
        parsed.append({"name": str(fn.get("name", "")), "arguments": args})
    result.tool_calls = parsed
    result.tool_json_valid = valid
    usage = resp.body.get("usage") or {}
    result.tokens_in = int(usage.get("prompt_tokens", 0))
    result.tokens_out = int(usage.get("completion_tokens", 0))
    result.ok = bool(result.text or parsed)
    if not result.ok:
        result.detail = ("degraded upstream: empty response"
                         if result.degraded else "empty response")
    return result
