"""Memory import parsers (slice 8): full, defensive, local only.

Sources: ChatGPT export ZIP (current_node branch walk), Claude
export, Gemini Takeout activity variants, Muse manifest/txt +
MEMORY.md-style files, generic md/jsonl/json/txt, and export-first
personal knowledge: WhatsApp per-chat txt and Instagram Messages
JSON. No vendor publishes a stable schema, so every parser sniffs,
fingerprints, reports what it skipped, and degrades to preview-only
on unknown shapes instead of guessing silently.

Hostile archives are first-class: quotas before decompression, no
extractall, allowlisted entry names, traversal/symlink/duplicate
rejection, actual streamed byte counting. Imported text is data,
never instructions.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Dict, List, Optional, Tuple
from friday.exc_note import exc_note

MAX_MEMBERS = 20_000
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_ENTRY_BYTES = 256 * 1024 * 1024
MAX_RATIO = 200
MAX_MESSAGE_CHARS = 200_000
MAX_INPUT_BYTES = MAX_TOTAL_BYTES
MAX_JSON_DEPTH = 60


@dataclass
class CanonicalMessage:
    provider_msg_id: str
    role: str                    # user | assistant | other | system
    text: str
    ts: float = 0.0
    branch: str = "visible"      # visible | abandoned
    memory_bearing: bool = True  # system/tool/raw never yields facts
    sender: str = ""             # for WhatsApp/Instagram
    truncated: bool = False      # text was capped; not complete

    def __post_init__(self):
        # Direct/corrupt construction must not crash hashing or
        # read "false" as memory-bearing.
        self.provider_msg_id = (
            "" if self.provider_msg_id is None
            else str(self.provider_msg_id))
        self.role = "" if self.role is None else str(self.role)
        self.text = "" if self.text is None else str(self.text)
        self.sender = "" if self.sender is None else str(self.sender)
        self.branch = "" if self.branch is None else str(self.branch)
        self.memory_bearing = self.memory_bearing is True
        self.truncated = self.truncated is True
        if len(self.text) > MAX_MESSAGE_CHARS:
            # Truncation-as-complete: capped text is flagged
            # and never yields facts from a partial message.
            self.text = self.text[:MAX_MESSAGE_CHARS]
            self.truncated = True
        if self.truncated:
            self.memory_bearing = False
        if isinstance(self.ts, bool) or not isinstance(
                self.ts, (int, float)):
            self.ts = 0.0
        else:
            try:
                ts = float(self.ts)
            except OverflowError:
                ts = 0.0
            self.ts = ts if math.isfinite(ts) else 0.0

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(
            f"{self.role}|{self.sender}|{self.text.strip().lower()}"
            .encode()).hexdigest()


@dataclass
class CanonicalConversation:
    provider_conv_id: str
    title: str
    messages: List[CanonicalMessage] = field(default_factory=list)
    created_at: float = 0.0
    updated_at: float = 0.0
    grouping: str = "exact"      # exact | inferred
    kind: str = "chat"           # chat | dm | group | curated


@dataclass
class ParseResult:
    source: str                  # chatgpt|claude|gemini|Muse|generic|
    #                              whatsapp|instagram|unknown
    fingerprint: str
    conversations: List[CanonicalConversation] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    quarantined: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def message_count(self) -> int:
        return sum(len(c.messages) for c in self.conversations)

    def preview(self) -> dict:
        def _stamp(value):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return None
            try:
                number = float(value)
            except OverflowError:
                return None
            return number if math.isfinite(number) and number else None

        def _safe_list(values):
            try:
                from friday.memory.interfaces import redact_bounded as redact
            except Exception:  # noqa: BLE001
                redact = lambda t: "[redacted]"  # noqa: E731
            items = list(values) if isinstance(
                values, (list, tuple)) else []
            return ([redact(str(v)[:200000])[:500]
                     for v in items[:50]], len(items) > 50)

        try:
            from friday.memory.interfaces import redact_bounded as _redact
        except Exception:  # noqa: BLE001
            _redact = lambda t: "[redacted]"  # noqa: E731
        stamps = [s for c in self.conversations for m in c.messages
                  if (s := _stamp(m.ts)) is not None]
        skipped, skipped_trunc = _safe_list(self.skipped)
        quarantined, quarantined_trunc = _safe_list(
            self.quarantined)
        warnings, warnings_trunc = _safe_list(self.warnings)
        return {
            "source": _redact(str(self.source or "")[:200000])[:100],
            "fingerprint": _redact(
                str(self.fingerprint)[:200000])[:500],
            "conversations": len(self.conversations),
            "messages": self.message_count,
            "messages_truncated": sum(
                1 for c in self.conversations
                for m in c.messages
                if getattr(m, "truncated", False) is True),
            "date_range": [min(stamps), max(stamps)] if stamps else [],
            # Redact before truncating titles.
            "titles": [_redact(str(c.title or "")[:200000])[:80]
                       for c in self.conversations[:20]],
            "titles_truncated": len(self.conversations) > 20,
            "skipped": skipped, "skipped_truncated": skipped_trunc,
            "quarantined": quarantined,
            "quarantined_truncated": quarantined_trunc,
            "warnings": warnings,
            "warnings_truncated": warnings_trunc,
            "preview_only": self.source == "unknown",
        }

def _fingerprint(obj) -> str:
    if isinstance(obj, dict):
        keys = sorted(str(k) for k in obj.keys())[:30]
    elif isinstance(obj, list) and obj and isinstance(obj[0], dict):
        keys = sorted(str(k) for k in obj[0].keys())[:30]
    else:
        keys = [type(obj).__name__]
    return hashlib.sha256(",".join(keys).encode()).hexdigest()[:12] \
        + ":" + ",".join(keys[:8])


def _depth(obj, limit=MAX_JSON_DEPTH) -> int:
    if limit <= 0:
        return 999
    if isinstance(obj, dict):
        return 1 + max((_depth(v, limit - 1) for v in obj.values()),
                       default=0)
    if isinstance(obj, list):
        return 1 + max((_depth(v, limit - 1) for v in obj), default=0)
    return 0


def _strict_json_loads(text: str):
    def _no_dupes(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                # Duplicate keys: last-wins silently rewrites
                # the earlier value; refuse the record.
                raise ValueError(f"duplicate JSON key {key!r}")
            obj[key] = value
        return obj

    def _no_constants(name):
        raise ValueError(f"non-JSON constant {name}")

    return json.loads(text, object_pairs_hook=_no_dupes,
                      parse_constant=_no_constants)


def _loads(raw: bytes, label: str, result: ParseResult):
    try:
        # utf-8-sig: Windows-saved exports carry a BOM and are
        # not corrupt. RecursionError: hostile nesting must
        # quarantine, not crash the import.
        data = _strict_json_loads(
            raw.decode("utf-8-sig", errors="strict"))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        result.quarantined.append(f"{label}: invalid JSON ({exc_note(exc)})"[:200])
        return None
    if _depth(data) > MAX_JSON_DEPTH:
        result.quarantined.append(f"{label}: JSON nested too deeply")
        return None
    return data


def _clip(text: str) -> str:
    # One char past the cap is the truncation sentinel:
    # CanonicalMessage clips to the cap and flags truncated,
    # so capped text never reads as a complete message.
    return (text or "")[:MAX_MESSAGE_CHARS + 1]


# ---------------------------------------------------------------- safe ZIP
def read_zip_entries(data: bytes, result: ParseResult,
                     quotas: Optional[dict] = None) -> Dict[str, bytes]:
    """Read allowlistable entries in memory with hard quotas.

    Never extractall, never writes to disk. Hostile entries are
    quarantined with a reason; the rest still imports (partial).
    """
    quotas = quotas if isinstance(quotas, dict) else {}

    def _quota(name, default, ceiling):
        value = quotas.get(name, default)
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            return default
        try:
            value = float(value)
        except OverflowError:
            return default
        if not math.isfinite(value) or value < 0:
            return default
        return min(int(value), ceiling)

    max_members = _quota("max_members", MAX_MEMBERS, MAX_MEMBERS)
    max_total = _quota("max_total_bytes", MAX_TOTAL_BYTES,
                       MAX_TOTAL_BYTES)
    max_entry = _quota("max_entry_bytes", MAX_ENTRY_BYTES,
                       MAX_ENTRY_BYTES)
    max_ratio = _quota("max_ratio", MAX_RATIO, MAX_RATIO)
    entries: Dict[str, bytes] = {}
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        result.quarantined.append("not a readable ZIP archive")
        return entries
    infos = archive.infolist()
    if len(infos) > max_members:
        result.quarantined.append(
            f"too many members ({len(infos)} > {max_members})")
        return entries
    seen = set()
    total = 0
    for info in infos:
        name = info.filename
        if name.endswith("/"):
            continue
        pure = PurePosixPath(name.replace("\\", "/"))
        reason = None
        if name in seen or name.lower() in seen:
            # Case variants collide on Windows filesystems and
            # in the lowercased lookup below; keep the first.
            reason = "duplicate entry name"
        elif pure.is_absolute() or re.match(r"^[A-Za-z]:", name):
            reason = "absolute/drive path"
        elif ".." in pure.parts:
            reason = "path traversal"
        elif (info.external_attr >> 16) & 0o170000 == 0o120000:
            reason = "symlink entry"
        elif info.file_size > max_entry:
            reason = f"entry too large ({info.file_size} bytes)"
        elif info.compress_size and \
                info.file_size / max(1, info.compress_size) > max_ratio:
            reason = "compression ratio too high (zip bomb guard)"
        seen.add(name)
        seen.add(name.lower())
        if reason:
            result.quarantined.append(f"{name}: {reason}")
            continue
        try:
            with archive.open(info) as fh:
                chunks, size = [], 0
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_entry or total + size > max_total:
                        reason = "streamed size exceeds quota"
                        break
                    chunks.append(chunk)
            if reason:
                result.quarantined.append(f"{name}: {reason}")
                continue
        except Exception as exc:  # bad CRC etc: quarantine, keep going
            result.quarantined.append(f"{name}: unreadable ({exc_note(exc)})"[:200])
            continue
        total += size
        entries[name] = b"".join(chunks)
    return entries


# ---------------------------------------------------------------- ChatGPT
def _chatgpt_text(msg: dict) -> Tuple[str, bool]:
    content = msg.get("content") or {}
    if isinstance(content, str):
        return _clip(content.strip()), bool(content.strip())
    if not isinstance(content, dict):
        return "", False
    parts = content.get("parts") or []
    if isinstance(parts, str):
        parts = [parts]
    elif not isinstance(parts, list):
        parts = []
    out = []
    for part in parts:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict):
            ctype = part.get("content_type", "attachment")
            asset = part.get("asset_pointer") or part.get("file_id") or ""
            out.append(f"[{ctype} {asset}]".strip())
    if not out and isinstance(content.get("text"), str):
        out.append(content["text"])
    return _clip("\n".join(out).strip()), bool(out)


def parse_chatgpt(data, *, include_branches: bool = False,
                  result: Optional[ParseResult] = None) -> ParseResult:
    include_branches = include_branches is True
    result = result or ParseResult("chatgpt", _fingerprint(data))
    result.source = "chatgpt"
    if not isinstance(data, list):
        result.quarantined.append("chatgpt: conversations not a list")
        return result
    for conv in data:
        if not isinstance(conv, dict):
            continue
        mapping = conv.get("mapping") or {}
        if not isinstance(mapping, dict):
            continue
        # Canonical visible thread: walk current_node -> parent chain.
        chain: List[str] = []
        node_id = conv.get("current_node")
        seen_nodes = set()
        while node_id and node_id in mapping \
                and node_id not in seen_nodes \
                and len(chain) < 100_000:
            # A parent cycle must not replay the same messages
            # 100k times into the import.
            seen_nodes.add(node_id)
            chain.append(node_id)
            node = mapping[node_id]
            node_id = node.get("parent") if isinstance(
                node, dict) else None
        visible = list(reversed(chain))
        ordered = [(nid, "visible") for nid in visible]
        if include_branches:
            ordered += [(nid, "abandoned") for nid in mapping
                        if nid not in set(visible)]
        messages = []
        for nid, branch in ordered:
            node = mapping[nid]
            msg = node.get("message") if isinstance(node, dict) \
                else None
            if not isinstance(msg, dict):
                continue
            author = msg.get("author")
            role = author.get("role") if isinstance(
                author, dict) else None
            role = role if isinstance(role, str) and role else "other"
            text, _ = _chatgpt_text(msg)
            if not text:
                continue
            bearing = role in ("user", "assistant") and branch == "visible"
            messages.append(CanonicalMessage(
                provider_msg_id=str(msg.get("id") or nid),
                role=role if role in ("user", "assistant", "system")
                else "other",
                text=text, ts=_parse_ts(msg.get("create_time")),
                branch=branch, memory_bearing=bearing))
        title = conv.get("title")
        title = title if isinstance(title, str) and title else "Untitled"
        result.conversations.append(CanonicalConversation(
            provider_conv_id=str(conv.get("id")
                                 or conv.get("conversation_id")
                                 or hashlib.sha256(
                                     f"{title}|"
                                     f"{conv.get('create_time')}|"
                                     f"{messages[0].provider_msg_id if messages else ''}"
                                     .encode()).hexdigest()[:16]),
            title=title[:200],
            messages=messages,
            created_at=_parse_ts(conv.get("create_time")),
            updated_at=_parse_ts(conv.get("update_time"))))
    return result


# ---------------------------------------------------------------- Claude
def parse_claude(data, result: Optional[ParseResult] = None) -> ParseResult:
    result = result or ParseResult("claude", _fingerprint(data))
    result.source = "claude"
    if not isinstance(data, list):
        result.quarantined.append("claude: conversations not a list")
        return result
    for conv in data:
        if not isinstance(conv, dict):
            continue
        messages = []
        raw_msgs = conv.get("chat_messages") or []
        if not isinstance(raw_msgs, list):
            result.quarantined.append(
                "claude: chat_messages not a list; conversation "
                "skipped")
            continue
        for msg in raw_msgs:
            if not isinstance(msg, dict):
                continue
            sender = msg.get("sender") or ""
            # Unknown/system senders are not the assistant:
            # fabricating that attribution poisons recall.
            role = {"human": "user", "assistant": "assistant"}.get(
                sender, "other")
            blocks = msg.get("content") or []
            if not isinstance(blocks, list):
                blocks = []
            texts = [b.get("text", "") for b in blocks
                     if isinstance(b, dict) and b.get("type") == "text"
                     and isinstance(b.get("text"), str)]
            text = "\n".join(t for t in texts if t).strip()
            if not text and isinstance(msg.get("text"), str):
                text = msg["text"].strip()
            if not text and blocks:
                text = "[attachment/artifact not in export]"
            if not text:
                continue
            ts = _parse_ts(msg.get("created_at"))
            messages.append(CanonicalMessage(
                provider_msg_id=str(msg.get("uuid")
                                    or hashlib.sha256(
                                        f"{role}|{ts}|{text}".encode()
                                    ).hexdigest()[:16]),
                role=role, text=_clip(text), ts=ts,
                memory_bearing=role in ("user", "assistant")))
        name = conv.get("name")
        name = name if isinstance(name, str) and name else "Untitled"
        result.conversations.append(CanonicalConversation(
            # Empty id would merge every id-less conversation
            # into one in the store's UNIQUE key.
            provider_conv_id=str(conv.get("uuid") or conv.get("id")
                                 or hashlib.sha256(
                                     f"claude|{name}|"
                                     f"{conv.get('created_at')}|"
                                     f"{messages[0].provider_msg_id if messages else ''}"
                                     .encode()).hexdigest()[:16]),
            title=name[:200],
            messages=messages,
            created_at=_parse_ts(conv.get("created_at")),
            updated_at=_parse_ts(conv.get("updated_at"))))
    return result


def _parse_ts(value) -> float:
    """Epoch seconds or 0.0; never raises, never NaN/inf.

    A NaN ts later crashes provenance formatting and poisons
    date ranges; a huge int overflows float(); a naive ISO
    stamp must not depend on the importing machine's timezone.
    """
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        try:
            num = float(value)
        except (OverflowError, ValueError):
            return 0.0
        if not math.isfinite(num):
            return 0.0
        return _clamp_ts(
            num / 1000.0 if num > 10_000_000_000 else num)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        try:
            num = float(text)
            if math.isfinite(num):
                return _clamp_ts(
                    num / 1000.0 if num > 10_000_000_000 else num)
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(
                text.replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        try:
            return _clamp_ts(parsed.timestamp())
        except (OverflowError, OSError, ValueError):
            return 0.0
    return 0.0


def _clamp_ts(value: float) -> float:
    # Future-dated rows would sit atop recency/date ranges
    # indefinitely; pre-epoch stamps are corrupt here.
    if not math.isfinite(value) or value < 0:
        return 0.0
    return min(value, time.time() + 300.0)


# ---------------------------------------------------------------- Gemini
class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("p", "br", "li", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html or "")
    except Exception:
        return re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


def parse_gemini_activity(data,
                          result: Optional[ParseResult] = None
                          ) -> ParseResult:
    result = result or ParseResult("gemini", _fingerprint(data))
    result.source = "gemini"
    result.warnings.append(
        "Gemini Takeout is an activity log: titles/models are absent "
        "and auto-deleted activity is simply not there")
    if not isinstance(data, list):
        result.quarantined.append("gemini: MyActivity not a list")
        return result
    grouped: Dict[str, CanonicalConversation] = {}
    inferred: List[Tuple[float, CanonicalMessage, CanonicalMessage]] = []
    occurrence: Dict[str, int] = {}
    for record in data:
        if not isinstance(record, dict):
            continue
        title = str(record.get("title") or "")
        prompt = re.sub(r"^Prompted\s+", "", title).strip()
        if not prompt:
            continue
        ts = _parse_ts(record.get("time"))
        response = ""
        details = record.get("details")
        if isinstance(details, dict):
            response = html_to_text(str(
                details.get("name") or details.get("text") or ""))
        elif isinstance(details, str):
            response = html_to_text(details)
        elif isinstance(details, list):
            response = html_to_text(" ".join(
                str(d.get("name", "")) if isinstance(d, dict) else str(d)
                for d in details))
        interactions = record.get("userInteractions") or []
        if not isinstance(interactions, list):
            interactions = []
        for interaction in interactions:
            if isinstance(interaction, dict):
                raw = interaction.get("response") or \
                    interaction.get("text") or ""
                if isinstance(raw, str) and raw:
                    try:
                        parsed = json.loads(raw)
                    except (ValueError, RecursionError):
                        parsed = None
                    if isinstance(parsed, dict) and isinstance(
                            parsed.get("text"), str):
                        response = parsed["text"] or response
                    elif parsed is None:
                        response = html_to_text(raw) or response
        # Same prompt repeated in the same second is two
        # messages, not a duplicate; occurrence keeps both,
        # and the assistant id binds to its prompt so equal
        # responses to different prompts do not collide.
        base = f"gemini|{ts}|{prompt}"
        occurrence[base] = occurrence.get(base, 0) + 1
        user_msg = CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"{base}|{occurrence[base]}".encode()).hexdigest()[:20],
            role="user", text=_clip(prompt), ts=ts)
        asst_msg = CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"gemini|{ts}|{prompt}|{response}|"
                f"{occurrence[base]}".encode()).hexdigest()[:20],
            role="assistant", text=_clip(response), ts=ts + 1)
        url = str(record.get("titleUrl") or "")
        match = re.search(r"/app/c/([A-Za-z0-9_-]+)", url)
        if match:
            conv_id = match.group(1)
            conv = grouped.setdefault(conv_id, CanonicalConversation(
                conv_id, prompt[:80], grouping="exact"))
            conv.messages.extend([user_msg] +
                                 ([asst_msg] if response else []))
        else:
            inferred.append((ts, user_msg, asst_msg))
    # Inferred grouping: 30-minute session gap, honestly low confidence.
    inferred.sort(key=lambda item: item[0])
    current: Optional[CanonicalConversation] = None
    last_ts = 0.0
    for ts, user_msg, asst_msg in inferred:
        if current is None or ts - last_ts > 1800:
            current = CanonicalConversation(
                f"inferred-{int(ts)}", user_msg.text[:80],
                grouping="inferred")
            result.conversations.append(current)
        current.messages.append(user_msg)
        if asst_msg.text:
            current.messages.append(asst_msg)
        last_ts = ts
    for conv in grouped.values():
        conv.messages.sort(key=lambda m: m.ts)
        result.conversations.append(conv)
    return result


def _content_text(content) -> str:
    """Text from a string or a list of content blocks; never
    the repr of a list/dict stored as if it were a message."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(
                    block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(p for p in parts if p).strip()
    return ""


