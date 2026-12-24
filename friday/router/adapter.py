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
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol

from friday.router.providers import (ProviderConfigError,
                                     ProviderSpec, Role,
                                     ROLE_BUDGETS, parse_bool)

_MAX_MESSAGES = 1000
_MAX_MESSAGE_CHARS = 4_000_000
_MAX_TOOLS = 128
_MAX_TOOL_CALLS = 64



def _canon(value) -> str:
    """Canonical verdict/key spelling: fullwidth, zero-width,
    camelCase and separator variants are one identity."""
    if not isinstance(value, str):
        return ""
    import re as _re
    import unicodedata as _ud
    text = "".join(ch for ch in _ud.normalize("NFKC", value)
                   if _ud.category(ch) != "Cf")
    text = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return _re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _claim_ok(value) -> bool:
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value == 1) or _canon(value) in (
                                 "true", "yes", "on", "1", "ok",
                                 "success", "done", "verified",
                                 "completed", "passed", "finished",
                                 "complete")


def _flag_set(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, int) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return _canon(value) not in (
            "", "false", "no", "off", "0", "none", "error_free",
            "no_error", "not_failed", "failure_free")
    return True


_FAILURE_STATUSES = frozenset({
    "failed", "failure", "error", "denied", "killed",
    "cancelled", "canceled", "partial", "incomplete", "unknown",
    "timeout", "timed_out", "refused", "landed_unknown",
    "needs_approval", "queued", "blocked", "paused",
    "human_lane", "waiting", "not_completed", "not_done",
    "pending", "running", "skipped", "unverified",
    "not_started", "in_progress", "needs_choice", "incomplete",
    "needs_choice", "awaiting_approval", "approval_needed"})


def _record_failure(record) -> bool:
    """Explicit failure evidence in a verdict record, under any
    canonical key/status spelling. Benign error_free/error_code=0
    and author/verification_status fields stay clean."""
    if not isinstance(record, dict):
        return True
    for key, value in list(record.items())[:256]:
        name = _canon(key)
        if name in ("error", "errors", "failed", "is_failed", "has_failed",
                    "truncated", "is_truncated", "landed_unknown",
                    "needs_approval", "refusal", "refused",
                    "blocked", "cancelled", "canceled"):
            if _flag_set(value):
                return True
        elif name in ("error_code", "status_code", "http_status",
                      "code"):
            if isinstance(value, bool) or value is None:
                if value is not None:
                    return True
            elif isinstance(value, (int, float)):
                if value not in (0, 200, 201, 202, 204) and not (
                        name == "code" and value == 0):
                    # error_code=0 is benign; a bare code is only
                    # failure evidence when it is an HTTP error.
                    if name != "code" or value >= 400:
                        return True
            elif _canon(value) not in ("", "0", "ok", "success",
                                       "none", "error_free"):
                return True
        elif name == "status":
            if value is not None and not isinstance(value, str):
                if isinstance(value, (int, float)) and not isinstance(
                        value, bool):
                    if value >= 400:
                        return True
                else:
                    return True
            elif _canon(value) in _FAILURE_STATUSES:
                return True
        elif name in ("ok", "success", "done", "verified",
                      "completed", "passed", "finished",
                      "complete", "is_done", "is_complete",
                      "is_success", "succeeded"):
            if not _claim_ok(value):
                return True
        elif name in ("finish_reason", "finishreason"):
            if _canon(value) in ("length", "content_filter",
                                 "error", "max_tokens", "refusal",
                                 "incomplete", "failed"):
                return True
    return False

def _is_finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _clean_timeout(value, default: float) -> float:
    """Finite bounded timeout. NaN/inf passed straight to
    urlopen hangs forever; negative/zero is not a deadline."""
    if not _is_finite_number(value) or value <= 0:
        return float(default)
    return max(0.1, min(float(value), 600.0))


def _clean_count(value, cap: int = 10_000_000) -> int:
    if not _is_finite_number(value):
        return 0
    return max(0, min(int(value), cap))


def _clean_model_id(model_id) -> str:
    if not isinstance(model_id, str) or not model_id.strip() \
            or len(model_id) > 256 or any(
                c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f
                for c in model_id):
        raise ValueError("invalid model id; no request was sent")
    return model_id.strip()


def _validate_messages(messages) -> List[dict]:
    """Bounded prompt: count + total chars. An unbounded
    message list is unbounded quota/memory at the provider."""
    if not isinstance(messages, (list, tuple)) \
            or len(messages) > _MAX_MESSAGES:
        raise ValueError("messages must be a bounded list")
    total = 0
    out = []
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("each message must be an object")
        try:
            total += len(json.dumps(message, default=str))
        except (TypeError, ValueError):
            raise ValueError("message is not serialisable")
        if total > _MAX_MESSAGE_CHARS:
            raise ValueError("prompt too large; compact first")
        out.append(message)
    return out


def _validate_tools(tools):
    if tools is None:
        return None
    if not isinstance(tools, (list, tuple)) \
            or len(tools) > _MAX_TOOLS:
        raise ValueError("tools must be a bounded list")
    if len(json.dumps(list(tools), default=str)) > 1_000_000:
        raise ValueError("tools payload too large")
    return list(tools)


_SECRET_HEADER_PARTS = (
    "authorization", "cookie", "apikey", "authtoken",
    "accesstoken", "refreshtoken", "session", "secret",
    "password", "passwd", "credential", "bearer", "privatekey",
    "accesskey", "signingkey", "verificationcode",
    "recoverycode", "passkey", "seedphrase", "mnemonic")
_SECRET_HEADER_SEGMENTS = frozenset({
    "auth", "token", "csrf", "xsrf", "otp", "pin", "jwt",
    "signature", "secret", "password", "passwd", "cookie",
    "credential", "credentials", "bearer", "session"})


