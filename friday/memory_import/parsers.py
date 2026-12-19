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
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Dict, List, Optional, Tuple

MAX_MEMBERS = 20_000
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_ENTRY_BYTES = 256 * 1024 * 1024
MAX_RATIO = 200
MAX_MESSAGE_CHARS = 200_000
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
        stamps = [m.ts for c in self.conversations for m in c.messages
                  if m.ts]
        return {
            "source": self.source, "fingerprint": self.fingerprint,
            "conversations": len(self.conversations),
            "messages": self.message_count,
            "date_range": [min(stamps), max(stamps)] if stamps else [],
            "titles": [c.title[:80] for c in self.conversations[:20]],
            "skipped": self.skipped, "quarantined": self.quarantined,
            "warnings": self.warnings,
            "preview_only": self.source == "unknown",
        }


def _fingerprint(obj) -> str:
    if isinstance(obj, dict):
        keys = sorted(obj.keys())[:30]
    elif isinstance(obj, list) and obj and isinstance(obj[0], dict):
        keys = sorted(obj[0].keys())[:30]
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


def _loads(raw: bytes, label: str, result: ParseResult):
    try:
        data = json.loads(raw.decode("utf-8", errors="strict"))
    except (ValueError, UnicodeDecodeError) as exc:
        result.quarantined.append(f"{label}: invalid JSON ({exc})"[:200])
        return None
    if _depth(data) > MAX_JSON_DEPTH:
        result.quarantined.append(f"{label}: JSON nested too deeply")
        return None
    return data


def _clip(text: str) -> str:
    return (text or "")[:MAX_MESSAGE_CHARS]


# ---------------------------------------------------------------- safe ZIP
def read_zip_entries(data: bytes, result: ParseResult,
                     quotas: Optional[dict] = None) -> Dict[str, bytes]:
    """Read allowlistable entries in memory with hard quotas.

    Never extractall, never writes to disk. Hostile entries are
    quarantined with a reason; the rest still imports (partial).
    """
    quotas = quotas or {}
    max_members = quotas.get("max_members", MAX_MEMBERS)
    max_total = quotas.get("max_total_bytes", MAX_TOTAL_BYTES)
    max_entry = quotas.get("max_entry_bytes", MAX_ENTRY_BYTES)
    max_ratio = quotas.get("max_ratio", MAX_RATIO)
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
        if name in seen:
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
            result.quarantined.append(f"{name}: unreadable ({exc})"[:200])
            continue
        total += size
        entries[name] = b"".join(chunks)
    return entries


# ---------------------------------------------------------------- ChatGPT
def _chatgpt_text(msg: dict) -> Tuple[str, bool]:
    content = msg.get("content") or {}
    parts = content.get("parts") or []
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
        guard = 0
        while node_id and node_id in mapping and guard < 100_000:
            chain.append(node_id)
            node_id = (mapping[node_id] or {}).get("parent")
            guard += 1
        visible = list(reversed(chain))
        ordered = [(nid, "visible") for nid in visible]
        if include_branches:
            ordered += [(nid, "abandoned") for nid in mapping
                        if nid not in set(visible)]
        messages = []
        for nid, branch in ordered:
            msg = (mapping[nid] or {}).get("message") or {}
            role = ((msg.get("author") or {}).get("role") or "other")
            text, _ = _chatgpt_text(msg)
            if not text:
                continue
            bearing = role in ("user", "assistant") and branch == "visible"
            messages.append(CanonicalMessage(
                provider_msg_id=str(msg.get("id") or nid),
                role=role if role in ("user", "assistant", "system")
                else "other",
                text=text, ts=float(msg.get("create_time") or 0),
                branch=branch, memory_bearing=bearing))
        result.conversations.append(CanonicalConversation(
            provider_conv_id=str(conv.get("id")
                                 or conv.get("conversation_id")
                                 or hashlib.sha256(json.dumps(
                                     conv.get("title", "")).encode()
                                 ).hexdigest()[:16]),
            title=str(conv.get("title") or "Untitled")[:200],
            messages=messages,
            created_at=float(conv.get("create_time") or 0),
            updated_at=float(conv.get("update_time") or 0)))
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
        for msg in conv.get("chat_messages") or []:
            if not isinstance(msg, dict):
                continue
            sender = msg.get("sender") or ""
            role = "user" if sender == "human" else "assistant"
            blocks = msg.get("content") or []
            texts = [b.get("text", "") for b in blocks
                     if isinstance(b, dict) and b.get("type") == "text"]
            text = "\n".join(t for t in texts if t).strip()
            if not text:
                text = str(msg.get("text") or "").strip()
            if not text and blocks:
                text = "[attachment/artifact not in export]"
            if not text:
                continue
            ts = _parse_ts(msg.get("created_at"))
            messages.append(CanonicalMessage(
                provider_msg_id=str(msg.get("uuid")
                                    or hashlib.sha256(
                                        (role + text).encode()
                                    ).hexdigest()[:16]),
                role=role, text=_clip(text), ts=ts))
        result.conversations.append(CanonicalConversation(
            provider_conv_id=str(conv.get("uuid") or conv.get("id") or ""),
            title=str(conv.get("name") or "Untitled")[:200],
            messages=messages,
            created_at=_parse_ts(conv.get("created_at")),
            updated_at=_parse_ts(conv.get("updated_at"))))
    return result