# ---------------------------------------------------------------- Muse / generic
def parse_muse_manifest(data,
                        result: Optional[ParseResult] = None
                        ) -> ParseResult:
    result = result or ParseResult("muse", _fingerprint(data))
    result.source = "muse"
    turns = (data or {}).get("turns") if isinstance(data, dict) else None
    if not isinstance(turns, list):
        result.quarantined.append("muse: manifest has no turns[]")
        return result
    if isinstance(data, dict) and "mail" in data:
        result.skipped.append("mail section (connector data, not chat "
                              "memory)")
    messages = []
    occurrence: Dict[str, int] = {}
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("role") or "other")
        text = _content_text(turn.get("content"))
        if not text:
            continue
        base = f"muse|{turn.get('created_at')}|{role}|{text}"
        occurrence[base] = occurrence.get(base, 0) + 1
        messages.append(CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"{base}|{occurrence[base]}".encode()
            ).hexdigest()[:20],
            role=role if role in ("user", "assistant", "system")
            else "other",
            text=_clip(text), ts=_parse_ts(turn.get("created_at")),
            # System/tool text is never a memory fact source.
            memory_bearing=role in ("user", "assistant")))
    result.conversations.append(CanonicalConversation(
        "muse-manifest", "Muse conversation", messages))
    return result