def _is_secret_header(name: str) -> bool:
    import re as _re
    import unicodedata as _ud
    folded = "".join(
        ch for ch in _ud.normalize("NFKC", name)
        if _ud.category(ch) != "Cf").lower()
    compact = _re.sub(r"[^a-z0-9]", "", folded)
    segments = [seg for seg in _re.split(r"[^a-z0-9]+", folded)
                if seg]
    return compact in ("auth", "token", "key", "xauth") or any(
        part in compact for part in _SECRET_HEADER_PARTS) or any(
        seg in _SECRET_HEADER_SEGMENTS for seg in segments)


def _sanitize_headers(headers: Any) -> Dict[str, str]:
    """Response headers safe to carry/log: secret-named headers
    (apikey/session/auth-token spellings included, whose plain
    values redact() cannot recognise) are dropped, values are
    redacted over a wider window than shown, and duplicate
    case-insensitive names with conflicting values are
    ambiguous evidence, so neither wins."""
    if not isinstance(headers, dict):
        return {}
    if len(headers) > 512:
        # A conflicting duplicate past the scan bound would
        # make the kept set fabricated evidence.
        return {}
    out: Dict[str, str] = {}
    seen: Dict[str, str] = {}
    ambiguous = set()
    for key, value in list(headers.items())[:512]:
        if not isinstance(key, str) or not isinstance(value, str) \
                or not key.strip() or len(key.strip()) > 128 \
                or any(ch.isspace() or ord(ch) < 0x20
                       or ord(ch) == 0x7F or ch == ":"
                       for ch in key.strip()) \
                or any(ord(ch) < 0x20 or ord(ch) == 0x7F
                       for ch in value):
            continue
        name = key.strip()
        lowered = _canon(name)
        if _is_secret_header(name):
            continue
        clean = redact(value[:20000])[:300]
        if lowered in seen and seen[lowered] != clean:
            ambiguous.add(lowered)
            continue
        seen[lowered] = clean
        out.setdefault(name, clean)
    return {k: v for k, v in out.items()
            if _canon(k) not in ambiguous}


@dataclass
class TransportResponse:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)
    body: Any = None                # parsed JSON or None
    text: str = ""
    latency_s: float = 0.0

    def __repr__(self) -> str:
        # Body/text/headers are provider payload: a repr in a
        # log must never carry them verbatim.
        return (f"TransportResponse(status={self.status!r}, "
                f"headers={sorted(_sanitize_headers(self.headers))!r}, "
                f"body={'set' if self.body is not None else None}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0}, "
                f"latency_s={self.latency_s!r})")

    def header(self, name: str) -> Optional[str]:
        if not isinstance(self.headers, dict) \
                or not isinstance(name, str):
            return None
        values = [v for k, v in self.headers.items()
                  if isinstance(k, str)
                  and _canon(k) == _canon(name)
                  and isinstance(v, str)]
        if not values or len(set(values)) > 1:
            return None  # absent or ambiguous duplicate
        return values[0]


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
            from friday.safety.web_fetch import capped_read
            raw = capped_read(resp, 4_000_000).decode(
                "utf-8", "replace")
            return TransportResponse(
                status=resp.status, headers=dict(resp.headers),
                body=_maybe_json(raw), text=raw,
                latency_s=time.monotonic() - started)
    except urllib.error.HTTPError as exc:
        from friday.safety.web_fetch import capped_read
        raw = capped_read(exc, 4_000_000).decode("utf-8", "replace")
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
        detail = redact(detail[:20000])[:300] \
            if isinstance(detail, str) else "stream error"
        super().__init__(detail)
        self.detail = detail
        self.status = status if isinstance(status, int) \
            and not isinstance(status, bool) \
            and 0 <= status <= 999 else 0
        self.headers = _sanitize_headers(headers)


def parse_sse_lines(lines):
    """OpenAI SSE -> content deltas. Reasoning deltas dropped
    (thinking-off quirks already set; never speak reasoning)."""
    _count = 0
    _total_chars = 0
    for line in lines:
        _count += 1
        if _count > 100000:
            raise StreamError("stream too many events", status=0)
        if not isinstance(line, (str, bytes)):
            raise StreamError("stream malformed event", status=0)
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
            # A malformed/truncated delta skipped silently
            # presented a partial stream as complete.
            raise StreamError("stream malformed event", status=0)
        if not isinstance(obj, dict):
            raise StreamError("stream malformed event", status=0)
        _err_value = next(
            (v for k, v in obj.items() if _canon(k) == "error"),
            None)
        if _err_value:
            err = _err_value
            msg = err.get("message", "") if isinstance(err, dict) \
                else ""
            code = err.get("code", 0) if isinstance(err, dict) else 0
            if isinstance(code, str) and code.strip().isdigit():
                code = int(code.strip())
            try:
                status = int(code) if not isinstance(code, bool) \
                    and _is_finite_number(code) else 0
            except (TypeError, ValueError, OverflowError):
                status = 0
            raise StreamError(redact(str(msg))[:300], status=status)
        if _record_failure(obj):
            raise StreamError("stream explicit failure", status=0)
        if "choices" not in obj:
            continue  # usage-only chunk
        choices = obj.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            # A corrupt choices shape, or several alternative
            # choices in one event (concatenating them counts
            # duplicate evidence as one answer), is malformed
            # -- never a complete stream.
            raise StreamError("stream malformed event", status=0)
        for choice in choices:
            if not isinstance(choice, dict):
                raise StreamError("stream malformed event",
                                  status=0)
            index = choice.get("index", 0)
            if isinstance(index, bool) or index != 0:
                raise StreamError("stream malformed event",
                                  status=0)
            finish = next(
                (v for k, v in choice.items()
                 if _canon(k) == "finish_reason"), None)
            if finish is not None and not (
                    isinstance(finish, str)
                    and _canon(finish) in (
                        "stop", "tool_calls", "function_call")):
                # Truncated/filtered/unknown/corrupt finish is
                # not a complete answer, however much text
                # already arrived. Missing finish stays allowed.
                raise StreamError(
                    "stream ended incomplete", status=0)
            delta = choice.get("delta")
            if delta is None:
                continue
            if not isinstance(delta, dict):
                raise StreamError("stream malformed event",
                                  status=0)
            if any(_canon(k) == "refusal" and v
                   for k, v in delta.items()):
                raise StreamError("stream refused", status=0)
            if delta.get("tool_calls") or delta.get("function_call"):
                # This parser yields text only; presenting a
                # tool-call stream as a complete text answer
                # drops the requested action.
                raise StreamError(
                    "stream tool call not representable", status=0)
            content = delta.get("content")
            if content is not None \
                    and not isinstance(content, str):
                raise StreamError("stream malformed event",
                                  status=0)
            if isinstance(content, str) and content:
                if len(content) > 100000:
                    raise StreamError(
                        "stream delta too large", status=0)
                _total_chars += len(content)
                if _total_chars > 1000000:
                    raise StreamError(
                        "stream answer too large", status=0)
                yield content
    # EOF without [DONE] is a truncated stream, not a
    # complete answer however much text already arrived.
    raise StreamError("stream ended without [DONE]", status=0)


