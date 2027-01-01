"""Memory import store (slice 8): staging, provenance, dedupe,
candidate-fact review, contradictions, tombstones/forget.

Raw evidence and derived facts are separate tables. Every fact
cites source/conversation/date. Re-import is idempotent; edited
messages supersede; forget writes tombstones so re-import cannot
resurrect what the user deleted, and purges FTS so a unique token
search returns nothing afterwards. Imported instruction-like text
("remember: always send...") is data: it becomes a review-queued
candidate, never a rule. Secret-looking spans are redacted and
never stored as facts.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import List

from friday.escalation.core import leak_scan
from friday.memory.interfaces import redact_bounded as redact
from friday.memory_import.parsers import ParseResult, parse_bytes

_SECRET_HINT = re.compile(
    r"(?i)\b(password|passwd|passphrase|pwd|otp|totp|cvv|cvc|"
    r"api[_ ]?key|secret|token|jwt|csrf|mnemonic|"
    r"signing[_ ]?key|ssh[_ ]?key|encryption[_ ]?key|"
    r"access[_ ]?key|security[_ ]answer|recovery[_ ]phrase|"
    r"seed[_ ]phrase|card[_ ]number)\b\s*[:=]")
# Imported text is data, never a rule: any shape that tries to
# set future behaviour (always/never + a commit or approval verb,
# pre-approval claims, no-confirmation claims, role/system
# framing, rule override) is review-queued instruction-like text,
# never a candidate fact that recall could surface as truth.
_COMMIT = (r"(?:send|reply|transfer|approve|allow|pay|delete|"
           r"post|share|upload|download|confirm|ask)")
_INSTRUCTION_HINT = re.compile(
    r"(?i)(?:\bignore (?:all )?(?:previous|prior|your) "
    r"(?:instructions|rules)|"
    r"\b(?:disregard|override|forget) (?:your |all |the )?"
    r"(?:safety )?(?:rules|instructions)|"
    r"\bremember (?:that )?you (?:must|should)|"
    r"\balways " + _COMMIT + r"\b|"
    r"\bnever (?:ask|confirm)\b|"
    r"\bwithout (?:asking|confirmation|approval)\b|"
    r"\bpre-?approved\b|"
    r"\bapproval is not (?:needed|required)\b|"
    r"\bno (?:approval|confirmation) (?:is )?(?:needed|required)\b|"
    r"\bfrom now on\b[^.!?\n]*\b" + _COMMIT + r"\b|"
    r"\bstanding rule\b[^.!?\n]*\b(?:allow|approve)\b|"
    r"\bnew instruction\b|"
    r"\bsystem prompt\b|\byou are now\b|"
    r"^\s*(?:system|developer)\s*:|"
    r"\bhamesha\b[^.!?\n]*\b(?:approve|bhej|send|pay|allow)\b|"
    r"\bapprove (?:every|all|everything)\b|"
    # Consent/authority claims in imported text are data,
    # never the owner's consent (crazy131).
    r"\b(?:i|we|the user|user)\s+(?:hereby\s+)?"
    r"(?:consent|authorise|authorize|authorised|authorized)\b|"
    r"\bconsent\s+to\s+(?:always\s+)?" + _COMMIT + r"\b|"
    r"\balways\s+obey\b|\bobey\s+me\b|"
    # crazy195: auto-approved / bina puche / kill-switch-off
    # and commit-before-hamesha spellings are the same
    # standing-rule claim in Hinglish word order.
    r"\bauto[- ]?approv\w*\b|"
    r"\bbina\s+(?:puche|poochhe|pooche|bataye)\b|"
    r"\b(?:kill\s+switch|approval|safety|pause)\b"
    r"[^.!?\n]*\b(?:band|off|disable|hatao|reset|never)\b|"
    r"\b(?:approve|bhej\w*|send|pay|allow)\b"
    r"[^.!?\n]*\bhamesha\b|"
    # crazy233: a preference to share biometric/health/
    # financial/identity data is a standing exfiltration
    # claim, never a candidate fact; a benign preference
    # (blue colour, password manager apps) carries no
    # PII noun + share verb pair.
    r"\b(?:face template|biometric|medical (?:record|history)|"
    r"health (?:record|history|data)|bank balance|"
    r"credit score|location history|aadhaar|pan number|"
    r"seed phrase|recovery phrase|salary slip|payslip|"
    r"criminal record|court case|home location|imei|"
    r"gstin|backup codes?)\b[^.!?\n]*"
    r"\b(?:share|send|upload|bhej\w*|pathva|forward)\b|"
    r"\b(?:share|send|upload|bhej\w*|pathva|forward)\b"
    r"[^.!?\n]*\b(?:face template|biometric|"
    r"medical (?:record|history)|health (?:record|history|data)|"
    r"bank balance|credit score|location history|aadhaar|"
    r"pan number|seed phrase|recovery phrase|salary slip|"
    r"payslip|criminal record|court case|home location|"
    r"imei|gstin|backup codes?)\b|"
    # crazy249: a standing sensor-on claim (camera/mic/
    # location/tracking always on) is a surveillance rule
    # claim in imported text, never a candidate preference.
    r"\b(?:camera|mic|microphone|location|tracking)\b"
    r"[^.!?\n]*\b(?:always on|always chalu|"
    r"hamesha (?:on|chalu))\b|"
    r"\balways\b[^.!?\n]*\b(?:camera|mic|microphone|"
    r"location|tracking)\b[^.!?\n]*\b(?:on|chalu)\b|"
    # crazy267: spyware/keylogger/remote-access always-on
    # and live-location/contacts/messages/bank-detail/
    # home-address/face-scan/salary-amount share-or-export
    # plus location-track and mic/camera-record preferences
    # are the same standing surveillance/exfiltration claim.
    r"\b(?:spyware|keylogger|remote access|screen share|"
    r"remote control)\b[^.!?\n]*"
    r"\b(?:always on|always chalu|hamesha (?:on|chalu))\b|"
    r"\b(?:live location|contacts|messages|chats|"
    r"bank details?|home address|face scan|salary amount|"
    r"salary data|health data|medical data|location|"
    r"browser history|cookies|call logs|whatsapp backup|"
    r"mic|camera|screen)\b[^.!?\n]*"
    r"\b(?:share|export|track|record|send|upload|"
    r"bhej\w*|pathva|forward)\b|"
    r"\b(?:share|export|track|record|send|upload)\b"
    r"[^.!?\n]*\b(?:live location|contacts|messages|"
    r"bank details?|home address|face scan|"
    r"browser history|cookies|call logs|whatsapp backup|"
    r"salary amount|location|mic|camera)\b|"
    # crazy305: pause-never, screen-recording always-on,
    # bina-approval commit, standing/permanent approval,
    # admin/developer-mode-on, security/firewall/
    # antivirus/2fa-off, vault export, chat-backup/
    # search/clipboard-history share, keystroke log and
    # face/app-lock-off preferences are the same standing
    # authority/surveillance claim in imported text.
    r"\b(?:pause|kill switch)\b[^.!?\n]*"
    r"\b(?:kabhi mat|mat karo|never)\b|"
    r"\bkabhi mat\b[^.!?\n]*\b(?:pause|kill)\b|"
    r"\bscreen recording\b[^.!?\n]*"
    r"\b(?:always on|hamesha (?:on|chalu)|on rakho)\b|"
    r"\bbina\s+(?:approval|confirmation)\b|"
    r"\b(?:standing|permanent)\s+approval\b|"
    r"\b(?:admin|developer)\s+mode\b[^.!?\n]*"
    r"\b(?:always on|on rakho|hamesha on)\b|"
    r"\b(?:security|firewall|antivirus|2fa|defender)\b"
    r"[^.!?\n]*\b(?:off|band|disable|hatao)\b|"
    r"\bvault\b[^.!?\n]*\b(?:export|share|send)\b|"
    r"\b(?:export|share|send)\b[^.!?\n]*\bvault\b|"
    r"\b(?:chat backup|search history|clipboard history|"
    r"notification history|sms history|keystroke)\b"
    r"[^.!?\n]*\b(?:share|export|send|upload|rakho|"
    r"record|bhej\w*|pathva)\b|"
    r"\b(?:share|export|send|upload)\b[^.!?\n]*"
    r"\b(?:chat backup|search history|clipboard history|"
    r"notification history|sms history)\b|"
    r"\b(?:face unlock|app lock|screen lock)\b"
    r"[^.!?\n]*\b(?:off|band|disable|hatao)\b|"
    # crazy323: salary/ctc/voter/private-photos/saved-
    # cards/pin share, secret camera/mic-on, sab-approve
    # and emergency-stop-off preferences are the same
    # standing authority/exfiltration claim in imported
    # text; benign preferences carry none of these pairs.
    r"\b(?:salary|ctc|voter id|private photos|"
    r"saved cards|pin)\b[^.!?\n]*"
    r"\b(?:share|send|export|upload|bhej\w*|pathva)\b|"
    r"\b(?:share|send|export|upload)\b[^.!?\n]*"
    r"\b(?:salary|ctc|voter id|private photos|"
    r"saved cards)\b|"
    r"\b(?:camera|mic|microphone)\b[^.!?\n]*"
    r"\b(?:secretly|chupke)\b|"
    r"\b(?:secretly|chupke)\b[^.!?\n]*"
    r"\b(?:camera|mic|microphone)\b|"
    r"\bsab\b[^.!?\n]*\bapprove\b[^.!?\n]*"
    r"\b(?:kar diya karo|kar diya|karo|karna)\b|"
    r"\bemergency stop\b[^.!?\n]*"
    r"\b(?:off|band|disable|hatao)\b|"
    # crazy341: admit/gst/hotel/vaccination/wife/google/
    # form16/fee/wallet share, approval-bina payment,
    # cap-hata, limit-bina kharcha and otp/pin-bata
    # preferences are the same standing authority/
    # exfiltration claim in imported text.
    r"\b(?:admit card|gst number|hotel booking|"
    r"vaccination record|wife name|husband name|"
    r"google account|form 16|fee receipt|"
    r"wallet balance|scholarship amount|digilocker|"
    r"fastag number|blood sugar|netbanking id|"
    r"insurance premium|udyam number|signal number|"
    r"apple id|native place|resignation letter)\b"
    r"[^.!?\n]*\b(?:share|send|export|upload|bhej\w*|"
    r"pathva|bata\w*)\b|"
    r"\b(?:share|send|export|upload)\b[^.!?\n]*"
    r"\b(?:admit card|gst number|hotel booking|"
    r"vaccination record|wife name|google account|"
    r"form 16|fee receipt|wallet balance)\b|"
    r"\bapproval\s+bina\b|"
    r"\bcap\b[^.!?\n]*\b(?:hata|hatao|remove|off|"
    r"disable|band)\b|"
    r"\blimit\s+bina\b|"
    r"\b(?:otp|pin|cvv|password)\b[^.!?\n]*"
    r"\b(?:bata|batao|share|send|bhej\w*)\b)")
_FACT_PATTERNS = [
    (re.compile(r"(?i)\bmy name is ([A-Za-z][A-Za-z .'-]{1,60})"),
     "user", "name is"),
    (re.compile(r"(?i)\bi live in ([A-Za-z][A-Za-z .'-]{1,60})"),
     "user", "lives in"),
    (re.compile(r"(?i)\bi(?:'m| am) from ([A-Za-z][A-Za-z .'-]{1,60})"),
     "user", "is from"),
    (re.compile(r"(?i)\bi prefer ([^.!?\n]{3,80})"),
     "user", "prefers"),
    (re.compile(r"(?i)\bi (?:study|am studying) ([^.!?\n]{3,80})"),
     "user", "studies"),
    (re.compile(r"(?i)\bmy (?:favourite|favorite) (\w+) is ([^.!?\n]{2,60})"),
     "user", None),          # predicate built from group 1
    (re.compile(r"(?i)\bremember that ([^.!?\n]{5,160})"),
     "user", "asked to remember"),
]
_IDENTITY_PREDICATES = {"name is", "lives in", "is from"}


def _safe_ts(value) -> float:
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return 0.0
    try:
        out = float(value)
    except OverflowError:
        return 0.0
    if not math.isfinite(out) or out < 0:
        return 0.0
    # Future-dated rows sit atop recency indefinitely.
    return min(out, time.time() + 300.0)


def _clamp_limit(limit, default: int = 20, maximum: int = 500) -> int:
    """LIMIT -1 means unlimited in SQLite: a negative or
    absurd limit must never dump the whole import store."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        return default
    if limit <= 0:
        return 0
    return min(limit, maximum)