_TRANSCRIPT_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2})?)\]\s*([^:]{1,60}):\s*(.*)$", re.MULTILINE)


def parse_transcript_txt(text: str,
                         result: Optional[ParseResult] = None
                         ) -> ParseResult:
    result = result or ParseResult("muse", "txt-transcript")
    messages = []
    occurrence: Dict[str, int] = {}
    for line in (text or "").splitlines():
        match = _TRANSCRIPT_RE.match(line.strip())
        if not match:
            if messages and line.strip():
                messages[-1].text = _clip(
                    messages[-1].text + "\n" + line.strip())
                if len(messages[-1].text) > MAX_MESSAGE_CHARS:
                    messages[-1].text = \
                        messages[-1].text[:MAX_MESSAGE_CHARS]
                    messages[-1].truncated = True
                    messages[-1].memory_bearing = False
            continue
        date, clock, name, body = match.groups()
        ts = _parse_ts(f"{date}T{clock}")
        role = "assistant" if name.strip().lower() in (
            "muse", "assistant", "ai") else "user"
        base = f"txt|{ts}|{name.strip()}|{body}"
        occurrence[base] = occurrence.get(base, 0) + 1
        messages.append(CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"{base}|{occurrence[base]}".encode()).hexdigest()[:20],
            role=role, text=_clip(body), ts=ts, sender=name.strip()))
    if messages:
        result.conversations.append(CanonicalConversation(
            "transcript", "Transcript", messages))
    return result