def _capped_lines(resp, *, total_cap=8_000_000, line_cap=1_000_000):
    """SSE line iteration under total+per-line hard caps: a
    hostile/broken provider stream cannot buffer unbounded."""
    total = 0
    while total < total_cap:
        line = resp.readline(line_cap + 1)
        if not line:
            return
        total += len(line)
        yield line[:line_cap]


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
            yield from parse_sse_lines(_capped_lines(resp))
    except urllib.error.HTTPError as exc:
        # Read the error body: "data policy" in it is what lets
        # the router quarantine the model instead of retrying
        # the dead route on every question.
        try:
            from friday.safety.web_fetch import capped_read
            raw = capped_read(exc, 65536).decode("utf-8", "replace")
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

    def __post_init__(self) -> None:
        # Corrupt/mutated fields fail closed: ok="false"/1, an
        # error_kind beside ok, or an HTTP error status beside
        # ok is a failed call, never a success to act on.
        self.status = self.status if isinstance(self.status, int) \
            and not isinstance(self.status, bool) \
            and 0 <= self.status <= 999 else 0
        self.text = self.text if isinstance(self.text, str) \
            and len(self.text) <= 1_000_000 else ""
        if not isinstance(self.tool_calls, list) \
                or len(self.tool_calls) > _MAX_TOOL_CALLS \
                or not all(isinstance(c, dict)
                           for c in self.tool_calls):
            self.tool_calls = []
            self.tool_json_valid = False
        self.tool_json_valid = self.tool_json_valid is True
        self.tokens_in = _clean_count(self.tokens_in)
        self.tokens_out = _clean_count(self.tokens_out)
        self.latency_s = max(0.0, min(float(self.latency_s), 3600.0)) \
            if _is_finite_number(self.latency_s) else 0.0
        self.headers = _sanitize_headers(self.headers)
        self.error_kind = self.error_kind.strip()[:64] \
            if isinstance(self.error_kind, str) else "malformed"
        self.detail = redact(self.detail[:20000])[:300] \
            if isinstance(self.detail, str) else ""
        self.stripped_params = [
            redact(p[:20000])[:64] for p in self.stripped_params[:8]
            if isinstance(p, str)] \
            if isinstance(self.stripped_params, (list, tuple)) else []
        self.response_model = redact(
            self.response_model[:20000])[:256] \
            if isinstance(self.response_model, str) else ""
        self.degraded = self.degraded is True
        _detail_canon = _canon(self.detail)
        detail_failure = _detail_canon.startswith((
            "error_", "failed", "failure", "not_completed",
            "incomplete", "unknown", "refused")) and \
            not _detail_canon.startswith((
                "error_free", "failure_free", "no_error",
                "not_failed"))
        if _canon(self.error_kind) in (
                "", "none", "error_free", "no_error",
                "not_failed", "failure_free"):
            self.error_kind = ""
        self.ok = self.ok is True and not self.error_kind \
            and 200 <= self.status < 300 \
            and self.tool_json_valid \
            and bool(self.text.strip() or self.tool_calls) \
            and not detail_failure

    def __repr__(self) -> str:
        return (f"ChatResult(ok={self.ok!r}, "
                f"status={self.status!r}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0}, "
                f"tool_calls={len(self.tool_calls) if isinstance(self.tool_calls, list) else 0}, "
                f"error_kind={self.error_kind!r}, "
                f"detail={redact(self.detail[:20000])[:120]!r})"
                if isinstance(self.detail, str) else
                f"ChatResult(ok={self.ok!r}, status={self.status!r})")