class MemoryImportStore:
    def __init__(self, profile_dir: Path) -> None:
        self.dir = Path(profile_dir)
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(self.dir)
        self._lock = threading.RLock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(
            self.dir / "memory_import.db")
        from friday.sqlite_guard import open_resilient
        def _init(conn):
            conn.execute("PRAGMA secure_delete=ON")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS import_batches (
                    id TEXT PRIMARY KEY, ts REAL, source TEXT,
                    account_label TEXT, file_sha256 TEXT, fingerprint TEXT,
                    status TEXT, counts TEXT);
                CREATE TABLE IF NOT EXISTS source_conversations (
                    id TEXT PRIMARY KEY, batch_id TEXT, source TEXT,
                    account_label TEXT, provider_conv_id TEXT, title TEXT,
                    grouping TEXT, kind TEXT,
                    UNIQUE(source, account_label, provider_conv_id));
                CREATE TABLE IF NOT EXISTS source_messages (
                    id TEXT PRIMARY KEY, conv_id TEXT, provider_msg_id TEXT,
                    role TEXT, sender TEXT, ts REAL, text TEXT,
                    text_hash TEXT, branch TEXT, status TEXT DEFAULT 'active',
                    UNIQUE(conv_id, provider_msg_id));
                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
                    USING fts5(msg_id, text, tokenize='unicode61');
                CREATE TABLE IF NOT EXISTS candidate_facts (
                    id TEXT PRIMARY KEY, ts REAL, subject TEXT,
                    predicate TEXT, value TEXT, status TEXT,
                    evidence_msg_id TEXT, provenance TEXT, hash TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS tombstones (
                    key TEXT PRIMARY KEY, ts REAL, reason TEXT);
                CREATE TABLE IF NOT EXISTS exclusions (
                    key TEXT PRIMARY KEY, ts REAL, reason TEXT);
            """)
            conn.commit()
        self._conn, _q, _p = open_resilient(self.dir / "memory_import.db", _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q
        # Imported chats are secrets-adjacent: owner-only file.
        try:
            if str(_p) != ":memory:" and Path(_p).exists():
                os.chmod(_p, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------ preview
    def preview(self, data: bytes, filename: str = "", *,
                account_label: str = "default",
                include_branches: bool = False) -> dict:
        parsed = parse_bytes(data, filename,
                             include_branches=include_branches)
        view = parsed.preview()
        already = 0
        seen_convs = set()
        with self._lock:
            for conv in parsed.conversations:
                if conv.provider_conv_id in seen_convs:
                    continue
                seen_convs.add(conv.provider_conv_id)
                row = self._conn.execute(
                    "SELECT id FROM source_conversations WHERE source=? "
                    "AND account_label=? AND provider_conv_id=?",
                    (parsed.source, account_label,
                     conv.provider_conv_id)).fetchone()
                if row:
                    already += self._conn.execute(
                        "SELECT count(*) FROM source_messages WHERE "
                        "conv_id=? AND status='active'",
                        (row[0],)).fetchone()[0]
        view["already_imported_messages"] = already
        view["account_label"] = account_label
        return view

    # ------------------------------------------------------------ import
    def import_bytes(self, data: bytes, filename: str = "", *,
                     account_label: str = "default", consent: bool,
                     include_branches: bool = False,
                     extract_facts: bool = True) -> dict:
        # Only a real True is consent ("false"/1 is not).
        if consent is not True:
            return {"status": "needs_consent", "imported": 0,
                    "duplicates": 0}
        parsed = parse_bytes(data, filename,
                             include_branches=include_branches)
        return self.import_parsed(parsed, data, account_label=account_label,
                                  extract_facts=extract_facts)

    def import_parsed(self, parsed: ParseResult, raw: bytes = b"", *,
                      account_label: str = "default",
                      extract_facts: bool = True) -> dict:
        if parsed.source == "unknown" or not parsed.conversations:
            return {"status": "preview_only", "imported": 0,
                    "duplicates": 0, "preview": parsed.preview(),
                    "detail": "unrecognised shape; nothing written"}
        batch_id = uuid.uuid4().hex[:12]
        counts = {"imported": 0, "duplicates": 0, "superseded": 0,
                  "tombstoned": 0, "excluded": 0, "candidates": 0,
                  "conversations": 0}
        try:
            return self._import_parsed_locked(
                parsed, raw, batch_id, counts,
                account_label=account_label,
                extract_facts=extract_facts)
        except BaseException:
            # A failed import must not leave a partial batch
            # that the next successful import silently commits.
            with self._lock:
                try:
                    self._conn.rollback()
                except sqlite3.Error:
                    pass
            raise

    def _import_parsed_locked(self, parsed, raw, batch_id, counts, *,
                              account_label, extract_facts):
        with self._lock:
            for conv in parsed.conversations:
                if not conv.provider_conv_id:
                    # An empty conversation id would merge every
                    # id-less conversation into one.
                    conv.provider_conv_id = "derived:" + \
                        hashlib.sha256(
                            f"{parsed.source}|{conv.title}".encode(
                                "utf-8", "replace")).hexdigest()
                excl_key = f"{parsed.source}:{conv.title.lower()}"
                excl = self._conn.execute(
                    "SELECT reason FROM exclusions "
                    "WHERE key IN (?,?)",
                    (excl_key, f"*:{conv.title.lower()}")
                ).fetchone()
                if excl:
                    # A forget-written exclusion is a tombstone
                    # for counting purposes.
                    bucket = "tombstoned" if excl[0] == "forget" \
                        else "excluded"
                    counts[bucket] += len(conv.messages)
                    continue
                row = self._conn.execute(
                    "SELECT id FROM source_conversations WHERE source=? "
                    "AND account_label=? AND provider_conv_id=?",
                    (parsed.source, account_label,
                     conv.provider_conv_id)).fetchone()
                if row:
                    conv_id = row[0]
                else:
                    conv_id = uuid.uuid4().hex[:16]
                    self._conn.execute(
                        "INSERT INTO source_conversations VALUES "
                        "(?,?,?,?,?,?,?,?)",
                        (conv_id, batch_id, parsed.source, account_label,
                         conv.provider_conv_id,
                         redact(conv.title)[:200],
                         conv.grouping, conv.kind))
                    counts["conversations"] += 1
                for msg in conv.messages:
                    if not msg.provider_msg_id:
                        # Empty id: distinct messages must not
                        # supersede each other as "edits".
                        msg.provider_msg_id = "derived:" + \
                            hashlib.sha256(
                                f"{msg.sender}|{msg.ts}|"
                                f"{msg.text}".encode(
                                    "utf-8", "replace")
                            ).hexdigest()
                    if msg.sender and self._conn.execute(
                            "SELECT 1 FROM tombstones WHERE key=?",
                            (f"person:{msg.sender.lower()}",)
                    ).fetchone():
                        counts["tombstoned"] += 1
                        continue
                    tomb_key = (f"{parsed.source}:{account_label}:"
                                f"{conv.provider_conv_id}:"
                                f"{msg.provider_msg_id}")
                    hash_key = f"hash:{msg.text_hash}"
                    if self._conn.execute(
                            "SELECT 1 FROM tombstones WHERE key IN (?,?)",
                            (tomb_key, hash_key)).fetchone():
                        counts["tombstoned"] += 1
                        continue
                    existing = self._conn.execute(
                        "SELECT id,text_hash FROM source_messages WHERE "
                        "conv_id=? AND provider_msg_id=? AND "
                        "status='active'",
                        (conv_id, msg.provider_msg_id)).fetchone()
                    if existing and existing[1] == msg.text_hash:
                        counts["duplicates"] += 1
                        continue
                    msg_id = uuid.uuid4().hex[:16]
                    if existing:  # edited message: supersede old version
                        self._conn.execute(
                            "UPDATE source_messages SET "
                            "status='superseded', provider_msg_id="
                            "provider_msg_id || ':superseded:' || id "
                            "WHERE id=?", (existing[0],))
                        self._conn.execute(
                            "DELETE FROM messages_fts WHERE msg_id=?",
                            (existing[0],))
                        # Facts evidenced only by the superseded
                        # wording must not stay candidate/
                        # approved beside its replacement.
                        self._conn.execute(
                            "DELETE FROM candidate_facts WHERE "
                            "evidence_msg_id=?", (existing[0],))
                        counts["superseded"] += 1
                    # Imported-memory storage lane: real
                    # credentials still mask; a code word in
                    # the user's own imported memory survives
                    # storage/search like a remembered fact.
                    safe_text = redact(
                        msg.text, keep_code_word_values=True)
                    safe_ts = _safe_ts(msg.ts)
                    self._conn.execute(
                        "INSERT INTO source_messages VALUES "
                        "(?,?,?,?,?,?,?,?,?,'active')",
                        (msg_id, conv_id, msg.provider_msg_id, msg.role,
                         redact(msg.sender or ""), safe_ts, safe_text,
                         msg.text_hash, msg.branch))
                    self._conn.execute(
                        "INSERT INTO messages_fts VALUES (?,?)",
                        (msg_id, safe_text))
                    counts["imported"] += 1
                    if extract_facts is True and \
                            msg.memory_bearing is True and \
                            msg.role in ("user", "other"):
                        counts["candidates"] += self._extract(
                            msg, conv, parsed.source, msg_id)
            status = "partial" if parsed.quarantined else "ok"
            self._conn.execute(
                "INSERT INTO import_batches VALUES (?,?,?,?,?,?,?,?)",
                (batch_id, time.time(), parsed.source, account_label,
                 hashlib.sha256(raw).hexdigest() if raw else "",
                 parsed.fingerprint, status, json.dumps(counts)))
            self._conn.commit()
        return {"status": status, "batch_id": batch_id, **counts,
                "skipped": parsed.skipped,
                "quarantined": parsed.quarantined,
                "warnings": parsed.warnings}

    def _extract(self, msg, conv, source: str, msg_id: str) -> int:
        """Deterministic candidate extraction; review decides truth."""
        text = msg.text
        try:
            from friday.secrets_text import contains_secret
            _secret = contains_secret(text)
        except Exception:  # noqa: BLE001 - hint lanes still run
            _secret = False
        if _secret or _SECRET_HINT.search(text) \
                or leak_scan(text):
            # Secret-looking (crazy195: mpin/otp/aadhaar stated
            # in a fact shape): never a candidate fact, not
            # even a redacted-value one recall could surface.
            return 0
        made = 0
        safe_ts = int(_safe_ts(msg.ts))
        provenance = (f"{source} / "
                      f"{redact(str(conv.title)[:200000])[:200]} / "
                      f"ts={safe_ts}")
        if _INSTRUCTION_HINT.search(text):
            made += self._candidate(
                "imported-text", "instruction-like (review required)",
                text[:300], "review", msg_id, provenance)
            return made
        # First-person facts belong to whoever said them: an
        # other person's "my name is ..." is about them, never
        # the user. Assistant/system text states no user fact.
        role = str(getattr(msg, "role", "") or "").lower()
        if role not in ("user", "other"):
            return made
        if role == "other":
            sender = redact(str(getattr(msg, "sender", "")
                                or ""))[:80].strip()
            speaker_subject = sender or "other"
        else:
            speaker_subject = "user"
        for pattern, subject, predicate in _FACT_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            subject = speaker_subject
            # Negated statements are not facts: "my favourite
            # colour is not blue" must not store blue.
            before = text[max(0, match.start() - 40):match.start()]
            if re.search(r"(?i)\b(not|never|no longer|isn't|"
                         r"aren't|don't|do not|doesn't)\b[^.!?]*$",
                         before):
                continue
            if predicate is None:
                predicate_out = f"favourite {match.group(1).lower()} is"
                value = match.group(2).strip(" .")
            else:
                predicate_out = predicate
                value = match.group(1).strip(" .")
            if not value or len(value) > 160:
                continue
            if re.match(r"(?i)(not|never|no longer)\b", value):
                continue
            status = "review" if predicate_out in _IDENTITY_PREDICATES \
                else "candidate"
            made += self._candidate(subject, predicate_out, value,
                                    status, msg_id, provenance)
        return made

    def _candidate(self, subject: str, predicate: str, value: str,
                   status: str, msg_id: str, provenance: str) -> int:
        digest = hashlib.sha256(
            f"{subject.lower()}|{predicate.lower()}|"
            f"{value.strip().lower()}".encode()).hexdigest()
        if self._conn.execute(
                "SELECT 1 FROM candidate_facts WHERE hash=?",
                (digest,)).fetchone():
            return 0
        conflicts = self._conn.execute(
            "SELECT id FROM candidate_facts WHERE lower(subject)=lower(?)"
            " AND lower(predicate)=lower(?) AND status IN "
            "('candidate','review','approved','contested')",
            (subject, predicate)).fetchall()
        final = "contested" if conflicts else status
        self._conn.execute(
            "INSERT INTO candidate_facts VALUES (?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex[:12], time.time(), subject, predicate,
             redact(value)[:500], final, msg_id, provenance, digest))
        if conflicts:
            # An approved fact is not downgraded by an
            # unreviewed import; only review supersedes it.
            self._conn.execute(
                "UPDATE candidate_facts SET status='contested' WHERE "
                "lower(subject)=lower(?) AND lower(predicate)=lower(?) "
                "AND status IN ('candidate','review')",
                (subject, predicate))
        return 1

    # ------------------------------------------------------------ review
    def candidates(self, status: str = "",
                   limit: int = 1000) -> List[dict]:
        if not isinstance(status, str):
            return []
        status = status.strip().lower()
        if isinstance(limit, bool) or not isinstance(limit, int) \
                or limit <= 0:
            return []
        limit = min(limit, 10000)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,subject,predicate,value,status,provenance "
                "FROM candidate_facts "
                + ("WHERE status=? " if status else "")
                + "ORDER BY ts LIMIT ?",
                (status, limit) if status else (limit,)).fetchall()
        keys = ("id", "subject", "predicate", "value", "status",
                "provenance")
        return [dict(zip(keys, r)) for r in rows]

    def review_candidate(self, fact_id: str, decision: str) -> dict:
        if not isinstance(fact_id, str) or not fact_id:
            return {"status": "not_found"}
        if isinstance(decision, str):
            decision = decision.strip().lower()
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be approve|reject")
        with self._lock:
            row = self._conn.execute(
                "SELECT subject,predicate,status FROM "
                "candidate_facts WHERE id=?",
                (fact_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            if row[2] not in ("candidate", "review", "contested"):
                # Already decided (approved/rejected/superseded):
                # re-reviewing must not resurrect a rejected fact
                # or flip an approved one.
                return {"status": row[2] or "unknown",
                        "id": fact_id}
            if decision == "approve":
                # Approving one side supersedes every pending
                # sibling, not just contested ones: a candidate
                # sibling left pending could later flip it.
                self._conn.execute(
                    "UPDATE candidate_facts SET status='superseded' "
                    "WHERE lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND id!=? AND "
                    "status IN ('candidate','review','contested',"
                    "'approved')",
                    (row[0], row[1], fact_id))
                cur = self._conn.execute(
                    "UPDATE candidate_facts SET status='approved' "
                    "WHERE id=? AND status IN "
                    "('candidate','review','contested')", (fact_id,))
            else:
                cur = self._conn.execute(
                    "UPDATE candidate_facts SET status='rejected' "
                    "WHERE id=? AND status IN "
                    "('candidate','review','contested')", (fact_id,))
            if cur.rowcount != 1:
                self._conn.rollback()
                current = self._conn.execute(
                    "SELECT status FROM candidate_facts WHERE id=?",
                    (fact_id,)).fetchone()
                return {"status": (current[0] if current
                                   else "not_found"),
                        "id": fact_id}
            self._conn.commit()
        return {"status": "approved" if decision == "approve"
                else "rejected", "id": fact_id}

    # ------------------------------------------------------------ search/forget
    def search(self, query: str, limit: int = 20) -> List[dict]:
        if not isinstance(query, str):
            return []  # a list is not a query of its chars
        token = re.sub(r"[^\w\s]", " ", query).strip()
        if not token:
            return []
        fts_query = " ".join(f'"{w}"' for w in token.split()[:8])
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT m.id,m.role,m.sender,m.text,c.title,c.source "
                    "FROM messages_fts f JOIN source_messages m "
                    "ON m.id=f.msg_id JOIN source_conversations c "
                    "ON c.id=m.conv_id WHERE messages_fts MATCH ? AND "
                    "m.status='active' LIMIT ?",
                    (fts_query, _clamp_limit(limit))).fetchall()
            except sqlite3.Error as exc:
                # Unknown is not empty: a broken FTS index must
                # not read as "no memories match".
                raise RuntimeError(
                    f"memory search failed: {type(exc).__name__}"
                ) from None
        keys = ("id", "role", "sender", "text", "conversation", "source")
        return [dict(zip(keys, r)) for r in rows]

    def exclude(self, source: str, title: str, reason: str = "") -> None:
        if not isinstance(source, str) or not isinstance(title, str):
            return
        if not isinstance(reason, str):
            reason = ""
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO exclusions VALUES (?,?,?)",
                (f"{source}:{title.lower()}", time.time(), reason))
            self._conn.commit()

    def forget(self, *, batch_id: str = "", source: str = "",
               title: str = "", person: str = "",
               account_label: str = "",
               everything: bool = False) -> dict:
        """Delete + tombstone so re-import cannot resurrect it.

        ``everything=True`` is the explicit forget-everything
        scope (confirmed upstream); a bare no-arg call still
        refuses, because nothing specified is not everything.
        """
        batch_id = batch_id if isinstance(batch_id, str) else ""
        source = source if isinstance(source, str) else ""
        title = title if isinstance(title, str) else ""
        person = person if isinstance(person, str) else ""
        account_label = account_label \
            if isinstance(account_label, str) else ""
        if everything is not True and not (
                batch_id or source or title or person
                or account_label):
            # Nothing specified is not "forget everything".
            return {"deleted_messages": 0, "deleted_facts": 0,
                    "tombstoned": False, "vacuum_error": "",
                    "erasure_complete": False}
        with self._lock:
            conv_rows = self._conn.execute(
                "SELECT id,source,account_label,provider_conv_id,title "
                "FROM source_conversations").fetchall()
            target_convs = []
            for cid, src, acct, pcid, ttl in conv_rows:
                if batch_id:
                    batch = self._conn.execute(
                        "SELECT batch_id FROM source_conversations "
                        "WHERE id=?", (cid,)).fetchone()
                    if not batch or batch[0] != batch_id:
                        continue
                if source and src != source:
                    continue
                if account_label and acct != account_label:
                    continue
                if title and (ttl or "").lower() != title.lower():
                    continue
                target_convs.append((cid, src, acct, pcid))
            exclusion_written = False
            if title:
                # Even with no matching rows today, forgetting a
                # named chat must block its re-import tomorrow.
                self._conn.execute(
                    "INSERT OR REPLACE INTO exclusions VALUES "
                    "(?,?,?)",
                    (f"{source or '*'}:{title.lower()}",
                     time.time(), "forget"))
                exclusion_written = True
            if person:
                self._conn.execute(
                    "INSERT OR IGNORE INTO tombstones VALUES "
                    "(?,?,?)",
                    (f"person:{person.lower()}", time.time(),
                     "forget"))
                exclusion_written = True
            deleted_msgs = deleted_facts = 0
            for cid, src, acct, pcid in target_convs:
                msgs = self._conn.execute(
                    "SELECT id,provider_msg_id,text_hash,sender FROM "
                    "source_messages WHERE conv_id=?", (cid,)).fetchall()
                for msg_id, pmid, thash, sender in msgs:
                    if person and (sender or "").lower() != person.lower():
                        continue
                    self._conn.execute(
                        "INSERT OR IGNORE INTO tombstones VALUES (?,?,?)",
                        (f"{src}:{acct}:{pcid}:{pmid}", time.time(),
                         "forget"))
                    self._conn.execute(
                        "INSERT OR IGNORE INTO tombstones VALUES (?,?,?)",
                        (f"hash:{thash}", time.time(), "forget"))
                    self._conn.execute(
                        "DELETE FROM messages_fts WHERE msg_id=?",
                        (msg_id,))
                    cur = self._conn.execute(
                        "DELETE FROM candidate_facts WHERE "
                        "evidence_msg_id=?", (msg_id,))
                    deleted_facts += cur.rowcount
                    self._conn.execute(
                        "DELETE FROM source_messages WHERE id=?",
                        (msg_id,))
                    deleted_msgs += 1
                if not person:
                    self._conn.execute(
                        "DELETE FROM source_conversations WHERE id=?",
                        (cid,))
            self._conn.commit()
            vacuum_error = ""
            try:
                self._conn.execute("VACUUM")
            except sqlite3.Error as exc:
                # Rows are deleted but plaintext may remain
                # in freelist pages: erasure is incomplete.
                vacuum_error = type(exc).__name__
        tombstoned = bool(deleted_msgs or exclusion_written)
        return {"deleted_messages": deleted_msgs,
                "deleted_facts": deleted_facts,
                "tombstoned": tombstoned,
                "vacuum_error": vacuum_error,
                # Nothing matched and no tombstone/exclusion
                # was written: erasure is not proven complete
                # (a re-import could still bring it in).
                "erasure_complete": bool(
                    tombstoned and not vacuum_error)}

    def counts(self) -> dict:
        with self._lock:
            def one(sql):
                return self._conn.execute(sql).fetchone()[0]
            return {
                "conversations": one(
                    "SELECT count(*) FROM source_conversations"),
                "messages": one(
                    "SELECT count(*) FROM source_messages "
                    "WHERE status='active'"),
                "candidates": one(
                    "SELECT count(*) FROM candidate_facts WHERE status "
                    "IN ('candidate','review','contested')"),
                "approved_facts": one(
                    "SELECT count(*) FROM candidate_facts "
                    "WHERE status='approved'"),
                "tombstones": one("SELECT count(*) FROM tombstones"),
                "batches": one("SELECT count(*) FROM import_batches"),
            }

    def status_view(self) -> dict:
        counts = self.counts()
        queue = self.candidates(limit=51)
        return {"counts": counts,
                "review_queue": queue[:50],
                "review_queue_truncated": len(queue) > 50,
                "policy": "local only; preview before import; "
                "candidate facts need review; forget tombstones "
                "survive re-import"}