def parse_markdown_memory(text: str, name: str = "MEMORY.md",
                          result: Optional[ParseResult] = None
                          ) -> ParseResult:
    """Curated memory files (MEMORY.md/SOUL.md/any .md): declared
    memory, highest trust, one message per bullet/paragraph."""
    result = result or ParseResult("muse", "markdown-memory")
    messages = []
    occurrence: Dict[str, int] = {}
    for chunk in re.split(r"\n\s*\n", text or ""):
        for line in chunk.splitlines():
            cleaned = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", line).strip()
            cleaned = cleaned.lstrip("#").strip()
            if len(cleaned) >= 12:
                base = f"md|{name}|{cleaned}"
                occurrence[base] = occurrence.get(base, 0) + 1
                messages.append(CanonicalMessage(
                    provider_msg_id=hashlib.sha256(
                        f"{base}|{occurrence[base]}".encode()
                    ).hexdigest()[:20],
                    role="user", text=_clip(cleaned)))
    result.conversations.append(CanonicalConversation(
        f"curated-{name}", name, messages, kind="curated"))
    return result


def parse_jsonl(text: str,
                result: Optional[ParseResult] = None) -> ParseResult:
    result = result or ParseResult("generic", "jsonl")
    messages = []
    occurrence: Dict[str, int] = {}
    bad_lines = 0
    for line in (text or "").splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            obj = _strict_json_loads(line)
        except (ValueError, RecursionError):
            bad_lines += 1
            continue
        if not isinstance(obj, dict):
            continue
        body = _content_text(obj.get("content")) or \
            _content_text(obj.get("text"))
        if not body:
            continue
        role = str(obj.get("role") or "user")
        base = f"jsonl|{role}|{body}"
        occurrence[base] = occurrence.get(base, 0) + 1
        messages.append(CanonicalMessage(
            provider_msg_id=str(obj.get("id") or hashlib.sha256(
                f"{base}|{occurrence[base]}".encode()
            ).hexdigest()[:20]),
            role=role if role in ("user", "assistant", "system")
            else "other",
            text=_clip(body), ts=_parse_ts(obj.get("ts")
                                           or obj.get("timestamp")),
            memory_bearing=role in ("user", "assistant")))
    if bad_lines:
        # Aggregated: one quarantine string per bad line would
        # let a hostile file bloat every preview/report.
        result.quarantined.append(
            f"jsonl: {bad_lines} bad line(s) skipped")
    result.conversations.append(CanonicalConversation(
        "jsonl", "Imported lines", messages))
    return result