# Parameters a 400 may name as unsupported; stripped once, recorded.
# Only semantically-neutral params may be stripped for the
# one retry. Dropping tools/tool_choice/response_format
# changes what was asked and a plain answer then masquerades
# as the tool/structured result (landed-unknown duplicate).
_STRIPPABLE = ("reasoning_effort", "temperature", "max_tokens",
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
        # Defence in depth behind the registry: no request is
        # ever built on an unresolved template, however the
        # adapter was constructed (direct spec.base_url
        # included).  The configured value is never echoed.
        if not isinstance(base_url, str) or not base_url.strip() \
                or "{" in base_url or "}" in base_url:
            raise ProviderConfigError(
                "unresolved_url_template",
                f"{spec.name} is not ready: its endpoint URL "
                "template is unresolved (a required account id "
                "or similar value is missing/invalid); no "
                "request was sent",
                provider_id=spec.id)
        # Defence in depth behind the registry, however the
        # adapter was constructed: https (http loopback only),
        # no embedded credentials/query, never Groq.
        from friday.router.providers import _validate_base_url
        try:
            _parsed, _host = _validate_base_url(base_url)
        except ValueError:
            raise ProviderConfigError(
                "invalid_base_url",
                f"{spec.name} is not ready: its endpoint URL "
                "was refused; no request was sent",
                provider_id=spec.id)
        if _host == "groq.com" or _host.endswith(".groq.com"):
            raise ProviderConfigError(
                "unsupported_provider",
                "groq is not a JARVIS provider; no request "
                "was sent", provider_id=spec.id)
        self._host = _host
        self.base_url = base_url.strip().rstrip("/")
        self._transport = transport
        self._headers_fn = headers_fn or (lambda: {})
        self.learned_quirks: List[str] = []
        self._stream_transport = stream_transport

    # -- request building --------------------------------------------
    def _headers(self, *, require_auth: bool = False) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        supplied = self._headers_fn()
        _seen_headers = {}
        if isinstance(supplied, dict):
            import re as _re
            for k, v in list(supplied.items())[:32]:
                # Header injection / request smuggling shapes
                # never reach the transport: CRLF in a NAME
                # was carried verbatim, and Host/Content-Length
                # overrides desync the real request.
                if not isinstance(k, str) or not isinstance(v, str):
                    continue
                if not _re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}", k):
                    continue
                if k.lower() in ("host", "content-length",
                                 "transfer-encoding", "connection"):
                    continue
                if len(v) > 8192 or any(
                        ord(c) < 0x20 or ord(c) == 0x7f for c in v):
                    continue
                _identity = _canon(k)
                if _identity in _seen_headers and \
                        _seen_headers[_identity] != v:
                    # Duplicate header identity with conflicting
                    # values is ambiguous: neither wins.
                    for _existing in list(headers):
                        if _canon(_existing) == _identity:
                            del headers[_existing]
                    _seen_headers[_identity] = None
                    continue
                if _seen_headers.get(_identity) is None and \
                        _identity in _seen_headers:
                    continue
                _seen_headers[_identity] = v
                headers[k] = v
        if require_auth and self.spec.needs_key is True \
                and self.spec.auth != "none-local" and not any(
                    k.lower() in ("authorization", "x-api-key")
                    and v.strip() for k, v in headers.items()):
            # Key vanished / toggle off between routing and
            # the call: never send the prompt payload to a
            # cloud endpoint unauthenticated.
            raise RuntimeError(
                "no key available for this provider; "
                "payload not sent")
        return headers

    def _revalidate_base_url(self) -> str:
        """Re-check base_url at request time: a mutated
        attribute must not carry auth headers to a host the
        constructor would have refused (Groq included), and
        _host must describe the URL actually used."""
        base_url = getattr(self, "base_url", "")
        if not isinstance(base_url, str) or not base_url.strip() \
                or "{" in base_url or "}" in base_url:
            raise ProviderConfigError(
                "unresolved_url_template",
                f"{self.spec.name} is not ready: its endpoint "
                "URL template is unresolved; no request was "
                "sent", provider_id=self.spec.id)
        from friday.router.providers import _validate_base_url
        try:
            _parsed, host = _validate_base_url(base_url)
        except ValueError:
            raise ProviderConfigError(
                "invalid_base_url",
                f"{self.spec.name} is not ready: its endpoint "
                "URL was refused; no request was sent",
                provider_id=self.spec.id)
        if host == "groq.com" or host.endswith(".groq.com"):
            raise ProviderConfigError(
                "unsupported_provider",
                "groq is not a JARVIS provider; no request "
                "was sent", provider_id=self.spec.id)
        self._host = host
        self.base_url = base_url.strip().rstrip("/")
        quirks = getattr(self.spec, "quirks", ())
        if not isinstance(quirks, (tuple, list, set, frozenset)):
            # A corrupt string quirks value substring-matches
            # quirk names; it is not a quirk set.
            try:
                object.__setattr__(self.spec, "quirks", ())
            except Exception:
                pass
        return host

    def _url(self, path: str) -> str:
        self._revalidate_base_url()
        if "{" in path or "}" in path:
            raise ProviderConfigError(
                "unresolved_url_template",
                f"{self.spec.name} is not ready: its request "
                "path template is unresolved; no request was "
                "sent", provider_id=self.spec.id)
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
        model_id = _clean_model_id(model_id)
        messages = _validate_messages(messages)
        tools = _validate_tools(tools)
        if not isinstance(role, Role):
            try:
                role = Role(str(role).strip().lower())
            except ValueError:
                raise ValueError(f"unknown role {role!r}")
        _host = self._revalidate_base_url()
        _is_openrouter = _host == "openrouter.ai" \
            or _host.endswith(".openrouter.ai")
        if (_is_openrouter
                or "free_suffix_models" in self.spec.quirks) and \
                not (model_id.endswith(":free")
                     and len(model_id) > len(":free")):
            raise ValueError(
                f"refused non-free model for {self.spec.id}: "
                f"{model_id}")
        _model_spec = self.spec.model(model_id)
        if (_is_openrouter
                or "data_collection_deny" in self.spec.quirks) and \
                (_model_spec is None
                 or _model_spec.deny_compatible is not True):
            # Defense in depth behind routing: a deny
            # provider only ever sends models measured
            # deny-compatible.  Unknown/unprobed ids fail
            # closed locally instead of burning quota on a
            # 404, and deny is never dropped to retry.
            raise ValueError(
                f"refused non-deny-compatible model for "
                f"{self.spec.id}: {model_id}")
        if _model_spec is not None \
                and _model_spec.tools_required is True \
                and not tools:
            # Tool-only endpoint: refuse locally instead of
            # burning quota on a guaranteed 400 plain-chat call.
            raise ValueError(
                f"refused tool-less request to tool-only model "
                f"{self.spec.id}: {model_id}")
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
            "stream": parse_bool(stream, default=False,
                                 field_name="stream"),
        }
        # Short factual answers at provider-default temperature
        # (~1.0) garble low-resource languages (measured live:
        # Hinglish/Marathi word salad). Answer/classifier roles
        # sample cool; planner/coder keep provider defaults.
        if role in (Role.ANSWER, Role.CLASSIFIER):
            payload["temperature"] = 0.2
        if isinstance(max_tokens, bool) or not isinstance(
                max_tokens, (int, float)) \
                or not _is_finite_number(max_tokens) \
                or max_tokens <= 0:
            cap = int(budget["max_tokens"])
        else:
            cap = max(1, min(int(max_tokens), 32768))
        effort = reasoning if reasoning in (
            "none", "low", "medium", "high") \
            else str(budget["reasoning"])
        # Reasoning-token headroom: on reasoning models the
        # hidden reasoning tokens are charged against
        # max_tokens, so a small caller cap (or a short role
        # budget) can be eaten whole and content comes back
        # null (measured live: 64/64 reasoning tokens, empty
        # answer).  Short roles on a provider known to burn
        # reasoning tokens reserve a floor cap; the cap is a
        # ceiling, not consumption, so headroom costs
        # nothing when thinking-off is honoured.
        if role in (Role.ANSWER, Role.CLASSIFIER,
                    Role.EXECUTOR) and (
                "chat_template_thinking_off" in self.spec.quirks
                or "openrouter_reasoning_none"
                in self.spec.quirks
                or "reasoning_effort_per_model"
                in self.spec.quirks):
            cap = max(cap, 512)
        if cap > 0:
            if "max_completion_tokens" in self.spec.quirks:
                payload["max_completion_tokens"] = cap
            else:
                payload["max_tokens"] = cap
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
        # An explicit reasoning="none" is the strongest form
        # of the same request, so it maps to thinking-off
        # too (reasoning_effort=none alone is ignored the
        # same way low was).
        if ("chat_template_thinking_off" in self.spec.quirks
                and effort in ("none", "low", "medium")):
            payload["chat_template_kwargs"] = {
                "enable_thinking": False}
        # Real OpenRouter test 2026-12-20: NVIDIA Lightning via
        # OpenRouter ignored reasoning exclude/low and reasoning
        # tokens ate max_tokens (content empty). reasoning
        # effort=none fixed it: classifier 0.54s correct.
        if "openrouter_reasoning_none" in self.spec.quirks:
            if _model_spec is not None and \
                    _model_spec.reasoning_mandatory:
                # Reasoning-mandatory endpoint (400 on
                # effort=none, measured live): send a real
                # effort at the role's level instead.
                payload["reasoning"] = {"effort": (
                    "low" if effort in ("none", "low")
                    else effort)}
            elif effort in ("none", "low", "medium"):
                payload["reasoning"] = {"effort": "none"}
        if _is_openrouter \
                or "data_collection_deny" in self.spec.quirks:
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
        if parse_bool(structured, default=False,
                      field_name="structured"):
            payload["response_format"] = {"type": "json_object"}
        return payload

    # -- calls ---------------------------------------------------------
    def _catalogue_url(self, *, query=None, url=None) -> str:
        """Catalogue endpoint URL for one page.

        ``query`` adds/replaces pagination params on the seeded
        catalogue path. ``url`` is a provider-supplied next-page
        link (Link header / body): it is followed only when it
        resolves to the exact catalogue endpoint on the exact
        base origin, so a hostile/broken catalogue can never
        redirect the auth header to another host, scheme, port
        or path. Anything else raises ValueError before any
        request is sent; the caller treats that as an
        incomplete catalogue, never as removals."""
        from urllib.parse import (parse_qsl, quote, urlencode,
                                  urljoin, urlsplit, urlunsplit)
        endpoint = self._url(self.spec.catalogue_path)
        if url is not None:
            if not isinstance(url, str) or not url.strip() \
                    or len(url) > 4096 or any(
                        c <= " " or c == "\x7f" for c in url):
                raise ValueError("invalid catalogue next link")
            resolved = urljoin(endpoint, url.strip())
            base = urlsplit(self.base_url)
            want = urlsplit(endpoint)
            got = urlsplit(resolved)
            if got.scheme != base.scheme \
                    or got.hostname != base.hostname \
                    or got.port != base.port \
                    or got.username or got.password \
                    or got.path != want.path:
                raise ValueError(
                    "catalogue next link leaves the provider "
                    "catalogue endpoint; not followed")
            return urlunsplit((got.scheme, got.netloc, got.path,
                               got.query, ""))
        if not query:
            return endpoint
        parts = urlsplit(endpoint)
        params = dict(parse_qsl(parts.query,
                                keep_blank_values=True))
        for key, value in query.items():
            if not isinstance(key, str) or not key \
                    or len(key) > 64 or any(
                        c <= " " or c == "\x7f" for c in key) \
                    or not isinstance(value, str) \
                    or len(value) > 2048 or any(
                        c < " " or c == "\x7f" for c in value):
                raise ValueError("invalid catalogue page query")
            params[key] = value
        return urlunsplit((parts.scheme, parts.netloc, parts.path,
                           urlencode(params, quote_via=quote), ""))

    def list_models(self, timeout_s: float = 10.0, *,
                    query=None, url=None) -> TransportResponse:
        return self._transport(
            "GET", self._catalogue_url(query=query, url=url),
            self._headers(), None, _clean_timeout(timeout_s, 10.0))

    def probe_model(self, model_id: str,
                    timeout_s: float = 10.0) -> TransportResponse:
        # Slash in the id is part of the path, not encoded --
        # but dot segments/query/fragment would walk the auth
        # header to a different endpoint on the host.
        model_id = _clean_model_id(model_id)
        if any(seg in (".", "..") for seg in model_id.split("/")) \
                or any(c in model_id for c in "?#\\%"):
            raise ValueError(
                "invalid model id; no request was sent")
        return self._transport(
            "GET", self._url(f"/models/{model_id}"),
            self._headers(), None, _clean_timeout(timeout_s, 10.0))

    def chat(self, model_id: str, messages: List[dict], *,
             role: Role = Role.EXECUTOR,
             tools: Optional[List[dict]] = None,
             tool_choice: Any = None,
             max_tokens: Optional[int] = None,
             reasoning: Optional[str] = None,
             structured: bool = False,
             timeout_s: Optional[float] = None) -> ChatResult:
        if not isinstance(role, Role):
            try:
                role = Role(str(role).strip().lower())
            except ValueError:
                raise ValueError(f"unknown role {role!r}")
        deadline = _clean_timeout(
            timeout_s, float(ROLE_BUDGETS[role]["deadline_s"]))
        payload = self.build_chat_payload(
            model_id, messages, role=role, tools=tools,
            tool_choice=tool_choice, max_tokens=max_tokens,
            reasoning=reasoning, structured=structured)
        _started = time.monotonic()
        resp = self._transport(
            "POST", self._url("/chat/completions"),
            self._headers(require_auth=True), payload, deadline)
        stripped: List[str] = []
        _detail = _error_detail(resp).lower() if resp.status == 400 \
            else ""
        if resp.status == 400 and "degraded" not in _detail:
            # Strip named param; NV Qwen 400 often does not name
            # reasoning_effort, so strip it unnamed once too.
            param = _unsupported_param(resp)
            if param is None and "reasoning_effort" in payload \
                    and not any(name in _detail for name in (
                        "tools", "tool_choice", "response_format")):
                # Unnamed-400 fallback only when the provider
                # did not name a semantic param we must keep.
                param = "reasoning_effort"
            _spec = self.spec.model(model_id)
            if param and param in payload and param != "model" \
                    and not (param == "tools" and _spec is not None
                             and _spec.tools_required):
                payload = {k: v for k, v in payload.items()
                           if k != param}
                stripped.append(param)
                # Dedupe on the stored form: checking the bare
                # param grew the list with one duplicate per
                # call, unbounded.
                learned = f"strip:{param}"
                if learned not in self.learned_quirks \
                        and len(self.learned_quirks) < 64:
                    self.learned_quirks.append(learned)
                _remaining = deadline - (time.monotonic() - _started)
                if _remaining > 0:
                    resp = self._transport(
                        "POST", self._url("/chat/completions"),
                        self._headers(require_auth=True), payload,
                        _clean_timeout(_remaining, deadline))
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
        if not isinstance(role, Role):
            try:
                role = Role(str(role).strip().lower())
            except ValueError:
                raise ValueError(f"unknown role {role!r}")
        deadline = _clean_timeout(
            timeout_s, float(ROLE_BUDGETS[role]["deadline_s"]))
        payload = self.build_chat_payload(
            model_id, messages, role=role, stream=True)
        transport = self._stream_transport or urllib_stream_transport
        yield from transport(
            self._url("/chat/completions"),
            self._headers(require_auth=True), payload, deadline)

    def embeddings(self, model_id: str, inputs: List[str], *,
                   input_type: str = "passage",
                   timeout_s: float = 10.0) -> ChatResult:
        model_id = _clean_model_id(model_id)
        # Revalidate at request time like chat: a mutated
        # base_url must not carry embeddings (often personal
        # memory text) to a host the stale _host never saw,
        # bypassing the free/deny hard rules.
        _host = self._revalidate_base_url()
        _is_openrouter = _host == "openrouter.ai" \
            or _host.endswith(".openrouter.ai")
        if (_is_openrouter
                or "free_suffix_models" in self.spec.quirks) and \
                not (model_id.endswith(":free")
                     and len(model_id) > len(":free")):
            raise ValueError(
                f"refused non-free model for {self.spec.id}: "
                f"{model_id}")
        if _is_openrouter \
                or "data_collection_deny" in self.spec.quirks:
            _model_spec = self.spec.model(model_id)
            if _model_spec is None \
                    or _model_spec.deny_compatible is not True:
                raise ValueError(
                    f"refused non-deny-compatible model for "
                    f"{self.spec.id}: {model_id}")
        if not isinstance(inputs, (list, tuple)) or not inputs \
                or len(inputs) > 256 or not all(
                    isinstance(i, str) and len(i) <= 100000
                    for i in inputs):
            raise ValueError("embedding inputs must be bounded text")
        if input_type not in ("passage", "query"):
            input_type = "passage"
        payload: Dict[str, Any] = {"model": model_id,
                                   "input": list(inputs)}
        if _is_openrouter \
                or "data_collection_deny" in self.spec.quirks:
            payload["provider"] = {"data_collection": "deny"}
        if "input_type_embeddings" in self.spec.quirks:
            payload["input_type"] = input_type
        resp = self._transport(
            "POST", self._url("/embeddings"),
            self._headers(require_auth=True),
            payload, _clean_timeout(timeout_s, 10.0))
        headers = dict(resp.headers) \
            if isinstance(resp.headers, dict) else {}
        latency = resp.latency_s if isinstance(
            resp.latency_s, (int, float)) \
            and not isinstance(resp.latency_s, bool) \
            and _is_finite_number(resp.latency_s) else 0.0
        result = ChatResult(ok=False, status=resp.status,
                            latency_s=max(0.0, float(latency)),
                            headers=headers)
        if resp.status == 200 and isinstance(resp.body, dict) \
                and not resp.body.get("error"):
            data = resp.body.get("data")
            vectors = []
            if isinstance(data, list) and len(data) == len(inputs):
                # Rows carry their input index: a shuffled or
                # duplicate-index response zipped positionally
                # pairs vectors with the wrong texts.
                indexes = [row.get("index") if isinstance(
                    row, dict) else None for row in data]
                if all(isinstance(i, int)
                       and not isinstance(i, bool)
                       for i in indexes):
                    if sorted(indexes) != list(range(len(data))):
                        data = []
                    else:
                        data = [row for _, row in sorted(
                            zip(indexes, data),
                            key=lambda pair: pair[0])]
                elif any(i is not None for i in indexes):
                    data = []
                dims = None
                for row in data:
                    vec = row.get("embedding") \
                        if isinstance(row, dict) else None
                    if not isinstance(vec, list) or not vec \
                            or len(vec) > 65536 or not all(
                                _is_finite_number(v) for v in vec):
                        vectors = []
                        break
                    if dims is None:
                        dims = len(vec)
                    elif len(vec) != dims:
                        vectors = []
                        break
                    vectors.append(row)
            usage = resp.body.get("usage")
            if isinstance(usage, dict):
                result.tokens_in = _clean_count(
                    usage.get("prompt_tokens", 0))
            if vectors:
                result.ok = True
                result.text = f"{len(vectors)} vectors"
            else:
                # 200 with partial/NaN vectors is not success:
                # callers zip inputs to vectors positionally.
                result.detail = "incomplete embeddings response"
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
            # Only real strings: str()-ing a corrupt message
            # object echoes whatever its repr carries.
            msg = err.get("message", "")
            detail = msg if isinstance(msg, str) else ""
            meta = err.get("metadata") or {}
            raw = meta.get("raw") if isinstance(meta, dict) else ""
            if isinstance(raw, str) and raw:
                # OpenRouter wraps upstream errors in metadata.raw
                # (e.g. DEGRADED); surface it, redacted.
                detail = (detail + " | " + raw[:20000]).strip(" |")
        elif isinstance(err, str):
            detail = err
        if not detail:
            body_detail = resp.body.get("detail", "")
            detail = body_detail if isinstance(
                body_detail, str) else ""
    if not detail:
        detail = resp.text if isinstance(resp.text, str) else ""
    # Redact a wider window than shown so a secret split by
    # the display cap does not leak its first half.
    return redact(detail[:20000])[:300]


