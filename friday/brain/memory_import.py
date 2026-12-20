"""Memory import interface (seed for slice 8).

Import ChatGPT / Gemini / Muse / Claude exports into active
profile memory with source attribution and dedupe. Local only:
the export file the user picks in onboarding/settings is parsed
on-device, items land in ProfileMemory as facts/events with
source="import:<provider>", duplicates are skipped by the memory
store's normalised-text uniqueness, and nothing is uploaded.
Full per-provider parsers + review UI land in slice 8; this is
the contract plus a generic JSON/text parser that already works
for ChatGPT-style conversations.json and plain-text exports.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional

PROVIDERS = ("chatgpt", "gemini", "Muse", "claude", "generic")


@dataclass
class ImportedItem:
    text: str
    kind: str = "fact"          # fact | event | preference
    provider: str = "generic"
    conversation: str = ""

    @property
    def source(self) -> str:
        return f"import:{self.provider}"


def parse_generic(text: str, provider: str = "generic") -> List[ImportedItem]:
    """Best-effort parse: ChatGPT conversations.json, a JSON list
    of {text}/{content} objects, or plain text lines. Never raises
    on garbage; returns what it could honestly extract."""
    if provider not in PROVIDERS:
        provider = "generic"
    text = (text or "")[:5_000_000]
    items: List[ImportedItem] = []
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, list):
        for entry in data:
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("title", ""))[:120]
            mapping = entry.get("mapping")
            if isinstance(mapping, dict):
                for node in mapping.values():
                    msg = (node or {}).get("message") or {}
                    if (msg.get("author") or {}).get("role") != "user":
                        continue
                    parts = ((msg.get("content") or {})
                             .get("parts") or [])
                    joined = " ".join(
                        p for p in parts if isinstance(p, str)).strip()
                    if joined:
                        items.append(ImportedItem(
                            joined[:2000], "event", provider, title))
                continue
            body = entry.get("text") or entry.get("content") or ""
            if isinstance(body, str) and body.strip():
                items.append(ImportedItem(
                    body.strip()[:2000], "fact", provider, title))
        return items
    for line in text.splitlines():
        line = re.sub(r"^\s*[-*]\s+", "", line).strip()
        if len(line) >= 12:
            items.append(ImportedItem(line[:2000], "fact", provider))
    return items


def import_items(memory, items: Iterable[ImportedItem], *,
                 consent: bool) -> dict:
    """Dedupe + source attribution into ProfileMemory. Consent is
    explicit (user picked the file and tapped Import)."""
    if not consent:
        return {"status": "needs_consent", "imported": 0,
                "duplicates": 0}
    imported = duplicates = skipped = 0
    for item in items:
      try:
          if item.kind == "event":
              ref = memory.add_event(item.text, kind="imported",
                                     source=item.source)
              imported += 1 if ref else 0
          elif item.kind == "preference" and "=" in item.text:
              key, value = item.text.split("=", 1)
              memory.set_preference(key.strip(), value.strip(),
                                    source=item.source)
              imported += 1
          else:
              ref = memory.add_fact(item.text, source=item.source)
              if ref is None:
                  duplicates += 1
              else:
                  imported += 1
      except ValueError:
        skipped += 1
    return {"status": "ok", "imported": imported,
            "duplicates": duplicates, "skipped": skipped}