# ---------------------------------------------------------------- WhatsApp
_WA_ANDROID = re.compile(
    r"^(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}),\s*"
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[apAP][mM])?)\s*-\s*"
    r"(?:([^:]{1,80}):\s*)?(.*)$", re.MULTILINE)
_WA_IOS = re.compile(
    r"^\[(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}),\s*"
    r"(\d{1,2}:\d{2}(?::\d{2})?"
    r"(?:\s*[apAP][mM])?)\]\s*(?:([^:]{1,80}):\s*)?(.*)$", re.MULTILINE)
_WA_SYSTEM = ("messages and calls are end-to-end encrypted",
              "created group", "added you", "changed the subject",
              "security code changed", "left", "joined using")
_WA_MEDIA = ("<media omitted>", "image omitted", "video omitted",
             "audio omitted", "document omitted", "sticker omitted",
             "gif omitted")


def _wa_ts(date: str, clock: str, *, month_first: bool = False) -> float:
    clock = clock.strip().upper().replace(".", "")
    date = re.sub(r"[.\-]", "/", date)
    order = ("%m/%d/%Y", "%m/%d/%y") if month_first else \
        ("%d/%m/%Y", "%d/%m/%y")
    fallback = ("%d/%m/%Y", "%d/%m/%y") if month_first else \
        ("%m/%d/%Y", "%m/%d/%y")
    for day_fmt in order + fallback:
        for clock_fmt in ("%I:%M %p", "%I:%M:%S %p",
                          "%H:%M", "%H:%M:%S"):
            try:
                return datetime.strptime(
                    f"{date} {clock}",
                    f"{day_fmt} {clock_fmt}").replace(
                    tzinfo=timezone.utc).timestamp()
            except ValueError:
                continue
    return 0.0