def redact(text: str) -> str:
    """Defensive redaction of key-shaped strings in any text that
    might reach logs, panel or prompts."""
    import re
    if not isinstance(text, str):
        text = str(text or "")
    text = re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?"
                  r"-----END [A-Z ]*PRIVATE KEY-----",
                  "[redacted]", text, flags=re.S)
    text = re.sub(r"(nvapi|gsk|sk-or|sk|AIza)[-_A-Za-z0-9]{8,}",
                  r"\1-[redacted]", text)
    text = re.sub(r"\b(AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|"
                  r"github_pat_[A-Za-z0-9_]{20,}|"
                  r"xox[baprs]-[A-Za-z0-9-]{10,}|"
                  r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."
                  r"[A-Za-z0-9_-]{8,})\b", "[redacted]", text)
    # URL userinfo + secret query params leak in error text.
    text = re.sub(r"(://)[^/@\s:]+(?::[^/@\s]*)?@",
                  r"\1[redacted]@", text)
    text = re.sub(
        r"(?i)([?&](?:api[_-]?key|access[_-]?token|token|secret|"
        r"password|passwd|auth|session|key|sig|signature)=)"
        r"[^&\s\"']+", r"\1[redacted]", text)
    text = re.sub(r"(?i)\b(Bearer|Basic|Digest)\s+\S+",
                  r"\1 [redacted]", text)
    text = re.sub(r"(?i)\b(set-cookie|cookie)\s*:\s*[^\r\n]+",
                  r"\1: [redacted]", text)
    text = re.sub(r"(?i)\b(cookie|session)\s*=\s*[^;\s,]+",
                  r"\1=[redacted]", text)
    text = re.sub(r'(?i)("?(?:user_id|account_id|api_key|token|'
                  r'password|passwd|secret|authorization|'
                  r'x-api-key)"?\s*[:=]\s*"?)[^"\s,}]+',
                  r"\1[redacted]", text)
    # Compound/variant key names: apikey, api-key,
    # client_secret, refresh_token, otp, pin, cvv, auth...
    text = re.sub(
        r"(?i)(\b(?:[a-z0-9]+[_-])*(?:api[_-]?key|apikey|"
        r"client[_-]?secret|secret(?:[_-]?key)?|"
        r"(?:access|refresh|auth|bearer|id)[_-]?token|token\d*|"
        r"password|passwd|otp|pin|cvv|cvc|private[_-]?key|"
        r"session(?:[_-]?id)?|cookie\d*|auth)"
        r"(?:[_-][a-z0-9]+)?\s*[:=]\s*['\"]?)"
        r"[^'\"\s,}]+", r"\1[redacted]", text)
    # Glued camelCase / fullwidth / zero-width labels:
    # xApiKey=, tokenValue:, secretKey=, fullwidth apikey=.
    text = re.sub(
        r"(?i)((?:[A-Za-z0-9_\u200b-]*?"
        r"(?:api[_\u200b-]?key|secret[_\u200b-]?key|"
        r"access[_\u200b-]?token|refresh[_\u200b-]?token|"
        r"auth[_\u200b-]?token|token|password|passwd|"
        r"credential|private[_\u200b-]?key)"
        r"(?:value|hash)?)\s*[:=]\s*['\"]?)"
        r"[^'\"\s,}]+", r"\1[redacted]", text)
    text = re.sub(
        r"((?:\uff41\uff50\uff49\uff4b\uff45\uff59|"
        r"\uff54\uff4f\uff4b\uff45\uff4e|"
        r"\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44)"
        r"\s*[:=]\s*['\"]?)[^'\"\s,}\]]+",
        r"\1[redacted]", text)
    return text