def _parse_ts(value) -> float:
    if isinstance(value, (int, float)):
        return float(value) / 1000.0 if value > 10_000_000_000 \
            else float(value)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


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
        if isinstance(details, str):
            response = html_to_text(details)
        elif isinstance(details, list):
            response = html_to_text(" ".join(
                str(d.get("name", "")) if isinstance(d, dict) else str(d)
                for d in details))
        for interaction in record.get("userInteractions") or []:
            if isinstance(interaction, dict):
                raw = interaction.get("response") or \
                    interaction.get("text") or ""
                if isinstance(raw, str) and raw:
                    try:
                        parsed = json.loads(raw)
                        response = str(parsed.get("text") or response)
                    except ValueError:
                        response = html_to_text(raw) or response
        user_msg = CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"gemini|{ts}|{prompt}".encode()).hexdigest()[:20],
            role="user", text=_clip(prompt), ts=ts)
        asst_msg = CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"gemini|{ts}|{response}".encode()).hexdigest()[:20],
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
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("role") or "other")
        text = str(turn.get("content") or "").strip()
        if not text:
            continue
        messages.append(CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"muse|{turn.get('created_at')}|{text}".encode()
            ).hexdigest()[:20],
            role=role if role in ("user", "assistant") else "other",
            text=_clip(text), ts=_parse_ts(turn.get("created_at"))))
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
    for line in (text or "").splitlines():
        match = _TRANSCRIPT_RE.match(line.strip())
        if not match:
            if messages and line.strip():
                messages[-1].text = _clip(
                    messages[-1].text + "\n" + line.strip())
            continue
        date, clock, name, body = match.groups()
        ts = _parse_ts(f"{date}T{clock}")
        role = "assistant" if name.strip().lower() in (
            "muse", "assistant", "ai") else "user"
        messages.append(CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"txt|{ts}|{body}".encode()).hexdigest()[:20],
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
    for chunk in re.split(r"\n\s*\n", text or ""):
        for line in chunk.splitlines():
            cleaned = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", line).strip()
            cleaned = cleaned.lstrip("#").strip()
            if len(cleaned) >= 12:
                messages.append(CanonicalMessage(
                    provider_msg_id=hashlib.sha256(
                        f"md|{name}|{cleaned}".encode()).hexdigest()[:20],
                    role="user", text=_clip(cleaned)))
    result.conversations.append(CanonicalConversation(
        f"curated-{name}", name, messages, kind="curated"))
    return result


def parse_jsonl(text: str,
                result: Optional[ParseResult] = None) -> ParseResult:
    result = result or ParseResult("generic", "jsonl")
    messages = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            result.quarantined.append("jsonl: one bad line skipped")
            continue
        if not isinstance(obj, dict):
            continue
        body = str(obj.get("content") or obj.get("text") or "").strip()
        if not body:
            continue
        role = str(obj.get("role") or "user")
        messages.append(CanonicalMessage(
            provider_msg_id=str(obj.get("id") or hashlib.sha256(
                body.encode()).hexdigest()[:20]),
            role=role if role in ("user", "assistant") else "other",
            text=_clip(body), ts=_parse_ts(obj.get("ts")
                                           or obj.get("timestamp"))))
    result.conversations.append(CanonicalConversation(
        "jsonl", "Imported lines", messages))
    return result


# ---------------------------------------------------------------- WhatsApp
_WA_ANDROID = re.compile(
    r"^(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?:\s*[apAP][mM])?)\s*-\s*"
    r"(?:([^:]{1,80}):\s*)?(.*)$", re.MULTILINE)
_WA_IOS = re.compile(
    r"^\[(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?"
    r"(?:\s*[apAP][mM])?)\]\s*(?:([^:]{1,80}):\s*)?(.*)$", re.MULTILINE)
_WA_SYSTEM = ("messages and calls are end-to-end encrypted",
              "created group", "added you", "changed the subject",
              "security code changed", "left", "joined using")
_WA_MEDIA = ("<media omitted>", "image omitted", "video omitted",
             "audio omitted", "document omitted", "sticker omitted",
             "gif omitted")


