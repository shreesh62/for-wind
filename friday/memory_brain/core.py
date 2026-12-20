"""Memory brain (slice 8 upgrade): best-in-world recall, no fry.

Tiered memory (working / episodic / semantic / people / procedural)
across domain namespaces (personal, friends, knowledge, Instagram,
WhatsApp, Gmail, work) with per-domain consent toggles. Gmail /
WhatsApp / Instagram knowledge arrives ONLY via export files or
GUI observation the user enabled: never connectors in core, and
connector-sourced writes are refused outright.

Hybrid retrieval: FTS5 candidates + deterministic local vector
abstraction (hashing embeddings, swappable for a real local model)
+ people-graph expansion + recency/importance/confidence scoring.
Every hit explains its score and cites provenance. Context packing
is relevant-only under token and latency budgets: irrelevant memory
is excluded with a stated reason, never stuffed in.

Freshness: TTLs per item, stale flags, a revalidation queue,
contradiction supersession (newer trusted fact wins, loser kept as
superseded history), consolidation/dedupe, and forget that
propagates through every tier with tombstones. Working memory is a
bounded ring so recall stays fast and the PC never fries.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from friday.escalation.core import leak_scan, redact

TIERS = ("working", "episodic", "semantic", "people", "procedural",
         "prospective")  # six tiers; core blocks are a curated view
DOMAINS = ("personal", "friends", "knowledge", "instagram",
           "whatsapp", "gmail", "work")
# Consent defaults: messaging/mail domains are opt-in, export/GUI only.
DEFAULT_CONSENT = {"personal": True, "friends": True,
                   "knowledge": True, "work": True,
                   "instagram": False, "whatsapp": False,
                   "gmail": False}
GUI_EXPORT_DOMAINS = {"instagram", "whatsapp", "gmail"}
ALLOWED_GUI_SOURCES = ("export", "gui_observation", "manual",
                       "user", "import")
SOURCE_TRUST = {"user": 1.0, "curated": 1.0, "manual": 0.95,
                "export": 0.9, "import": 0.85,
                "gui_observation": 0.8, "big_ai": 0.7,
                "inferred": 0.5}
DEFAULT_TTL = {"working": 1800.0, "episodic": None,
               "semantic": 180 * 86400.0, "people": 90 * 86400.0,
               "procedural": None, "prospective": None}
# TTL classes: volatile hours-days, medium weeks, stable no TTL.
TTL_CLASSES = {"volatile": 86400.0, "medium": 28 * 86400.0,
               "stable": None}
# Romanised Hinglish aliases so code-switched recall still lands.
HINGLISH_ALIASES = {"chai": "tea", "dost": "friend", "ghar": "home",
                    "padhna": "study", "padhai": "study",
                    "khaana": "food", "paani": "water",
                    "mummy": "mother", "papa": "father",
                    "bhai": "brother", "behen": "sister",
                    "kaam": "work", "paisa": "money",
                    "bimaar": "sick", "dawai": "medicine",
                    # Devanagari aliases (Marathi/Hindi script).
                    "आई": "mother", "माँ": "mother", "मम्मी": "mother",
                    "बाबा": "father", "पापा": "father",
                    "वडील": "father", "चहा": "tea", "चाय": "tea",
                    "घर": "home", "मित्र": "friend", "दोस्त": "friend",
                    "महाविद्यालय": "college", "विद्यापीठ": "university",
                    "पाणी": "water", "जेवण": "food", "काम": "work",
                    "पैसे": "money", "भाऊ": "brother",
                    "बहीण": "sister", "अभ्यास": "study"}
# Static facts do not expire; dynamic facts do (static/dynamic expiry).
STATIC_PREDICATES = {"name", "born", "birthplace", "mother",
                     "father", "native_language"}
VECTOR_DIM = 96
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def tokenize(text: str) -> List[str]:
    """Unicode tokens: Devanagari/Hinglish/English all first-class."""
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    normalized = normalized.replace("\u200c", "").replace("\u200d", "")
    return _TOKEN_RE.findall(normalized)


def embed(text: str) -> List[float]:
    """Deterministic local vector abstraction (hashing embedding).

    Word + character-trigram features so Hinglish spelling variants
    and Devanagari still land near each other. A real local
    embedding model can replace this behind the same interface;
    stored vectors carry the embedder version.
    """
    vec = [0.0] * VECTOR_DIM
    tokens = tokenize(text)
    features = list(tokens)
    for token in tokens:
        padded = f"#{token}#"
        features.extend(padded[i:i + 3]
                        for i in range(len(padded) - 2))
    for feature in features:
        digest = hashlib.sha256(feature.encode()).digest()
        index = int.from_bytes(digest[:2], "little") % VECTOR_DIM
        sign = 1.0 if digest[2] % 2 == 0 else -1.0
        vec[index] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 5) for v in vec]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b:
        return 0.0
    return sum(x * y for x, y in zip(a, b))


@dataclass
class MemoryItem:
    id: str
    tier: str
    domain: str
    subject: str
    predicate: str
    text: str
    ts: float
    importance: float = 0.5
    confidence: float = 0.9
    source: str = "user"
    provenance: str = ""
    person_id: str = ""
    thread: str = ""
    status: str = "active"
    expires_at: Optional[float] = None
    score: float = 0.0
    explain: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {k: v for k, v in vars(self).items()}


class MemoryBrain:
    def __init__(self, profile_dir: Path, *,
                 consent: Optional[Dict[str, bool]] = None,
                 working_capacity: int = 200,
                 clock=time.time, embedder=None,
                 reranker=None) -> None:
        # Embedding adapter: EmbeddingGemma2/Qwen3-Embedding local
        # or Cloudflare overflow; hashing is labelled fallback only.
        self.embedder = embedder
        self.reranker = reranker
        self.dir = Path(profile_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.consent = dict(DEFAULT_CONSENT)
        if consent:
            for key, value in consent.items():
                if key in DOMAINS:
                    self.consent[key] = bool(value)
        self._clock = clock
        self.working_capacity = working_capacity
        self._working: "OrderedDict[str, MemoryItem]" = OrderedDict()
        self.working_capacity = max(0, int(working_capacity))
        self._lock = threading.RLock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(
            self.dir / "memory_brain.db")
        self._conn = sqlite3.connect(
            str(self.dir / "memory_brain.db"), check_same_thread=False)
        self._conn.execute("PRAGMA secure_delete=ON")
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS brain_items (
                id TEXT PRIMARY KEY, tier TEXT, domain TEXT,
                subject TEXT, predicate TEXT, text TEXT, ts REAL,
                importance REAL, confidence REAL, source TEXT,
                provenance TEXT, person_id TEXT, thread TEXT,
                status TEXT, expires_at REAL, hash TEXT,
                vector TEXT, embedder TEXT);
            CREATE INDEX IF NOT EXISTS idx_brain_subject
                ON brain_items(lower(subject), lower(predicate));
            CREATE VIRTUAL TABLE IF NOT EXISTS brain_fts
                USING fts5(item_id, text, tokenize='unicode61');
            CREATE TABLE IF NOT EXISTS brain_edges (
                a TEXT, b TEXT, relation TEXT, weight REAL,
                PRIMARY KEY(a,b,relation));
            CREATE TABLE IF NOT EXISTS revalidation (
                item_id TEXT PRIMARY KEY, due_at REAL, reason TEXT,
                status TEXT DEFAULT 'pending');
            CREATE TABLE IF NOT EXISTS brain_tombstones (
                key TEXT PRIMARY KEY, ts REAL, reason TEXT);
            CREATE TABLE IF NOT EXISTS core_blocks (
                name TEXT PRIMARY KEY, text TEXT, updated_at REAL,
                version INTEGER DEFAULT 1);
            CREATE TABLE IF NOT EXISTS sleep_state (
                id INTEGER PRIMARY KEY CHECK(id=1), last_run REAL,
                stage TEXT, report TEXT);
            CREATE TABLE IF NOT EXISTS graph_entities(
                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'entity',
                aliases TEXT NOT NULL DEFAULT '[]',
                created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS graph_episodes(
                id TEXT PRIMARY KEY, source TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                occurred_at REAL, ingested_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS graph_edges(
                id TEXT PRIMARY KEY, source_entity TEXT NOT NULL,
                relation TEXT NOT NULL,
                target_entity TEXT NOT NULL DEFAULT '',
                fact TEXT NOT NULL, item_id TEXT, episode_id TEXT,
                valid_from REAL, valid_to REAL,
                learned_at REAL NOT NULL, invalidated_at REAL,
                modality TEXT NOT NULL DEFAULT 'fact');
            CREATE INDEX IF NOT EXISTS graph_edges_src
                ON graph_edges(source_entity, relation);
            CREATE TABLE IF NOT EXISTS core_block_proposals(
                id TEXT PRIMARY KEY, block TEXT NOT NULL,
                before_text TEXT NOT NULL, after_text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at REAL NOT NULL, decided_at REAL);
            CREATE TABLE IF NOT EXISTS consolidation_diffs(
                id TEXT PRIMARY KEY, diff_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at REAL NOT NULL, decided_at REAL);
        """)
        # Bi-temporal migration (additive): valid interval vs
        # learned/invalidated time. Corrections close/retract,
        # history is never deleted.
        cols = {r[1] for r in self._conn.execute(
            "PRAGMA table_info(brain_items)")}
        for col, decl in (("valid_from", "REAL"), ("valid_to", "REAL"),
                          ("learned_at", "REAL"),
                          ("invalidated_at", "REAL"),
                          ("superseded_by", "TEXT"),
                          ("ttl_class", "TEXT"),
                          ("trigger_at", "REAL"),
                          ("modality", "TEXT DEFAULT 'fact'")):
            if col not in cols:
                self._conn.execute(
                    f"ALTER TABLE brain_items ADD COLUMN {col} {decl}")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS brain_consent ("
            "domain TEXT PRIMARY KEY, enabled INTEGER)")
        for dom, enabled in self._conn.execute(
                "SELECT domain, enabled FROM brain_consent"):
            if dom in DOMAINS and dom not in (consent or {}):
                self.consent[dom] = bool(enabled)
        self._conn.commit()

    def attach_embedder(self, embedder) -> dict:
        """Attach a real local embedder after boot (detected
        local model). Existing vectors migrate lazily via
        reembed_batch; recall never compares across spaces."""
        self.embedder = embedder
        return {"embedder": self._embedder_name()}

    def reembed_batch(self, limit: int = 200) -> dict:
        """Migrate stored vectors to the current embedder,
        bounded per call (maintenance-friendly)."""
        name = self._embedder_name()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text FROM brain_items"
                " WHERE status IN ('active','contested')"
                " AND (embedder IS NULL OR embedder!=?) LIMIT ?",
                (name, max(0, int(limit)))).fetchall()
        done = 0
        for item_id, text in rows:
            vec = self._embed(text)
            with self._lock:
                self._conn.execute(
                    "UPDATE brain_items SET vector=?, embedder=?"
                    " WHERE id=?",
                    (json.dumps(vec), name, item_id))
                self._conn.commit()
            done += 1
        return {"reembedded": done, "embedder": name}

    def sync_consent(self, settings: dict) -> list:
        """Consent follows profile settings at decision time,
        not only at construction."""
        changed = []
        for domain in DOMAINS:
            key = f"memory.domain_{domain}"
            if key in (settings or {}) and \
                    bool(settings[key]) != bool(
                        self.consent.get(domain)):
                self.set_consent(domain, bool(settings[key]))
                changed.append(domain)
        return changed

    # ---------------------------------------------------------- consent
    def set_consent(self, domain: str, enabled: bool) -> dict:
        if domain not in DOMAINS:
            raise ValueError(f"unknown memory domain: {domain}")
        self.consent[domain] = bool(enabled)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO brain_consent VALUES (?,?)",
                (domain, 1 if enabled else 0))
            self._conn.commit()
        return {"domain": domain, "consent": self.consent[domain],
                "note": "existing memory retained until forgotten; "
                        "toggle stops new learning and recall"}

    # ---------------------------------------------------------- write
    def remember(self, text: str, *, tier: str = "semantic",
                 domain: str = "personal", subject: str = "",
                 predicate: str = "", importance: float = 0.5,
                 confidence: float = 0.9, source: str = "user",
                 provenance: str = "", person_id: str = "",
                 thread: str = "", ttl_s: Optional[float] = None,
                 ts: Optional[float] = None,
                 valid_from: Optional[float] = None,
                 ttl_class: str = "", trigger_at: Optional[float] = None,
                 modality: str = "fact",
                 correction: bool = False) -> dict:
        """Bi-temporal write: valid_from/valid_to is when the claim
        was true in the world; learned_at/invalidated_at is when
        JARVIS learned/retracted it. A change closes the old
        validity interval; a correction retracts it (never true)
        and tombstones it so consolidation cannot resurrect it.
        Plans/hypotheticals carry modality and are not facts."""
        if tier not in TIERS:
            raise ValueError(f"unknown memory tier: {tier}")
        if domain not in DOMAINS:
            raise ValueError(f"unknown memory domain: {domain}")
        if not self.consent.get(domain, False):
            return {"status": "consent_off", "domain": domain,
                    "detail": f"{domain} memory is off; enable the "
                              "domain toggle first"}
        if domain in GUI_EXPORT_DOMAINS and \
                source.split(":")[0] not in ALLOWED_GUI_SOURCES:
            return {"status": "refused_source", "domain": domain,
                    "detail": f"{domain} knowledge comes only via "
                              "export files or GUI observation you "
                              "enabled, never connectors"}
        text = redact((text or "").strip())
        if not text:
            return {"status": "rejected", "detail": "empty memory"}
        if len(text) > 50000:
            return {"status": "rejected",
                    "detail": "memory too long (50000 char limit)"}
        if ttl_class and ttl_class not in TTL_CLASSES:
            raise ValueError(f"unknown ttl_class: {ttl_class}")
        if ttl_s is not None and ttl_s < 0:
            return {"status": "rejected", "detail": "negative ttl"}
        if not math.isfinite(importance):
            importance = 0.5
        if not math.isfinite(confidence):
            confidence = 0.9
        if _SECRET_TEXT.search(text):
            return {"status": "rejected",
                    "detail": "secret-looking text is never stored "
                              "as memory"}
        now = float(ts if ts is not None else self._clock())
        digest = hashlib.sha256(
            f"{domain}|{subject.lower()}|{predicate.lower()}|"
            f"{text.lower()}".encode()).hexdigest()
        with self._lock:
            if self._conn.execute(
                    "SELECT 1 FROM brain_tombstones WHERE key=?",
                    (f"hash:{digest}",)).fetchone():
                return {"status": "tombstoned",
                        "detail": "this was forgotten; re-learning "
                                  "it needs explicit un-forget"}
            existing = self._conn.execute(
                "SELECT id FROM brain_items WHERE hash=? AND "
                "status='active' AND COALESCE(person_id,'')=?",
                (digest, person_id or "")).fetchone()
            if existing:
                self._conn.execute(
                    "UPDATE brain_items SET ts=?, importance="
                    "min(1.0, importance+0.05) WHERE id=?",
                    (now, existing[0]))
                self._conn.commit()
                return {"status": "duplicate", "id": existing[0]}
            # Contradiction supersession for fact-shaped items.
            superseded = []
            contested = False
            if subject and predicate:
                rows = self._conn.execute(
                    "SELECT id,confidence,source FROM brain_items "
                    "WHERE lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND domain=? AND "
                    "status='active' AND "
                    "COALESCE(modality,'fact') NOT IN "
                    "('hypothetical','plan') AND "
                    "COALESCE(person_id,'')=?",
                    (subject, predicate, domain,
                     person_id or "")).fetchall()
                if modality in ("hypothetical", "plan"):
                    rows = []  # a maybe never replaces a fact
                trust = SOURCE_TRUST.get(source.split(":")[0], 0.7) \
                    * confidence
                for old_id, old_conf, old_source in rows:
                    old_trust = SOURCE_TRUST.get(
                        str(old_source).split(":")[0], 0.7) * old_conf
                    if trust >= old_trust - 0.05:
                        if correction:
                            self._conn.execute(
                                "UPDATE brain_items SET status="
                                "'retracted', invalidated_at=?, "
                                "valid_to=valid_from WHERE id=?",
                                (now, old_id))
                            old_hash = self._conn.execute(
                                "SELECT hash FROM brain_items "
                                "WHERE id=?", (old_id,)).fetchone()
                            if old_hash:
                                self._conn.execute(
                                    "INSERT OR IGNORE INTO "
                                    "brain_tombstones VALUES (?,?,?)",
                                    (f"hash:{old_hash[0]}", now,
                                     "correction"))
                        else:
                            self._conn.execute(
                                "UPDATE brain_items SET status="
                                "'superseded', valid_to=?, "
                                "invalidated_at=? WHERE id=?",
                                (float(valid_from or now), now,
                                 old_id))
                        self._conn.execute(
                            "DELETE FROM brain_fts WHERE item_id=?",
                            (old_id,))
                        superseded.append(old_id)
                    else:
                        contested = True
            if predicate.lower() in STATIC_PREDICATES and \
                    ttl_s is None and not ttl_class:
                ttl_class = "stable"
            ttl = ttl_s if ttl_s is not None else (
                TTL_CLASSES[ttl_class] if ttl_class
                else DEFAULT_TTL[tier])
            expires = now + ttl if ttl else None
            item = MemoryItem(
                id=uuid.uuid4().hex[:16], tier=tier, domain=domain,
                subject=subject, predicate=predicate, text=text,
                ts=now, importance=max(0.0, min(1.0, importance)),
                confidence=max(0.0, min(1.0, confidence)),
                source=source, provenance=provenance[:500],
                person_id=person_id, thread=thread,
                status="contested" if contested else "active",
                expires_at=expires)
            if tier == "working":
                self._working[item.id] = item
                while len(self._working) > self.working_capacity:
                    self._working.popitem(last=False)
            self._conn.execute(
                "INSERT INTO brain_items (id,tier,domain,subject,"
                "predicate,text,ts,importance,confidence,source,"
                "provenance,person_id,thread,status,expires_at,hash,"
                "vector,embedder,valid_from,valid_to,learned_at,"
                "invalidated_at,superseded_by,ttl_class,trigger_at,"
                "modality) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?,?,?)",
                (item.id, tier, domain, subject, predicate, text, now,
                 item.importance, item.confidence, source,
                 item.provenance, person_id, thread, item.status,
                 expires, digest,
                 json.dumps(self._embed(
                     f"{subject} {predicate} {text}")),
                 self._embedder_name(), float(valid_from or now), None, now,
                 None, None, ttl_class or None, trigger_at, modality))
            for old_id in superseded:
                self._conn.execute(
                    "UPDATE brain_items SET superseded_by=? "
                    "WHERE id=?", (item.id, old_id))
                self._conn.execute(
                    "UPDATE graph_edges SET valid_to=?, "
                    "invalidated_at=? WHERE item_id=? AND "
                    "valid_to IS NULL", (now, now, old_id))
            self._conn.execute("INSERT INTO brain_fts VALUES (?,?)",
                               (item.id,
                                f"{subject} {predicate} {text}"))
            if person_id and subject:
                self._conn.execute(
                    "INSERT OR REPLACE INTO brain_edges VALUES "
                    "(?,?,?,?)", (person_id, subject.lower(),
                                  predicate or "related", 1.0))
            self._graph_write(item, source, modality, now,
                              valid_from)
            self._conn.commit()
        return {"status": item.status, "id": item.id,
                "superseded": superseded,
                "modality": modality,
                "modality_label": (
                    "hypothetical (not a fact; excluded from "
                    "factual recall)"
                    if modality in ("hypothetical", "plan")
                    else modality)}

    def remember_working(self, text: str, **kwargs) -> dict:
        kwargs.setdefault("tier", "working")
        return self.remember(text, **kwargs)

    # ---------------------------------------------------------- recall
    _COLS = ("id,tier,domain,subject,predicate,text,ts,importance,"
             "confidence,source,provenance,person_id,thread,status,"
             "expires_at,hash,vector,embedder,valid_from,valid_to,"
             "learned_at,invalidated_at,superseded_by,ttl_class,"
             "trigger_at,modality")

    def _candidates(self, query: str, domains: List[str],
                    limit: int = 300,
                    as_of: Optional[float] = None) -> List[tuple]:
        tokens = tokenize(query)[:12]
        expanded = tokens + [HINGLISH_ALIASES[t] for t in tokens
                             if t in HINGLISH_ALIASES]
        rows: Dict[str, tuple] = {}
        if not domains:
            return []
        marks = ",".join("?" * len(domains))
        if as_of is not None:
            # Bi-temporal point-in-time: interval contains as_of,
            # retracted never, superseded history included.
            for row in self._conn.execute(
                    f"SELECT {self._COLS} FROM brain_items WHERE "
                    "status IN ('active','contested','superseded') "
                    f"AND domain IN ({marks}) "
                    "AND (valid_from IS NULL OR valid_from<=?) AND "
                    "(valid_to IS NULL OR valid_to>?) "
                    "ORDER BY ts DESC LIMIT 2000",
                    (*domains, as_of, as_of)):
                rows[row[0]] = row
            return [r for r in rows.values() if r[2] in domains]
        if expanded:
            fts_query = " OR ".join(f'"{t}"' for t in expanded)
            try:
                for row in self._conn.execute(
                        f"SELECT i.{',i.'.join(self._COLS.split(','))} "
                        "FROM brain_fts f JOIN brain_items i "
                        "ON i.id=f.item_id WHERE brain_fts MATCH ? AND "
                        "i.status IN ('active','contested') "
                        f"AND i.domain IN ({marks}) LIMIT ?",
                        (fts_query, *domains, limit)):
                    rows[row[0]] = row
            except sqlite3.Error:
                pass
        # Vector/graph channel candidates: recent+important union so
        # semantic neighbours without lexical overlap still surface.
        for row in self._conn.execute(
                f"SELECT {self._COLS} FROM brain_items WHERE status "
                f"IN ('active','contested') AND domain IN ({marks}) "
                "ORDER BY importance DESC, ts DESC LIMIT ?",
                (*domains, limit)):
            rows.setdefault(row[0], row)
        return [r for r in rows.values() if r[2] in domains]

    def _ppr(self, seeds: List[str]) -> Dict[str, float]:
        """Personalized PageRank, bounded to the seed neighbourhood.

        Loading the whole graph per recall breaks the latency budget
        at scale, so expand at most 2 hops / 2000 edges from seeds.
        """
        adjacency: Dict[str, List[str]] = {}
        frontier = set(seeds)
        seen = set(seeds)
        for _hop in range(2):
            if not frontier or len(seen) > 2000:
                break
            marks = ",".join("?" * len(frontier))
            nxt = set()
            for a, b in self._conn.execute(
                    f"SELECT a,b FROM brain_edges WHERE a IN ({marks}) "
                    f"OR b IN ({marks}) LIMIT 2000",
                    (*frontier, *frontier)):
                adjacency.setdefault(a, []).append(b)
                adjacency.setdefault(b, []).append(a)
                nxt.update((a, b))
            for subject, pid in self._conn.execute(
                    "SELECT DISTINCT lower(subject), person_id FROM "
                    "brain_items WHERE subject!='' AND person_id!='' "
                    f"AND (lower(subject) IN ({marks}) "
                    f"OR person_id IN ({marks})) LIMIT 2000",
                    (*frontier, *frontier)):
                adjacency.setdefault(subject, []).append(pid)
                adjacency.setdefault(pid, []).append(subject)
                nxt.update((subject, pid))
            frontier = nxt - seen
            seen |= nxt
        nodes = set(adjacency) | set(seeds)
        if not nodes or not seeds:
            return {}
        rank = {n: (1.0 / len(seeds) if n in seeds else 0.0)
                for n in nodes}
        teleport = dict(rank)
        for _ in range(25):
            new = {n: 0.15 * teleport.get(n, 0.0) for n in nodes}
            for node, neighbours in adjacency.items():
                if not neighbours or rank.get(node, 0) == 0:
                    continue
                share = 0.85 * rank[node] / len(neighbours)
                for neighbour in neighbours:
                    new[neighbour] = new.get(neighbour, 0.0) + share
            rank = new
        return rank

    def recall(self, query: str, *, domains: Optional[List[str]] = None,
               person_id: str = "", thread: str = "",
               since: Optional[float] = None,
               until: Optional[float] = None,
               limit: int = 10,
               include_stale: bool = False,
               as_of: Optional[float] = None,
               include_hypothetical: bool = False) -> dict:
        """Hybrid FTS + vector + graph PPR, fused with weighted
        Reciprocal Rank Fusion (k=60), then recency/importance/
        confidence/validity multipliers. Deterministic, no LLM."""
        started = time.perf_counter()
        limit = max(0, min(int(limit), 200))
        if limit == 0 or not (query or "").strip():
            return {"query": query, "items": [],
                    "candidates_considered": 0,
                    "domains_searched": [d for d in (domains or DOMAINS)
                                         if self.consent.get(d, False)],
                    "elapsed_ms": 0.0}
        allowed = [d for d in (domains or DOMAINS)
                   if self.consent.get(d, False)]
        now = self._clock()
        query_vec = self._embed(query)
        query_tokens = set(tokenize(query))
        query_tokens |= {HINGLISH_ALIASES[t] for t in query_tokens
                         if t in HINGLISH_ALIASES}
        with self._lock:
            rows = self._candidates(query, allowed, as_of=as_of)
            seeds = [s for s in [person_id] if s]
            seeds += [t for t in query_tokens]
            ppr = self._ppr(seeds)
        scored = []
        for row in rows:
            (item_id, tier, domain, subject, predicate, text, ts,
             importance, confidence, source, provenance, pid, thr,
             status, expires, _hash, vector, _emb, valid_from,
             valid_to, learned_at, _inv, _sup, ttl_class,
             _trigger, modality) = row
            if since is not None and ts < since:
                continue
            if until is not None and ts > until:
                continue
            if as_of is None and valid_to is not None \
                    and valid_to <= now and status == "active":
                continue  # validity closed: not true now
            if (modality or "fact") in ("hypothetical", "plan") \
                    and not include_hypothetical:
                continue  # labelled, excluded from factual recall
            stale = bool(expires and expires < now)
            if stale and not include_stale and as_of is None:
                self._enqueue_revalidation(item_id, "ttl_expired")
                continue
            item_tokens = set(tokenize(f"{subject} {predicate} {text}"))
            item_tokens |= {HINGLISH_ALIASES[t] for t in item_tokens
                            if t in HINGLISH_ALIASES}
            lexical = (len(query_tokens & item_tokens)
                       / max(1, len(query_tokens)))
            try:
                vec = json.loads(vector or "[]")
            except ValueError:
                vec = []
            # Vectors from a different embedder live in a
            # different space: comparing them is noise. Lexical
            # + graph channels still rank those items until
            # reembed_batch migrates them.
            semantic = (max(0.0, cosine(query_vec, vec))
                        if _emb == self._embedder_name() else 0.0)
            graph = max(ppr.get(subject.lower(), 0.0),
                        ppr.get(pid, 0.0)) if ppr else 0.0
            if person_id and pid == person_id:
                graph = max(graph, 0.5)
            scored.append(dict(
                row=row, lexical=lexical, semantic=semantic,
                graph=graph, stale=stale, ts=ts,
                importance=importance, confidence=confidence,
                status=status, modality=modality or "fact",
                item_tokens=item_tokens, text=text,
                valid_from=valid_from, valid_to=valid_to,
                learned_at=learned_at, ttl_class=ttl_class))
        # Channel ranks -> weighted RRF k=60.
        channels = [("lexical", 1.0), ("semantic", 0.9),
                    ("graph", 0.8)]
        for name, _w in channels:
            ranked = sorted(scored, key=lambda s: -s[name])
            for rank, entry in enumerate(ranked, start=1):
                entry[f"{name}_rank"] = rank if entry[name] > 0 else 0
        items: List[MemoryItem] = []
        for entry in scored:
            row = entry["row"]
            rrf = sum(w / (60 + entry[f"{name}_rank"])
                      for name, w in channels
                      if entry[f"{name}_rank"])
            rrf_norm = rrf / (sum(w for _n, w in channels) / 61.0)
            age_days = max(0.0, (now - entry["ts"]) / 86400.0)
            half_life = {"whatsapp": 30.0, "instagram": 30.0,
                         "gmail": 60.0}.get(row[2], 180.0)
            recency = math.exp(-age_days / half_life)
            context = 0.0
            if thread and row[12] == thread:
                context += 0.15
            if person_id and row[11] == person_id:
                context += 0.15
            score = rrf_norm * (0.55 + 0.2 * recency
                                + 0.15 * entry["importance"]
                                + 0.1 * entry["confidence"]) + context
            # RRF is rank-only: gate by absolute relevance magnitude
            # so irrelevant items cannot ride ranks into context.
            semantic_factor = max(
                0.0, min(1.0, (entry["semantic"] - 0.3) / 0.5))
            relevance = max(entry["lexical"], semantic_factor,
                            0.6 if entry["graph"] > 0.2 else 0.0)
            score = (0.75 * score + 0.25 * entry["lexical"]) \
                * (0.08 + 0.92 * relevance)
            _nums = [t for t in query_tokens if t.isdigit()]
            if _nums and all(t in entry["item_tokens"]
                             for t in _nums):
                score += 0.5  # exact numeric id wins (D-M11)
            if query.lower() in entry["text"].lower():
                score += 0.3
            if entry["status"] == "contested":
                score *= 0.7
            if entry["stale"]:
                score *= 0.5
            if entry["modality"] != "fact":
                score *= 0.85  # plans/hypotheticals are not facts
            item = MemoryItem(
                id=row[0], tier=row[1], domain=row[2], subject=row[3],
                predicate=row[4], text=row[5], ts=row[6],
                importance=row[7], confidence=row[8], source=row[9],
                provenance=row[10], person_id=row[11], thread=row[12],
                status=row[13], expires_at=row[14],
                score=round(min(score, 1.5), 4),
                explain={"lexical": round(entry["lexical"], 3),
                         "semantic": round(entry["semantic"], 3),
                         "graph_ppr": round(entry["graph"], 4),
                         "rrf": round(rrf, 5),
                         "channel_ranks": {
                             n: entry[f"{n}_rank"]
                             for n, _w in channels},
                         "recency": round(recency, 3),
                         "importance": row[7], "confidence": row[8],
                         "stale": entry["stale"],
                         "valid_from": entry["valid_from"],
                         "valid_to": entry["valid_to"],
                         "learned_at": entry["learned_at"],
                         "ttl_class": entry["ttl_class"],
                         "modality": entry["modality"],
                         "provenance": row[10] or row[9]})
            items.append(item)
        # Working memory participates, bounded and fresh.
        for item in list(self._working.values()):
            if item.domain not in allowed:
                continue
            if item.expires_at and item.expires_at < now:
                continue
            overlap = len(query_tokens
                          & set(tokenize(item.text))) / max(
                              1, len(query_tokens))
            if overlap:
                clone = MemoryItem(**{**vars(item),
                                      "score": round(0.4 + 0.4 * overlap, 4),
                                      "explain": {"working": True,
                                                  "lexical": overlap,
                                                  "provenance":
                                                  item.provenance
                                                  or item.source}})
                items.append(clone)
        items.sort(key=lambda i: -i.score)
        if self.reranker is not None and items:
            try:
                order = self.reranker.rerank(
                    query, [i.text for i in items])
                items = [items[i] for i in order
                         if 0 <= i < len(items)] + [
                    i for j, i in enumerate(items)
                    if j not in set(order)]
                for i in items:
                    i.explain["reranker"] = getattr(
                        self.reranker, "name", "qwen3-reranker")
            except Exception:
                pass  # RRF order stands; reranker is optional
        # Dedupe working/persistent copies of the same item.
        seen, unique = set(), []
        for item in items:
            if item.id in seen:
                continue
            seen.add(item.id)
            unique.append(item)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return {"query": query, "items": [i.to_dict()
                                          for i in unique[:limit]],
                "candidates_considered": len(rows),
                "domains_searched": allowed,
                "elapsed_ms": round(elapsed_ms, 2)}

    def disambiguate_person(self, name: str, *, domain: str = "",
                            thread: str = "") -> dict:
        """Same-name people stay separate; context picks, ties ask."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT person_id, domain, thread, max(ts), count(*) "
                "FROM brain_items WHERE lower(subject)=lower(?) AND "
                "person_id!='' AND status IN ('active','contested') "
                "GROUP BY person_id, domain, thread",
                (name,)).fetchall()
            rows = [r for r in rows if self.consent.get(r[1], False)]
        people: Dict[str, dict] = {}
        for pid, dom, thr, last_ts, count in rows:
            entry = people.setdefault(pid, {"person_id": pid,
                                            "score": 0.0,
                                            "last_ts": last_ts,
                                            "mentions": 0})
            entry["mentions"] += count
            entry["last_ts"] = max(entry["last_ts"], last_ts or 0)
            if domain and dom == domain:
                entry["score"] += 2.0
            if thread and thr == thread:
                entry["score"] += 3.0
        ranked = sorted(people.values(),
                        key=lambda p: (-p["score"], -p["last_ts"]))
        if not ranked:
            return {"status": "unknown_person", "name": name}
        if len(ranked) > 1 and ranked[0]["score"] == ranked[1]["score"]:
            return {"status": "ambiguous", "name": name,
                    "candidates": ranked,
                    "detail": "same-name people with no context to "
                              "separate them; ask which one"}
        return {"status": "resolved", "name": name,
                "person_id": ranked[0]["person_id"],
                "candidates": ranked}

    # ---------------------------------------------------------- packing
    def pack_context(self, query: str, *, token_budget: int = 1200,
                     latency_budget_ms: float = 80.0,
                     min_score: float = 0.18,
                     **recall_kwargs) -> dict:
        """Relevance-gated anti-dump packing: threshold + MMR
        diversity + hard token budget + progressive disclosure
        (compact index lines first, full text on demand). Below
        the gate, abstain honestly instead of dumping irrelevant
        memory."""
        result = self.recall(query, limit=50, **recall_kwargs)
        packed, excluded, used = [], [], 0
        packed_token_sets = []
        for item in result["items"]:
            if len(packed) >= 12:
                excluded.append({"id": item["id"],
                                 "reason": "pack item cap (12)"})
                continue
            tokens = max(1, len(item["text"]) // 4)
            if item["score"] < min_score:
                excluded.append({"id": item["id"],
                                 "reason": f"score {item['score']} "
                                 f"below relevance gate {min_score}"})
                continue
            item_tokens = set(tokenize(item["text"]))
            if any(item_tokens and packed_tokens and
                   len(item_tokens & packed_tokens)
                   / len(item_tokens | packed_tokens) > 0.85
                   for packed_tokens in packed_token_sets):
                excluded.append({"id": item["id"],
                                 "reason": "near-duplicate of packed "
                                 "item (MMR diversity)"})
                continue
            if used + tokens > token_budget:
                excluded.append({"id": item["id"],
                                 "reason": "token budget full; lower "
                                 "ranked than packed items"})
                continue
            used += tokens
            packed_token_sets.append(item_tokens)
            packed.append({**item, "est_tokens": tokens})
        index_lines = [
            f"[{i['tier']}/{i['domain']}] {i['subject']} "
            f"{i['predicate']} {i['text'][:80]} "
            f"(score {i['score']}, {i['explain']['provenance']})"
            for i in packed]
        return {"query": query, "packed": packed, "excluded": excluded,
                "index_lines": index_lines,
                "abstained": not packed,
                "abstain_detail": ("I don't have relevant memory "
                                   "for that" if not packed else ""),
                "est_tokens": used, "token_budget": token_budget,
                "elapsed_ms": result["elapsed_ms"],
                "latency_budget_ms": latency_budget_ms,
                "within_latency": result["elapsed_ms"]
                <= latency_budget_ms,
                "detail": "relevant-only: gate + MMR + token budget; "
                          "irrelevant excluded with reasons"}

    # ---------------------------------------------------------- freshness
    def _enqueue_revalidation(self, item_id: str, reason: str) -> None:
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT OR IGNORE INTO revalidation VALUES "
                    "(?,?,?,'pending')",
                    (item_id, self._clock(), reason))
                self._conn.commit()
        except sqlite3.Error:
            pass

    def revalidation_queue(self, limit: int = 50) -> List[dict]:
        now = self._clock()
        with self._lock:
            stale = self._conn.execute(
                "SELECT id FROM brain_items WHERE status='active' "
                "AND expires_at IS NOT NULL AND expires_at<?",
                (now,)).fetchall()
            for (item_id,) in stale:
                self._conn.execute(
                    "INSERT OR IGNORE INTO revalidation VALUES "
                    "(?,?,?,'pending')", (item_id, now, "ttl_expired"))
            self._conn.commit()
            rows = self._conn.execute(
                "SELECT r.item_id, r.reason, i.subject, i.predicate, "
                "i.text, i.domain FROM revalidation r JOIN brain_items "
                "i ON i.id=r.item_id WHERE r.status='pending' "
                "LIMIT ?", (limit,)).fetchall()
        keys = ("item_id", "reason", "subject", "predicate", "text",
                "domain")
        return [dict(zip(keys, r)) for r in rows]

    def revalidate(self, item_id: str, *, confirmed: bool,
                   new_text: str = "") -> dict:
        now = self._clock()
        with self._lock:
            row = self._conn.execute(
                "SELECT tier,domain,subject,predicate,text FROM "
                "brain_items WHERE id=?", (item_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            tier, domain, subject, predicate, text = row
            self._conn.execute(
                "UPDATE revalidation SET status='done' WHERE item_id=?",
                (item_id,))
            if confirmed and not new_text:
                ttl = DEFAULT_TTL.get(tier)
                self._conn.execute(
                    "UPDATE brain_items SET ts=?, expires_at=? "
                    "WHERE id=?",
                    (now, now + ttl if ttl else None, item_id))
                self._conn.commit()
                return {"status": "confirmed_fresh", "id": item_id}
            self._conn.commit()
        if new_text:
            out = self.remember(new_text, tier=tier, domain=domain,
                                subject=subject, predicate=predicate,
                                source="user",
                                provenance="revalidation")
            if out.get("status") not in ("active", "contested"):
                return out  # rejected/consent_off: say so honestly
            return {**out, "status": "superseded_with_new"}
        with self._lock:
            self._conn.execute(
                "UPDATE brain_items SET status='expired' WHERE id=?",
                (item_id,))
            self._conn.execute(
                "DELETE FROM brain_fts WHERE item_id=?", (item_id,))
            self._conn.commit()
        return {"status": "expired", "id": item_id}

    # ---------------------------------------------------------- consolidation
    def consolidate(self, *, episodic_cap: int = 5000) -> dict:
        """Dedupe near-identical, promote repeats, prune for no-fry."""
        merged = promoted = pruned = 0
        now = self._clock()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,tier,domain,subject,predicate,text,"
                "importance FROM brain_items WHERE status='active'"
            ).fetchall()
            by_key: Dict[str, list] = {}
            for row in rows:
                key = f"{row[2]}|{row[3].lower()}|{row[4].lower()}"
                by_key.setdefault(key, []).append(row)
            for group in by_key.values():
                if len(group) < 2:
                    continue
                token_sets = [set(tokenize(r[5])) for r in group]
                for i in range(len(group)):
                    for j in range(i + 1, len(group)):
                        a, b = token_sets[i], token_sets[j]
                        if not a or not b:
                            continue
                        jaccard = len(a & b) / len(a | b)
                        if jaccard >= 0.9:
                            keep, drop = (group[i], group[j]) \
                                if group[i][6] >= group[j][6] \
                                else (group[j], group[i])
                            self._conn.execute(
                                "UPDATE brain_items SET status="
                                "'superseded' WHERE id=?", (drop[0],))
                            self._conn.execute(
                                "DELETE FROM brain_fts WHERE item_id=?",
                                (drop[0],))
                            self._conn.execute(
                                "UPDATE brain_items SET importance="
                                "min(1.0, importance+0.1) WHERE id=?",
                                (keep[0],))
                            merged += 1
            # Repeated episodic facts promote to semantic.
            repeats = self._conn.execute(
                "SELECT subject,predicate,count(*) c FROM brain_items "
                "WHERE tier='episodic' AND status='active' AND "
                "subject!='' GROUP BY lower(subject),"
                "lower(predicate) HAVING c>=3").fetchall()
            for subject, predicate, _count in repeats:
                exists = self._conn.execute(
                    "SELECT 1 FROM brain_items WHERE tier='semantic' "
                    "AND lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND status='active'",
                    (subject, predicate)).fetchone()
                if not exists:
                    latest = self._conn.execute(
                        "SELECT domain,text FROM brain_items WHERE "
                        "tier='episodic' AND lower(subject)=lower(?) "
                        "AND lower(predicate)=lower(?) "
                        "ORDER BY ts DESC LIMIT 1",
                        (subject, predicate)).fetchone()
                    if latest:
                        promoted += 1
                        # Insert after releasing lock work below.
                        self._promote_queue = getattr(
                            self, "_promote_queue", [])
                        self._promote_queue.append(
                            (latest[0], subject, predicate, latest[1]))
            # Prune expired working + overflow low-importance episodic.
            cur = self._conn.execute(
                "UPDATE brain_items SET status='expired' WHERE "
                "tier='working' AND expires_at IS NOT NULL AND "
                "expires_at<?", (now,))
            pruned += cur.rowcount
            count = self._conn.execute(
                "SELECT count(*) FROM brain_items WHERE "
                "tier='episodic' AND status='active'").fetchone()[0]
            if count > episodic_cap:
                excess = count - episodic_cap
                old = self._conn.execute(
                    "SELECT id FROM brain_items WHERE tier='episodic' "
                    "AND status='active' ORDER BY importance ASC, "
                    "ts ASC LIMIT ?", (excess,)).fetchall()
                for (item_id,) in old:
                    self._conn.execute(
                        "UPDATE brain_items SET status='archived' "
                        "WHERE id=?", (item_id,))
                    self._conn.execute(
                        "DELETE FROM brain_fts WHERE item_id=?",
                        (item_id,))
                    pruned += 1
            self._conn.commit()
        promoted = 0
        for domain, subject, predicate, text in getattr(
                self, "_promote_queue", []):
            out = self.remember(
                text, tier="semantic", domain=domain,
                subject=subject, predicate=predicate,
                source="inferred",
                provenance="consolidation: repeated episodic",
                confidence=0.75)
            if out.get("status") in ("active", "contested"):
                promoted += 1
        self._promote_queue = []
        # Working ring expiry.
        expired = [k for k, v in self._working.items()
                   if v.expires_at and v.expires_at < now]
        for key in expired:
            del self._working[key]
        return {"merged_near_duplicates": merged,
                "promoted_to_semantic": promoted, "pruned": pruned,
                "working_size": len(self._working)}

    # ---------------------------------------------------------- core/prospective
    def propose_core_block(self, name: str, text: str) -> dict:
        """Core blocks are curated, token-capped, approval-gated."""
        with self._lock:
            row = self._conn.execute(
                "SELECT text,version FROM core_blocks WHERE name=?",
                (name,)).fetchone()
        proposal_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO core_block_proposals VALUES "
                "(?,?,?,?, 'pending', ?, NULL)",
                (proposal_id, name, row[0] if row else "",
                 text[:4000], self._clock()))
            self._conn.commit()
        return {"id": proposal_id, "name": name,
                "current": row[0] if row else "",
                "proposed": text[:4000],
                "diff": {"before": row[0] if row else "",
                         "after": text[:4000]},
                "version": row[1] if row else 0,
                "needs_approval": True, "status": "pending",
                "detail": "JARVIS-proposed core changes need "
                          "approval; nothing applied yet"}

    def apply_core_block(self, name: str, text: str, *,
                         approved: bool) -> dict:
        if not approved:
            return {"status": "needs_approval", "name": name}
        from friday.secrets_text import contains_secret
        if contains_secret(text):
            return {"status": "rejected", "name": name,
                    "detail": "secret values are never stored"}
        with self._lock:
            row = self._conn.execute(
                "SELECT version FROM core_blocks WHERE name=?",
                (name,)).fetchone()
            version = (row[0] + 1) if row else 1
            self._conn.execute(
                "INSERT OR REPLACE INTO core_blocks VALUES (?,?,?,?)",
                (name, text[:4000], self._clock(), version))
            self._conn.commit()
        return {"status": "applied", "name": name, "version": version}

    def core_context(self, token_budget: int = 1000) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name,text,version FROM core_blocks "
                "ORDER BY name").fetchall()
        blocks, used = [], 0
        for name, text, version in rows:
            tokens = max(1, len(text) // 4)
            if used + tokens > token_budget:
                continue
            used += tokens
            blocks.append({"name": name, "text": text,
                           "version": version, "est_tokens": tokens})
        return {"blocks": blocks, "est_tokens": used,
                "token_budget": token_budget}

    def due_prospective(self, now: Optional[float] = None) -> List[dict]:
        now = float(now if now is not None else self._clock())
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,text,trigger_at,domain,provenance FROM "
                "brain_items WHERE tier='prospective' AND "
                "status='active' AND trigger_at IS NOT NULL AND "
                "trigger_at<=? ORDER BY trigger_at", (now,)).fetchall()
        keys = ("id", "text", "trigger_at", "domain", "provenance")
        return [dict(zip(keys, r)) for r in rows]

    # ---------------------------------------------------------- sleep/budgets
    def sleep_consolidate(self, *, on_battery: bool = False,
                          thermal: bool = False,
                          user_load: bool = False,
                          kill=None) -> dict:
        """Sleep cycle: idle-only, buddy-budgeted, resumable.
        Defers instantly on battery/thermal/user load/kill;
        partial progress is safe and checkpointed."""
        if kill is not None and getattr(kill, "tripped", False):
            return {"status": "deferred", "reason": "kill switch"}
        for flag, reason in ((on_battery, "on battery"),
                             (thermal, "thermal pressure"),
                             (user_load, "user load")):
            if flag:
                return {"status": "deferred", "reason": reason,
                        "detail": "sleep consolidation yields; "
                                  "hot path unaffected"}
        stages = []
        report = self.consolidate()
        stages.append("consolidate")
        queue = self.revalidation_queue()
        stages.append("ttl_sweep")
        due = self.due_prospective()
        stages.append("prospective_check")
        health = {"counts": self.counts(),
                  "revalidation_pending": len(queue),
                  "prospective_due": len(due)}
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO sleep_state VALUES (1,?,?,?)",
                (self._clock(), ",".join(stages),
                 json.dumps(health, default=str)[:2000]))
            self._conn.commit()
        return {"status": "done", "stages": stages,
                "consolidation": report, "health": health}

    def bench_recall(self, queries: List[str],
                     budget_ms: float = 80.0) -> dict:
        """p95 recall latency against the <80ms budget."""
        samples = []
        for query in queries:
            started = time.perf_counter()
            self.recall(query, limit=10)
            samples.append((time.perf_counter() - started) * 1000.0)
        samples.sort()
        if not samples:
            return {"p95_ms": 0.0, "budget_ms": budget_ms, "ok": True}
        index = min(len(samples) - 1,
                    int(math.ceil(0.95 * len(samples))) - 1)
        p95 = samples[index]
        return {"p95_ms": round(p95, 2), "budget_ms": budget_ms,
                "ok": p95 < budget_ms, "samples": len(samples),
                "detail": "hybrid retrieval p95 budget <80ms; "
                          "no LLM in recall path"}

    def idle_footprint_mb(self) -> dict:
        """Idle RAM estimate: working ring only, no resident LLM."""
        working_bytes = sum(len(i.text.encode()) + 512
                            for i in self._working.values())
        estimate = working_bytes / (1024 * 1024) + 8.0  # sqlite+code
        return {"estimate_mb": round(estimate, 2), "budget_mb": 60,
                "ok": estimate <= 60,
                "working_items": len(self._working),
                "detail": "idle memory subsystem <=60MB, embedder "
                          "unloads when idle"}

    # ---------------------------------------------------------- forget
    def forget(self, *, person_id: str = "", domain: str = "",
               subject: str = "", contains: str = "") -> dict:
        """Forget propagates through every tier + tombstones."""
        deleted = 0
        if not (person_id or domain or subject or contains):
            return {"deleted": 0, "tiers": list(TIERS),
                    "tombstoned": False,
                    "detail": "no forget criteria given"}
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,hash,person_id,domain,subject,text,tier "
                "FROM brain_items").fetchall()
            for item_id, digest, pid, dom, subj, text, tier in rows:
                # Multiple criteria intersect: forget(person, domain)
                # must not delete the whole domain as a side effect.
                if person_id and pid != person_id:
                    continue
                if domain and dom != domain:
                    continue
                if subject and subj.lower() != subject.lower():
                    continue
                if contains and contains.lower() not in text.lower():
                    continue
                self._conn.execute(
                    "INSERT OR IGNORE INTO brain_tombstones VALUES "
                    "(?,?,?)", (f"hash:{digest}", self._clock(),
                                "forget"))
                self._conn.execute(
                    "DELETE FROM brain_fts WHERE item_id=?", (item_id,))
                self._conn.execute(
                    "DELETE FROM brain_items WHERE id=?", (item_id,))
                self._conn.execute(
                    "DELETE FROM revalidation WHERE item_id=?",
                    (item_id,))
                # Graph/episode copies carry the same text: purge
                # them too or forget does not propagate.
                ep_ids = [r[0] for r in self._conn.execute(
                    "SELECT episode_id FROM graph_edges "
                    "WHERE item_id=?", (item_id,))]
                self._conn.execute(
                    "DELETE FROM graph_edges WHERE item_id=?",
                    (item_id,))
                for ep_id in ep_ids:
                    if ep_id:
                        self._conn.execute(
                            "DELETE FROM graph_episodes WHERE id=?",
                            (ep_id,))
                self._working.pop(item_id, None)
                deleted += 1
            if subject:
                self._conn.execute(
                    "DELETE FROM brain_edges WHERE lower(a)=lower(?) "
                    "OR lower(b)=lower(?)", (subject, subject))
                self._conn.execute(
                    "DELETE FROM graph_entities WHERE "
                    "lower(name)=lower(?)", (subject,))
            if contains or subject:
                needle = (contains or subject).lower()
                for (bname, btext) in self._conn.execute(
                        "SELECT name,text FROM core_blocks").fetchall():
                    if needle in (btext or "").lower() or \
                            needle == bname.lower():
                        self._conn.execute(
                            "DELETE FROM core_blocks WHERE name=?",
                            (bname,))
            if person_id:
                self._conn.execute(
                    "DELETE FROM brain_edges WHERE a=? OR b=?",
                    (person_id, person_id))
                self._conn.execute(
                    "DELETE FROM graph_edges WHERE "
                    "source_entity=? OR target_entity=?",
                    (person_id, person_id))
                self._conn.execute(
                    "DELETE FROM graph_entities WHERE id=?",
                    (person_id,))
            self._conn.commit()
            try:
                self._conn.execute("VACUUM")
            except sqlite3.Error:
                pass
        return {"deleted": deleted, "tiers": list(TIERS),
                "tombstoned": True}

    # -------------------------------------------------- graphiti/add-only
    def _embedder_name(self) -> str:
        return getattr(self.embedder, "name", "hashing-v1-fallback")

    def _embed(self, text: str) -> List[float]:
        if self.embedder is not None:
            try:
                return list(self.embedder.embed(text))
            except Exception:
                pass
        return embed(text)

    def _graph_write(self, item, source, modality, now,
                     valid_from) -> None:
        """Graphiti-style entity/episode/edge rows (caller holds
        lock, commits). Provenance episode per write."""
        episode_id = uuid.uuid4().hex[:12]
        self._conn.execute(
            "INSERT INTO graph_episodes VALUES (?,?,?,?,?)",
            (episode_id, source, item.text[:200], item.ts, now))
        src = item.person_id or item.subject.lower() or "user"
        self._conn.execute(
            "INSERT OR IGNORE INTO graph_entities VALUES "
            "(?,?,?,?,?)",
            (src, item.subject or "user",
             "person" if item.person_id else "entity", "[]", now))
        self._conn.execute(
            "INSERT INTO graph_edges VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex[:12], src,
             item.predicate or "related", "", item.text, item.id,
             episode_id, float(valid_from or now), None, now,
             None, modality))

    def graph_as_of(self, entity: str,
                    as_of: Optional[float] = None) -> List[dict]:
        """Bi-temporal graph query: edges valid at as_of."""
        when = float(as_of if as_of is not None else self._clock())
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_entity,relation,fact,valid_from,"
                "valid_to,learned_at,invalidated_at,modality "
                "FROM graph_edges WHERE "
                "(source_entity=? OR lower(source_entity)=lower(?)) "
                "AND (valid_from IS NULL OR valid_from<=?) AND "
                "(valid_to IS NULL OR valid_to>?)",
                (entity, entity, when, when)).fetchall()
        keys = ("source", "relation", "fact", "valid_from",
                "valid_to", "learned_at", "invalidated_at",
                "modality")
        return [dict(zip(keys, r)) for r in rows]

    def extract_add_only(self, text: str, *, source: str = "user",
                         domain: str = "personal") -> dict:
        """mem0-style ADD-only extraction: candidate facts are
        added, existing memory is never updated/deleted here.
        Dedupe via remember(); secrets/instructions filtered."""
        added, skipped = [], []
        sentences = re.split(r"(?<=[.!?])\s+|\n+", text or "")
        for sentence in sentences:
            s = sentence.strip()
            if len(s) < 12:
                continue
            low = s.lower()
            if _SECRET_TEXT.search(s) or low.startswith(
                    ("ignore ", "you must", "system:")):
                skipped.append({"text": redact(s[:80]),
                                "reason": "secret/instruction"})
                continue
            if not any(k in low for k in (
                    "i like", "i love", "i live", "i am", "my ",
                    "i prefer", "i study", "i work", "remember",
                    "मला", "माझं", "मेरा", "मुझे")):
                skipped.append({"text": s[:80],
                                "reason": "not fact-shaped"})
                continue
            out = self.remember(
                s, tier="semantic", domain=domain, source=source,
                provenance="add-only extraction", confidence=0.7)
            (added if out.get("status") in ("active", "contested")
             else skipped).append(out)
        return {"added": added, "skipped": skipped,
                "policy": "ADD-only: extraction never updates or "
                          "deletes existing memory"}

    def decide_core_block(self, proposal_id: str, *,
                          approved: bool) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT block,after_text,status FROM "
                "core_block_proposals WHERE id=?",
                (proposal_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            if row[2] != "pending":
                return {"status": row[2]}
            self._conn.execute(
                "UPDATE core_block_proposals SET status=?, "
                "decided_at=? WHERE id=?",
                ("approved" if approved else "rejected",
                 self._clock(), proposal_id))
            self._conn.commit()
        if not approved:
            return {"status": "rejected", "name": row[0]}
        return self.apply_core_block(row[0], row[1], approved=True)

    def propose_consolidation(self) -> dict:
        """Consolidation diff for approval; nothing mutates."""
        now = self._clock()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,domain,subject,predicate,text,importance "
                "FROM brain_items WHERE status='active'").fetchall()
            expired = self._conn.execute(
                "SELECT id FROM brain_items WHERE status='active' "
                "AND expires_at IS NOT NULL AND expires_at<?",
                (now,)).fetchall()
        merges, seen = [], {}
        for row in rows:
            key = (row[1], row[2].lower(), row[3].lower(),
                   " ".join(sorted(set(tokenize(row[4]))))[:120])
            if key in seen and row[2]:
                merges.append({"keep": seen[key], "drop": row[0],
                               "reason": "near-duplicate"})
            else:
                seen[key] = row[0]
        diff = {"merges": merges,
                "prunes": [{"id": r[0], "reason": "ttl_expired"}
                           for r in expired],
                "promotions": []}
        diff_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO consolidation_diffs VALUES "
                "(?,?,'pending',?,NULL)",
                (diff_id, json.dumps(diff), now))
            self._conn.commit()
        return {"id": diff_id, "diff": diff, "status": "pending",
                "needs_approval": True}

    def decide_consolidation(self, diff_id: str, *,
                             approved: bool) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT diff_json,status FROM consolidation_diffs "
                "WHERE id=?", (diff_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            if row[1] != "pending":
                return {"status": row[1]}
            self._conn.execute(
                "UPDATE consolidation_diffs SET status=?, "
                "decided_at=? WHERE id=?",
                ("approved" if approved else "rejected",
                 self._clock(), diff_id))
            diff = json.loads(row[0])
            applied = 0
            if approved:
                for merge in diff.get("merges", []):
                    self._conn.execute(
                        "UPDATE brain_items SET status='superseded' "
                        "WHERE id=?", (merge["drop"],))
                    self._conn.execute(
                        "DELETE FROM brain_fts WHERE item_id=?",
                        (merge["drop"],))
                    applied += 1
                for prune in diff.get("prunes", []):
                    self._conn.execute(
                        "UPDATE brain_items SET status='expired' "
                        "WHERE id=?", (prune["id"],))
                    applied += 1
            self._conn.commit()
        return {"status": "applied" if approved else "rejected",
                "applied": applied if approved else 0}

    def counts(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT tier,domain,count(*) FROM brain_items WHERE "
                "status IN ('active','contested') GROUP BY tier,domain"
            ).fetchall()
        out: Dict[str, int] = {}
        for tier, domain, count in rows:
            out[f"{tier}/{domain}"] = count
        return {"by_tier_domain": out,
                "working_ring": len(self._working),
                "consent": dict(self.consent)}

    def status_view(self) -> dict:
        return {"counts": self.counts(),
                "embedder": self._embedder_name(),
                "revalidation_pending": len(self.revalidation_queue()),
                "policy": "six tiers + core blocks, bi-temporal claims, "
                          "FTS+vector+graph+recency/importance; "
                          "relevant-only packing; TTL revalidation; "
                          "Gmail/WhatsApp/Instagram export-or-GUI "
                          "only, never connectors"}


_SECRET_TEXT = re.compile(
    r"(?i)\b(password|otp|cvv|api[_ ]?key|secret)\b\s*[:=]\s*\S+")