def _parse_chat(resp: TransportResponse,
                stripped: List[str], *,
                requested_model: str = "",
                detect_reroute: bool = False) -> ChatResult:
    """Provider body is untrusted: every field is type-checked.
    Malformed shapes are a failed result, never a crash after
    a landed call and never fabricated ok."""
    headers = dict(resp.headers) \
        if isinstance(resp.headers, dict) else {}
    latency = resp.latency_s if isinstance(
        resp.latency_s, (int, float)) \
        and not isinstance(resp.latency_s, bool) \
        and _is_finite_number(resp.latency_s) else 0.0
    status = resp.status if isinstance(resp.status, int) \
        and not isinstance(resp.status, bool) else 0
    result = ChatResult(ok=False, status=status,
                        latency_s=max(0.0, float(latency)),
                        headers=headers,
                        stripped_params=list(stripped or [])[:8])
    if status != 200 or not isinstance(resp.body, dict):
        result.detail = _error_detail(resp)
        return result
    if _record_failure(resp.body):
        result.detail = "provider returned an explicit failure"
        result.error_kind = "provider_error"
        return result
    if any(_canon(k) == "error" and v
           for k, v in resp.body.items()):
        # A 200 carrying a top-level error is a failed call,
        # whatever partial choices ride along.
        result.detail = _error_detail(resp)
        result.error_kind = "provider_error"
        return result
    model_value = resp.body.get("model")
    result.response_model = model_value[:256] \
        if isinstance(model_value, str) else ""
    try:
        blob = json.dumps(resp.body, default=str)[:200000].lower()
    except (TypeError, ValueError):
        blob = ""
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
    choices = resp.body.get("choices")
    if not isinstance(choices, list) or not choices \
            or not isinstance(choices[0], dict):
        result.detail = "empty response (no choices)"
        return result
    if len(choices) > 1:
        # We never request n>1: extra choices are duplicate
        # alternatives, not one answer to merge or ignore.
        result.detail = "malformed response (multiple choices)"
        result.error_kind = "malformed_response"
        return result
    choice_index = choices[0].get("index", 0)
    if isinstance(choice_index, bool) or choice_index != 0:
        result.detail = "malformed response (choice index)"
        result.error_kind = "malformed_response"
        return result
    message = choices[0].get("message")
    if not isinstance(message, dict):
        result.detail = "empty response (no message)"
        return result
    role = message.get("role")
    if role is not None and role != "assistant":
        result.detail = "malformed response (message role)"
        result.error_kind = "malformed_response"
        return result
    refusal = next(
        (v for k, v in message.items()
         if _canon(k) == "refusal"), None)
    if refusal is not None and refusal != "":
        # An explicit refusal beside content is a refusal,
        # not a successful answer.
        result.detail = "provider refused the request"
        result.error_kind = "provider_refusal"
        return result
    content = message.get("content")
    _oversized = False
    if isinstance(content, str):
        if len(content) > 1000000:
            _oversized = True
        else:
            result.text = content
    elif isinstance(content, list):
        if len(content) > 64 or any(
                not isinstance(part, dict)
                or part.get("type") not in (
                    None, "text", "output_text")
                or not isinstance(part.get("text"), str)
                for part in content):
            _oversized = True
        else:
            joined = "".join(part["text"] for part in content)
            if len(joined) > 1000000:
                _oversized = True
            else:
                result.text = joined
    if _oversized:
        result.detail = "response too large; not truncated"
        result.error_kind = "oversized_response"
        return result
    calls = message.get("tool_calls")
    parsed: List[Dict[str, Any]] = []
    valid = True
    if calls is not None and not isinstance(calls, list):
        valid = False
        calls = []
    seen_call_ids = set()
    for call in (calls or [])[:_MAX_TOOL_CALLS]:
        if not isinstance(call, dict):
            valid = False
            continue
        call_id = call.get("id")
        if isinstance(call_id, str) and call_id.strip():
            if call_id in seen_call_ids:
                # Duplicate call identity counted twice could
                # execute the same action twice.
                valid = False
                continue
            seen_call_ids.add(call_id)
        fn = call.get("function")
        if not isinstance(fn, dict):
            valid = False
            continue
        name = fn.get("name")
        if not isinstance(name, str) or not name.strip() \
                or len(name) > 128:
            valid = False
            continue
        args_raw = fn.get("arguments", "{}")
        if isinstance(args_raw, str) and len(args_raw) > 100000:
            valid = False
            continue
        try:
            args = (json.loads(args_raw)
                    if isinstance(args_raw, str) else args_raw)
        except (ValueError, TypeError):
            valid = False
            continue
        if not isinstance(args, dict):
            valid = False
            continue
        # An invalid call is never repaired into an
        # executable empty-argument call.
        parsed.append({"name": name.strip(), "arguments": args})
    if isinstance(calls, list) and len(calls) > _MAX_TOOL_CALLS:
        valid = False
    result.tool_calls = parsed
    result.tool_json_valid = valid
    usage = resp.body.get("usage")
    if isinstance(usage, dict):
        result.tokens_in = _clean_count(
            usage.get("prompt_tokens", 0))
        result.tokens_out = _clean_count(
            usage.get("completion_tokens", 0))
    finish_raw = next(
        (v for k, v in choices[0].items()
         if _canon(k) == "finish_reason"), None)
    if finish_raw is not None and not isinstance(finish_raw, str):
        # Present-but-corrupt finish is not the pinned
        # missing-finish case.
        result.ok = False
        result.detail = "incomplete response (bad finish_reason)"
        result.error_kind = "incomplete"
        return result
    finish = _canon(finish_raw)
    if isinstance(finish_raw, str) and not finish:
        result.ok = False
        result.detail = "incomplete response (bad finish_reason)"
        result.error_kind = "incomplete"
        return result
    if finish and finish not in ("stop", "tool_calls",
                                 "function_call", "end_turn",
                                 "stop_sequence"):
        # Unknown finish reasons are not clean completion.
        result.ok = False
        result.detail = f"incomplete response ({finish[:64]})"
        result.error_kind = "incomplete"
        return result
    if finish in ("length", "content_filter", "error",
                  "max_tokens"):
        # Partial/filtered output must not read as a complete
        # answer or a finished tool call.
        result.ok = False
        result.detail = f"incomplete response ({finish})"
        result.error_kind = "incomplete"
        return result
    if not valid:
        # Malformed tool evidence beside good text is still
        # a failed call: the caller must not execute (or
        # present) a partially invented action.
        result.ok = False
        result.detail = "malformed tool call in response"
        result.error_kind = "malformed_tool_call"
        return result
    result.ok = bool(result.text.strip() or parsed)
    if not result.ok:
        result.detail = ("degraded upstream: empty response"
                         if result.degraded else "empty response")
    return result