def _wa_ts(date: str, clock: str) -> float:
    clock = clock.strip().upper().replace(".", "")
    for fmt in ("%d/%m/%Y %I:%M %p", "%d/%m/%y %I:%M %p",
                "%d/%m/%Y %H:%M", "%d/%m/%y %H:%M",
                "%m/%d/%Y %I:%M %p", "%m/%d/%y %I:%M %p",
                "%d/%m/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S"):
        try:
            return datetime.strptime(f"{date} {clock}", fmt).replace(
                tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    return 0.0


def parse_whatsapp_txt(text: str, chat_title: str = "WhatsApp chat",
                       result: Optional[ParseResult] = None
                       ) -> ParseResult:
    result = result or ParseResult("whatsapp", "whatsapp-txt")
    result.source = "whatsapp"
    messages: List[CanonicalMessage] = []
    senders = set()
    occurrence: Dict[str, int] = {}
    for raw_line in (text or "").splitlines():
        line = raw_line.replace("\u200e", "").replace("\u202f", " ")
        match = _WA_IOS.match(line) or _WA_ANDROID.match(line)
        if not match:
            if messages and line.strip():
                messages[-1].text = _clip(
                    messages[-1].text + "\n" + line.strip())
            continue
        date, clock, sender, body = match.groups()
        body = (body or "").strip()
        if not sender or any(s in body.lower() for s in _WA_SYSTEM):
            continue  # system line, not memory
        sender = sender.strip()
        senders.add(sender)
        if body.lower() in _WA_MEDIA or body.lower().endswith(" omitted"):
            body = "[media not in export]"
        ts = _wa_ts(date, clock)
        key = f"{sender}|{int(ts // 60)}|{body.lower()}"
        occurrence[key] = occurrence.get(key, 0) + 1
        messages.append(CanonicalMessage(
            provider_msg_id=hashlib.sha256(
                f"wa|{chat_title}|{key}|{occurrence[key]}".encode()
            ).hexdigest()[:24],
            role="other", text=_clip(body), ts=ts, sender=sender))
    kind = "group" if len(senders) > 2 else "dm"
    result.conversations.append(CanonicalConversation(
        provider_conv_id="wa-" + hashlib.sha256(
            chat_title.encode()).hexdigest()[:16],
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
    participants = [str(p.get("name", "")) for p in
                    data.get("participants") or [] if isinstance(p, dict)]
    title = _fix_mojibake(str(data.get("title") or
                              ", ".join(participants) or "Instagram DM"))
    messages = []
    occurrence: Dict[str, int] = {}
    for msg in reversed(data.get("messages") or []):
        if not isinstance(msg, dict):
            continue
        sender = _fix_mojibake(str(msg.get("sender_name") or ""))
        body = _fix_mojibake(str(msg.get("content") or "")).strip()
        if not body:
            if msg.get("photos") or msg.get("videos") or \
                    msg.get("audio_files"):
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
    result.conversations.append(CanonicalConversation(
        provider_conv_id="ig-" + hashlib.sha256(
            title.encode()).hexdigest()[:16],
        title=title, messages=messages, kind=kind))
    return result


# ---------------------------------------------------------------- sniffing
def parse_bytes(data: bytes, filename: str = "", *,
                include_branches: bool = False,
                quotas: Optional[dict] = None) -> ParseResult:
    """Sniff + parse any supported export. Unknown = preview only."""
    name = (filename or "").lower()
    if data[:2] == b"PK" or name.endswith(".zip"):
        return _parse_zip(data, include_branches=include_branches,
                          quotas=quotas)
    text = data.decode("utf-8", errors="replace")
    stripped = text.strip()
    # WhatsApp/transcript first: their lines start with '[' too.
    if _WA_IOS.search(text) or _WA_ANDROID.search(text):
        title = re.sub(r"\.(txt|zip)$", "", filename or "WhatsApp chat")
        title = re.sub(r"^WhatsApp Chat with ", "", title)
        return parse_whatsapp_txt(text, title or "WhatsApp chat")
    if _TRANSCRIPT_RE.search(text):
        return parse_transcript_txt(text)
    if name.endswith(".jsonl") or (stripped.startswith("{")
                                   and "\n{" in stripped):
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
    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
        first = parsed[0]
        if "mapping" in first:
            return parse_chatgpt(parsed,
                                 include_branches=include_branches,
                                 result=result)
        if "chat_messages" in first:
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
    chatgpt_files = sorted(find("conversations") )
    chatgpt_files = [n for n in chatgpt_files
                     if n.lower().endswith(".json")]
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
            if entry not in handled and "takeout" in entry.lower():
                result.skipped.append(
                    f"{entry}: non-Gemini Takeout product ignored")
        result.fingerprint = "gemini-takeout-zip"
        return result
    if ig_files:
        for entry in sorted(ig_files):
            handled.add(entry)
            parsed = _loads(entries[entry], entry, result)
            if parsed is not None:
                parse_instagram_json(parsed, result)
        result.fingerprint = "instagram-export-zip"
        return result
    if wa_files:
        for entry in wa_files:
            handled.add(entry)
            title = PurePosixPath(entry).parent.name or "WhatsApp chat"
            parse_whatsapp_txt(
                entries[entry].decode("utf-8", errors="replace"),
                title, result)
        result.fingerprint = "whatsapp-export-zip"
        return result
    if muse_files:
        entry = muse_files[0]
        handled.add(entry)
        parsed = _loads(entries[entry], entry, result)
        if parsed is not None:
            parse_muse_manifest(parsed, result)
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