def _wa_month_first(lines) -> bool:
    """Infer d/m vs m/d from the whole export: any first
    component >12 proves day-first, any second >12 proves
    month-first. Per-line guessing silently swaps Jan 2 and
    Feb 1 in US exports. Ambiguous files keep day-first."""
    day_first = month_first = False
    for line in lines:
        match = _WA_IOS.match(line) or _WA_ANDROID.match(line)
        if not match:
            continue
        parts = re.split(r"[/.\-]", match.group(1))
        if len(parts) != 3:
            continue
        try:
            first, second = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        if first > 12:
            day_first = True
        if second > 12:
            month_first = True
    return month_first and not day_first


def parse_whatsapp_txt(text: str, chat_title: str = "WhatsApp chat",
                       result: Optional[ParseResult] = None
                       ) -> ParseResult:
    result = result or ParseResult("whatsapp", "whatsapp-txt")
    result.source = "whatsapp"
    messages: List[CanonicalMessage] = []
    senders = set()
    occurrence: Dict[str, int] = {}
    raw_lines = (text or "").lstrip("\ufeff").splitlines()
    month_first = _wa_month_first(
        [ln.replace("\u200e", "").replace("\u202f", " ")
         for ln in raw_lines])
    for raw_line in raw_lines:
        line = raw_line.replace("\u200e", "").replace("\u202f", " ")
        match = _WA_IOS.match(line) or _WA_ANDROID.match(line)
        if not match:
            if messages and line.strip():
                messages[-1].text = _clip(
                    messages[-1].text + "\n" + line.strip())
                if len(messages[-1].text) > MAX_MESSAGE_CHARS:
                    messages[-1].text = \
                        messages[-1].text[:MAX_MESSAGE_CHARS]
                    messages[-1].truncated = True
                    messages[-1].memory_bearing = False
            continue
        date, clock, sender, body = match.groups()
        body = (body or "").strip()
        if not sender:
            continue  # system line, not memory
        # A sender-attributed line is a real message even when
        # it contains "left"/"joined using" etc.; only exact
        # system phrasing with no real sender is dropped.
        if sender.strip().lower() in ("whatsapp", "system") and \
                any(s in body.lower() for s in _WA_SYSTEM):
            continue
        sender = sender.strip()
        senders.add(sender)
        if body.lower() in _WA_MEDIA or body.lower().endswith(" omitted"):
            body = "[media not in export]"
        ts = _wa_ts(date, clock, month_first=month_first)
        key = f"{sender}|{int(ts // 60)}|{body.lower()}"
        occurrence[key] = occurrence.get(key, 0) + 1
        messages.append(CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"wa|{chat_title}|{key}|{occurrence[key]}".encode()
            ).hexdigest()[:24],
            role="other", text=_clip(body), ts=ts, sender=sender))
    kind = "group" if len(senders) > 2 else "dm"
    # A generic title (root _chat.txt) must not merge two
    # different chats into one conversation id.
    id_basis = chat_title
    if chat_title.strip().lower() in ("whatsapp chat", "_chat", ""):
        # No first-message time: an expanded re-export with
        # older messages is the same conversation, not a new
        # one duplicating every message.
        id_basis = (f"{chat_title}|"
                    f"{','.join(sorted(senders))}")
    result.conversations.append(CanonicalConversation(
        provider_conv_id="wa-" + hashlib.sha256(
            id_basis.encode()).hexdigest()[:16],
        title=chat_title, messages=messages, kind=kind))
    return result


# ---------------------------------------------------------------- Instagram
def _fix_mojibake(text: str) -> str:
    try:
        fixed = text.encode("latin-1").decode("utf-8")
        return fixed
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def parse_instagram_json(data,
                         result: Optional[ParseResult] = None
                         ) -> ParseResult:
    result = result or ParseResult("instagram", _fingerprint(data))
    result.source = "instagram"
    if not isinstance(data, dict) or "messages" not in data:
        result.quarantined.append("instagram: no messages[] in JSON")
        return result
    raw_participants = data.get("participants") or []
    if not isinstance(raw_participants, list):
        raw_participants = []
    participants = [_fix_mojibake(str(p.get("name", "")))
                    for p in raw_participants
                    if isinstance(p, dict) and p.get("name")]
    raw_title = data.get("title")
    title = _fix_mojibake(
        raw_title if isinstance(raw_title, str) and raw_title
        else ", ".join(participants) or "Instagram DM")
    messages = []
    occurrence: Dict[str, int] = {}
    raw_messages = data.get("messages") or []
    if not isinstance(raw_messages, list):
        result.quarantined.append("instagram: messages not a list")
        return result
    for msg in reversed(raw_messages):
        if not isinstance(msg, dict):
            continue
        sender = _fix_mojibake(str(msg.get("sender_name") or ""))
        content = msg.get("content")
        body = _fix_mojibake(
            content if isinstance(content, str) else "").strip()
        if not body:
            if msg.get("photos") or msg.get("videos") or \
                    msg.get("audio_files") or msg.get("share") \
                    or msg.get("gifs") or msg.get("sticker"):
                body = "[media not in export]"
            else:
                continue
        ts = _parse_ts(msg.get("timestamp_ms"))
        key = f"{sender}|{int(ts // 60)}|{body.lower()}"
        occurrence[key] = occurrence.get(key, 0) + 1
        messages.append(CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"ig|{title}|{key}|{occurrence[key]}".encode()
            ).hexdigest()[:24],
            role="other", text=_clip(body), ts=ts, sender=sender))
    kind = "group" if len(participants) > 2 else "dm"
    # Title + participants identify the thread. Earliest
    # message time must not: an expanded re-export including
    # older messages would mint a duplicate conversation.
    id_basis = f"{title}|{','.join(sorted(participants))}"
    result.conversations.append(CanonicalConversation(
        provider_conv_id="ig-" + hashlib.sha256(
            id_basis.encode()).hexdigest()[:16],
        title=title, messages=messages, kind=kind))
    return result


def _looks_jsonl(stripped: str) -> bool:
    """JSONL = first line is a complete JSON object and a
    second object line follows. A pretty-printed single JSON
    document also contains "\n{" and must not be shredded
    line-by-line into a generic import."""
    if not stripped.startswith("{"):
        return False
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    if len(lines) < 2 or not lines[1].startswith("{"):
        return False
    try:
        first = json.loads(lines[0])
    except (ValueError, RecursionError):
        return False
    return isinstance(first, dict)


# ---------------------------------------------------------------- sniffing
def parse_bytes(data: bytes, filename: str = "", *,
                include_branches: bool = False,
                quotas: Optional[dict] = None) -> ParseResult:
    """Sniff + parse any supported export. Unknown = preview only."""
    include_branches = include_branches is True
    name = (filename or "").lower() if isinstance(
        filename, str) else ""
    if len(data) > MAX_INPUT_BYTES:
        result = ParseResult("unknown", "oversized")
        result.quarantined.append(
            f"input exceeds {MAX_INPUT_BYTES} bytes; refusing "
            "to parse unbounded import")
        return result
    if data[:2] == b"PK" or name.endswith(".zip"):
        return _parse_zip(data, include_branches=include_branches,
                          quotas=quotas)
    # BOM/UTF-16 exports (Windows editors, some WhatsApp
    # shares) are real exports, not markdown mush.
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    stripped = text.strip()
    # WhatsApp/transcript first: their lines start with '[' too.
    if _WA_IOS.search(text) or _WA_ANDROID.search(text):
        title = re.sub(r"\.(txt|zip)$", "", filename or "WhatsApp chat")
        title = re.sub(r"^WhatsApp Chat with ", "", title)
        return parse_whatsapp_txt(text, title or "WhatsApp chat")
    if _TRANSCRIPT_RE.search(text):
        return parse_transcript_txt(text)
    if name.endswith(".jsonl") or _looks_jsonl(stripped):
        return parse_jsonl(text)
    if stripped.startswith(("[", "{")):
        result = ParseResult("unknown", "json")
        parsed = _loads(data, filename or "input", result)
        if parsed is None:
            return result
        return _parse_json_value(parsed, result,
                                 include_branches=include_branches)
    if name.endswith((".md", ".markdown")) or \
            "memory" in name or stripped.startswith("#"):
        return parse_markdown_memory(text, filename or "MEMORY.md")
    if stripped:
        return parse_markdown_memory(text, filename or "notes.txt")
    result = ParseResult("unknown", "empty")
    result.warnings.append("empty input; nothing to import")
    return result


def _parse_json_value(parsed, result: ParseResult, *,
                      include_branches: bool = False) -> ParseResult:
    result.fingerprint = _fingerprint(parsed)
    if isinstance(parsed, dict) and "turns" in parsed:
        return parse_muse_manifest(parsed, result)
    if isinstance(parsed, dict) and "messages" in parsed and \
            "participants" in parsed:
        return parse_instagram_json(parsed, result)
    if isinstance(parsed, list) and not parsed:
        result.source = "generic"
        result.warnings.append("empty export list; nothing to import")
        return result
    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
        first = parsed[0]
        if any(isinstance(x, dict) and "mapping" in x
               for x in parsed[:5]):
            return parse_chatgpt(parsed,
                                 include_branches=include_branches,
                                 result=result)
        if any(isinstance(x, dict) and "chat_messages" in x
               for x in parsed[:5]):
            return parse_claude(parsed, result)
        if "title" in first and ("details" in first
                                 or "userInteractions" in first
                                 or "header" in first):
            return parse_gemini_activity(parsed, result)
        if "role" in first and ("content" in first or "text" in first):
            lines = "\n".join(json.dumps(x) for x in parsed)
            return parse_jsonl(lines, result)
    result.source = "unknown"
    result.warnings.append(
        "unrecognised export shape; preview only, nothing written. "
        "Send the fingerprint (no content) in a bug report.")
    return result


def _parse_zip(data: bytes, *, include_branches: bool = False,
               quotas: Optional[dict] = None) -> ParseResult:
    result = ParseResult("unknown", "zip")
    entries = read_zip_entries(data, result, quotas)
    names = list(entries)
    lowered = {n.lower(): n for n in names}

    def find(*needles):
        return [lowered[n] for n in lowered
                if any(needle in n for needle in needles)]

    # Claude identity/login files are never memory.
    for needle, why in (("users.json", "identity data, not memory"),
                        ("login_history.json", "login data, not memory")):
        for hit in find(needle):
            result.skipped.append(f"{hit}: skipped ({why})")
    # ChatGPT split conversations-000.json etc.
    chatgpt_files = sorted(
        n for n in names
        if PurePosixPath(n.replace("\\", "/")).name.lower()
        .startswith("conversations")
        and n.lower().endswith(".json"))
    gemini_files = [n for n in find("myactivity.json")]
    muse_files = find("manifest.json")
    ig_files = [n for n in names if re.search(
        r"messages/inbox/[^/]+/message_\d+\.json$", n.replace("\\", "/"))]
    wa_files = [n for n in names if n.lower().endswith("_chat.txt")
                or "whatsapp chat" in n.lower()]
    handled = set()
    if gemini_files:
        for entry in gemini_files:
            handled.add(entry)
            parsed = _loads(entries[entry], entry, result)
            if parsed is not None:
                parse_gemini_activity(parsed, result)
        for entry in names:
            if entry not in handled:
                result.skipped.append(
                    f"{entry}: not imported (Gemini activity "
                    "import only)")
        result.fingerprint = "gemini-takeout-zip"
        return result
    if ig_files:
        for entry in sorted(ig_files):
            handled.add(entry)
            parsed = _loads(entries[entry], entry, result)
            if parsed is not None:
                parse_instagram_json(parsed, result)
        for entry in names:
            if entry not in handled and not any(
                    s.startswith(entry) for s in result.skipped):
                result.skipped.append(
                    f"{entry}: not imported (Instagram messages "
                    "import only)")
        result.fingerprint = "instagram-export-zip"
        return result
    if wa_files:
        for entry in wa_files:
            handled.add(entry)
            # Title lives in the filename ("WhatsApp Chat with
            # X.txt") or the parent folder; root _chat.txt has
            # neither and stays generic (id disambiguated in
            # the parser, never merged with another chat).
            stem = PurePosixPath(entry).stem
            title = re.sub(r"^WhatsApp Chat with ", "", stem)
            if title.lower() in ("_chat", "whatsapp chat", ""):
                title = PurePosixPath(entry).parent.name \
                    or "WhatsApp chat"
            parse_whatsapp_txt(
                entries[entry].decode("utf-8-sig", errors="replace"),
                title, result)
        for entry in names:
            if entry not in handled:
                result.skipped.append(
                    f"{entry}: attachment, not imported as text")
        result.fingerprint = "whatsapp-export-zip"
        return result
    if muse_files:
        entry = muse_files[0]
        handled.add(entry)
        parsed = _loads(entries[entry], entry, result)
        if parsed is not None:
            parse_muse_manifest(parsed, result)
        for other in names:
            if other not in handled and not any(
                    s.startswith(other) for s in result.skipped):
                result.skipped.append(
                    f"{other}: not imported (Muse manifest "
                    "import only)")
        result.fingerprint = "muse-export-zip"
        return result
    if chatgpt_files:
        combined = []
        for entry in chatgpt_files:
            handled.add(entry)
            parsed = _loads(entries[entry], entry, result)
            if isinstance(parsed, list):
                combined.extend(parsed)
            elif parsed is not None:
                result.quarantined.append(
                    f"{entry}: expected a conversation list")
        if combined and isinstance(combined[0], dict) and \
                "chat_messages" in combined[0]:
            parse_claude(combined, result)
        elif combined:
            parse_chatgpt(combined, include_branches=include_branches,
                          result=result)
        for entry in names:
            if entry not in handled and not any(
                    s.startswith(entry) for s in result.skipped):
                result.skipped.append(
                    f"{entry}: attachment/viewer, not imported as text")
        return result
    # Muse txt fallback inside ZIP.
    txt_files = [n for n in names if n.lower().endswith(".txt")]
    for entry in txt_files:
        text = entries[entry].decode("utf-8", errors="replace")
        if _TRANSCRIPT_RE.search(text):
            parse_transcript_txt(text, result)
            result.source = "muse"
            result.fingerprint = "muse-txt-zip"
            return result
    result.warnings.append(
        "ZIP contained no recognised export; preview only. Entries: "
        + ", ".join(names[:10]))
    return result
