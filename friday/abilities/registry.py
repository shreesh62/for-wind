"""Capability registry: super-abilities without bloat.

Every ability registers name, plain promise, licence (code and
weights), size, toggle, isolation, golden test and install hint.
Nothing heavy imports at startup: availability is probed with
find_spec / which only, adapters import lazily on first use,
external tools are pinned user-installed binaries, and a missing
ability degrades honestly with the exact install step.
Source: research/super-abilities.md (20 Dec 2026).
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

# Licence-clean only: MIT/Apache/BSD/MPL code+weights, or external
# subprocess tools the user installs. Rejected traps are listed
# so the registry can explain a refusal, not silently omit.
REJECTED = {
    "n8n": "Sustainable Use licence, not OSI",
    "firecrawl": "AGPL embedding",
    "searxng": "AGPL embedding",
    "mineru": "custom terms + attribution",
    "marker": "OpenRAIL-M weights, revenue cap",
    "nllb": "CC-BY-NC weights",
    "flux-dev": "non-commercial weights",
    "groq": "owner decision: not a JARVIS provider",
}


@dataclass
class Ability:
    id: str
    name: str
    promise: str
    licence: str
    toggle: str
    kind: str                    # python | external | interface
    module: str = ""             # import name for python kind
    binary: str = ""             # executable for external kind
    pinned: str = ""             # version pin / install hint
    download_mb: Optional[int] = None
    isolation: str = "in-process lazy"
    golden_test: str = ""
    offline: bool = True
    priority: str = "P0"
    adapter: Optional[Callable[[], Any]] = field(
        default=None, repr=False)
    # Honest readiness (tough-b D4): extra modules that must also be
    # present, alternate module names that satisfy the ability, and
    # whether a builtin fallback can do real work before install.
    extra_modules: tuple = ()
    alt_modules: tuple = ()
    builtin_fallback: bool = False
    # Readiness verification: a binary/module merely existing is
    # "present, unverified", never "ready". expected_version is a
    # version prefix the probe output must contain; licence_args
    # (e.g. ffmpeg -L) output is checked for GPL build markers.
    expected_version: str = ""
    version_args: tuple = ("--version",)
    licence_args: tuple = ()

    @property
    def install_hint(self) -> str:
        pinned = self.pinned if isinstance(self.pinned, str) else ""
        hint = f"pip install {pinned}" if self.kind == "python" \
            else pinned
        size = self.download_mb
        if isinstance(size, int) and not isinstance(size, bool) \
                and 0 < size <= 100000:
            hint += f" (~{size} MB download)"
        return _redact_text(hint)[:500]

    def to_dict(self) -> dict:
        # Never echo malformed/secret-bearing fields verbatim
        # into status views, logs or model context.
        def _s(value, limit=500):
            return _redact_text(value)[:limit] \
                if isinstance(value, str) else ""
        out = {k: _s(getattr(self, k)) for k in (
            "id", "name", "promise", "licence", "toggle", "kind",
            "module", "binary", "pinned", "isolation",
            "golden_test", "priority")}
        size = self.download_mb
        out["download_mb"] = size if isinstance(size, int) \
            and not isinstance(size, bool) \
            and 0 <= size <= 100000 else None
        out["offline"] = self.offline is True
        out["builtin_fallback"] = self.builtin_fallback is True
        out["expected_version"] = _s(self.expected_version, 64)
        for field_name in ("extra_modules", "alt_modules"):
            value = getattr(self, field_name)
            out[field_name] = [
                _s(v, 128) for v in value[:16]] \
                if isinstance(value, (list, tuple)) else []
        out["install_hint"] = self.install_hint
        return out


def _redact_text(value: str) -> str:
    try:
        from friday.secrets_text import redact
        return redact(value[:2000])
    except Exception:
        return "[withheld]"


def _spec(module: str) -> bool:
    if not isinstance(module, str) or not module:
        return False
    try:
        return importlib.util.find_spec(module) is not None
    except Exception:
        return False


class AbilityRegistry:
    def __init__(self, profile: Any = None, *,
                 which: Callable[[str], Optional[str]] = shutil.which,
                 spec_probe: Callable[[str], bool] = _spec,
                 runner: Optional[Callable] = None,
                 version_probe: Optional[Callable] = None):
        self.profile = profile
        self._which = which
        self._spec = spec_probe
        self._runner = runner or self._default_runner
        self._version_probe = version_probe or self._dist_version
        self._probe_cache: Dict[tuple, tuple] = {}
        self.abilities: Dict[str, Ability] = {}
        for ability in default_abilities():
            self.register(ability)

    @staticmethod
    def _default_runner(argv):
        # Bounded streaming probe: a version command that
        # spews output must not balloon RAM before the timeout.
        try:
            from friday.exc_note import exc_note
        except Exception:
            exc_note = lambda e: type(e).__name__  # noqa: E731
        proc = None
        try:
            import threading
            proc = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace")
            chunks, total = [], [0]
            def _read():
                try:
                    assert proc.stdout is not None
                    while total[0] <= 65536:
                        chunk = proc.stdout.read(8192)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        total[0] += len(chunk)
                except Exception:
                    pass
            reader = threading.Thread(target=_read, daemon=True)
            reader.start()
            try:
                code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
                reader.join(timeout=1)
                return None, "".join(chunks)[:65536]
            reader.join(timeout=1)
            if total[0] > 65536:
                return None, "".join(chunks)[:65536]
            return code, "".join(chunks)[:65536]
        except Exception as exc:
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass
            return None, exc_note(exc)

    @staticmethod
    def _dist_version(distribution: str) -> str:
        try:
            from importlib import metadata
            return metadata.version(distribution)
        except metadata.PackageNotFoundError:
            return ""
        except Exception as exc:
            # Probe failure is unknown, not "not installed".
            return f"unknown:{type(exc).__name__}"

    def register(self, ability: Ability) -> None:
        if not isinstance(ability, Ability):
            raise TypeError("register expects an Ability")
        # Shape first: malformed fields (string "false" flags,
        # NaN size, string module tuples that iterate chars,
        # unknown kind) fail closed here, not in status/load.
        def _text(value, field_name, limit, allow_empty=False):
            if not isinstance(value, str) or len(value) > limit \
                    or any(ord(c) < 32 or ord(c) == 127
                           for c in value) \
                    or (not allow_empty and not value.strip()):
                raise ValueError(
                    f"ability {field_name} is malformed")
            return value.strip()
        for field_name, limit in (
                ("id", 128), ("name", 200), ("promise", 500),
                ("licence", 300), ("toggle", 128),
                ("kind", 32), ("module", 200), ("binary", 200),
                ("pinned", 500), ("isolation", 200),
                ("golden_test", 500), ("priority", 16),
                ("expected_version", 64)):
            setattr(ability, field_name, _text(
                getattr(ability, field_name), field_name, limit,
                allow_empty=field_name in (
                    "module", "binary", "pinned", "golden_test",
                    "expected_version")))
        if ability.kind not in ("python", "external", "interface"):
            raise ValueError(
                f"unknown ability kind {ability.kind!r}")
        if ability.kind == "python" and not ability.module:
            raise ValueError("python ability needs a module")
        if ability.kind == "external" and not ability.binary:
            raise ValueError("external ability needs a binary")
        for flag in ("offline", "builtin_fallback"):
            if not isinstance(getattr(ability, flag), bool):
                raise ValueError(f"ability {flag} must be a bool")
        size = ability.download_mb
        if size is not None and (isinstance(size, bool)
                                 or not isinstance(size, int)
                                 or not 0 <= size <= 100000):
            raise ValueError("ability download_mb is malformed")
        for field_name in ("extra_modules", "alt_modules",
                           "version_args", "licence_args"):
            value = getattr(ability, field_name)
            if not isinstance(value, (list, tuple)) \
                    or len(value) > 16 or any(
                        not isinstance(v, str) or not v
                        or len(v) > 200
                        or any(ord(c) < 32 or ord(c) == 127
                               for c in v) for v in value):
                raise ValueError(
                    f"ability {field_name} is malformed")
            setattr(ability, field_name, tuple(value))
        if ability.adapter is not None \
                and not callable(ability.adapter):
            raise ValueError("ability adapter must be callable")
        # Rejected check covers id, module (incl. submodules),
        # binary (incl. .exe/.bat spellings) and licence text.
        for claimed in (ability.id, ability.module,
                        ability.binary, ability.pinned,
                        *ability.extra_modules,
                        *ability.alt_modules):
            key = (claimed or "").strip().lower()
            # Basename, not first component: tools/groq.exe and
            # pkg.groq are the rejected thing under a path.
            base = key.replace("\\", "/").rsplit("/", 1)[-1]
            stem = base.split(".")[0]
            mod_tail = key.rsplit(".", 1)[-1]
            for suffix in (".exe", ".bat", ".cmd", ".ps1"):
                if stem.endswith(suffix):
                    stem = stem[:-len(suffix)]
            _tokens = {t for t in re.split(
                r"[^a-z0-9]+", key) if t}
            for candidate in (key, stem, base, mod_tail,
                              *_tokens):
                if candidate in REJECTED:
                    raise ValueError(
                        f"{ability.id} is licence/owner-rejected "
                        f"({claimed}): {REJECTED[candidate]}")
        # Normalise unicode evasions: fullwidth, combining
        # marks, zero-width/format chars and dash variants all
        # fold to the plain spelling ("G\u200bPL" is GPL).
        import unicodedata as _ud
        _folded = _ud.normalize(
            "NFKD", (ability.licence or "").lower())
        licence_low = "".join(
            c for c in _folded
            if _ud.category(c) not in ("Cf", "Mn"))
        licence_low = re.sub(
            r"[\u2010-\u2015\u2212_]", "-", licence_low)
        # Homoglyphs fold too: a Cyrillic/Greek lookalike in
        # "G\u0420L" is still GPL beside a plain MIT.
        _conf = {"\u0430": "a", "\u0435": "e", "\u043e": "o",
                 "\u0440": "p", "\u0441": "c", "\u0445": "x",
                 "\u0456": "i", "\u0458": "j", "\u04bb": "h",
                 "\u0455": "s", "\u0442": "t", "\u043c": "m",
                 "\u043d": "h", "\u043a": "k", "\u0432": "b",
                 "\u0261": "g", "\u03b1": "a", "\u03bf": "o",
                 "\u03c1": "p", "\u03b5": "e", "\u03b9": "i",
                 "\u03ba": "k", "\u03bd": "v", "\u03c4": "t",
                 "\u03c7": "x", "\u03bc": "u"}
        licence_low = "".join(
            _conf.get(c, c) for c in licence_low)
        # Negated clauses ("GPL builds never bundled",
        # "AGPL checkpoints rejected") describe what is NOT
        # shipped; judge the remaining clauses. A stray
        # "never mind" or a "but shipped" tail is not a
        # negation and cannot launder a GPL licence.
        def _negated(clause):
            if re.search(r"\bbut\b", clause):
                return False
            return bool(re.search(
                r"\b(never|not|no)\b[^;,.]*\b(bundled|"
                r"included|shipped|used|distributed|embedded|"
                r"downloaded)\b", clause)
                or re.search(
                    r"\b(rejected|excluded|refused)\b\s*$",
                    clause.strip()))
        _raw_clauses = re.split(r"[;,.]", licence_low)
        # A negation laundered by the next clause ("GPL never
        # bundled, shipped in release") affirms what it denied:
        # an affirming clause with no licence of its own right
        # after a negated licence clause voids the negation.
        for _i, _clause in enumerate(_raw_clauses[:-1]):
            _next = _raw_clauses[_i + 1]
            if _negated(_clause) and re.search(
                    r"\b(bundled|included|shipped|used|"
                    r"distributed|embedded|downloaded)\b",
                    _next) and not re.search(
                        r"(?<![a-z])(mit|apache|bsd|mpl|lgpl|"
                        r"isc|cc0|zlib|unlicense)(?![a-z])",
                        _next):
                raise ValueError(
                    f"{ability.id} licence {ability.licence!r} "
                    "is not licence-clean for JARVIS")
        _clauses = [c for c in _raw_clauses
                    if not _negated(c)]
        licence_clean = ";".join(_clauses)
        # Punctuation-spaced spellings ("G.P.L", "G P L",
        # "CC BY/NC", "CommonsClause") compact to the plain
        # marker; LGPL stays the one allowed gpl-bearing name.
        _compact = re.sub(r"[^a-z0-9]", "", licence_clean)
        if re.search(r"(?<!l)gpl", _compact) or any(
                marker in _compact for marker in (
                    "agpl", "sspl", "commonsclause",
                    "sourceavailable", "ccbync", "ccbysa",
                    "ccbynd", "serversidepublic")):
            raise ValueError(
                f"{ability.id} licence {ability.licence!r} is "
                "not licence-clean for JARVIS")
        _gpl = re.search(
            r"(?<![a-z])gpl(?:v|-|\s|\d|$)", licence_clean)
        if _gpl:
            raise ValueError(
                f"{ability.id} licence {ability.licence!r} is "
                "not licence-clean for JARVIS")
        if re.search(r"gnu (general|lesser general) public "
                     r"licen[cs]e", licence_clean) \
                and "lesser" not in licence_clean:
            raise ValueError(
                f"{ability.id} licence is not licence-clean")
        for marker in ("agpl", "affero", "sustainable use",
                       "openrail", "non-commercial",
                       "noncommercial", "non commercial",
                       "not for commercial", "no commercial use",
                       "flux-dev", "sspl", "business source",
                       "busl", "polyform", "elastic licence",
                       "elastic license", "proprietary",
                       "all rights reserved", "unknown licence",
                       "unknown license", "custom licence",
                       "custom license", "custom terms",
                       "see license", "see licence",
                       "server side public", "functional source",
                       "personal use only", "internal use only",
                       "academic use only", "research use only",
                       "for research only", "evaluation only",
                       "trial only", "do not redistribute",
                       "no redistribution",
                       "redistribution prohibited",
                       "redistribution forbidden",
                       "commercial licence required",
                       "commercial license required",
                       "shareware", "freeware"):
            if marker in licence_clean:
                raise ValueError(
                    f"{ability.id} licence {ability.licence!r} is "
                    "not licence-clean for JARVIS")
        for pattern in (r"cc[ -/]by[ -/](nc|sa|nd)\b",
                        r"commons[ -]clause",
                        r"source[ -]available",
                        r"(?<![a-z])(bsl|fsl)(?:-|\\s|\\d|$)",
                        # "MIT-like"/"almost MIT" names no licence.
                        r"(?<![a-z])(mit|apache|bsd|mpl|isc|zlib)"
                        r"[- ](like|style|inspired)\b",
                        r"\b(almost|nearly|similar to)\s+"
                        r"(mit|apache|bsd|mpl|isc|zlib)\b"):
            if re.search(pattern, licence_clean):
                raise ValueError(
                    f"{ability.id} licence {ability.licence!r} is "
                    "not licence-clean for JARVIS")
        # Unknown is not clean: the remaining text must name a
        # recognised licence-clean licence (MIT/Apache/BSD/MPL
        # class per the registry policy, plus LGPL/ISC/CC0/
        # Zlib/Unlicense/own code).
        if not re.search(
                r"(?<![a-z])(mit|apache|bsd|mpl|lgpl|isc|cc0|"
                r"zlib|unlicense|0bsd)(?![a-z])|own code",
                licence_clean):
            raise ValueError(
                f"{ability.id} licence {ability.licence!r} is "
                "not a recognised licence-clean licence")
        if any(existing.lower() == ability.id.lower()
               for existing in self.abilities):
            raise ValueError(
                f"duplicate ability registration refused: "
                f"{ability.id} already registered")
        if len(self.abilities) >= 500:
            raise ValueError("ability registry is full")
        self.abilities[ability.id] = ability

    def get(self, ability_id: str) -> Optional[Ability]:
        aliases = {"ocr": "rapidocr", "osv": "osv-scanner",
                   "indictrans": "indictrans2",
                   "documents": "markitdown", "data": "duckdb"}
        if not isinstance(ability_id, str):
            return None
        key = ability_id.strip().lower()
        wanted = aliases.get(key, key)
        # Registration refuses case-duplicates, so a
        # case-insensitive lookup is unambiguous: an ability
        # registered as "MyTool" must be gettable as such.
        for stored_id, ability in self.abilities.items():
            if stored_id.lower() == wanted:
                return ability
        return None

    def enabled(self, ability: Ability) -> bool:
        if self.profile is None:
            return True
        try:
            # Only an exact True enables: "false"/1/None from a
            # corrupt profile must never read as toggle-on.
            return self.profile.is_enabled(ability.toggle) is True
        except Exception:
            return False  # toggle state unknown: fail closed

    def status(self, ability_id: str) -> dict:
        ability = self.get(ability_id)
        if ability is None:
            key = ability_id.strip().lower() \
                if isinstance(ability_id, str) else ""
            if key in REJECTED:
                return {"id": key, "state": "rejected",
                        "detail": REJECTED[key]}
            return {"id": _redact_text(key)[:128], "state": "unknown",
                    "detail": "not in the capability registry"}
        ready = usable_now = False
        verified = False
        detected_version = ""
        next_step = ""
        enabled = self.enabled(ability)
        if not enabled:
            state, detail = "toggle_off", (
                f"{ability.toggle} toggle is off")
            next_step = f"turn the {ability.toggle} toggle on"
        elif ability.kind == "python":
            present = (self._spec_ok(ability.module) or any(
                self._spec_ok(m) for m in ability.alt_modules)) \
                and all(self._spec_ok(m)
                        for m in ability.extra_modules)
            if present:
                detected_version, verified = \
                    self._verify_python_version(ability)
                state = "ready" if verified else "present_unverified"
                ready = verified
                usable_now = verified or \
                    ability.builtin_fallback is True
                detail = (
                    f"module {ability.module} present (lazy), "
                    f"version {detected_version} verified against "
                    f"pin {ability.pinned}" if verified else
                    f"module {ability.module} present but version "
                    f"{detected_version or 'unknown'} does not match "
                    f"pin {ability.pinned}; present, unverified")
                next_step = "" if verified else ability.install_hint
            else:
                state = "not_installed"
                # No auto-install exists: never promise one (D4).
                usable_now = ability.builtin_fallback is True is True
                detail = (
                    f"not installed; JARVIS will not download it "
                    f"without your approval. To enable: "
                    f"{ability.install_hint}, then recheck")
                if ability.builtin_fallback:
                    detail += ("; a builtin fallback works now for "
                               "basic cases")
                next_step = ability.install_hint
        elif ability.kind == "external":
            try:
                path = self._which(ability.binary)
            except Exception:
                path = None
            if not isinstance(path, str) or not path.strip():
                path = None
            if path:
                detected_version, verified, why = \
                    self._verify_external(ability, path)
                state = "ready" if verified else "present_unverified"
                ready = verified
                usable_now = verified
                detail = (
                    f"{ability.binary} at {path}, version "
                    f"{detected_version} verified" if verified else
                    f"{ability.binary} at {path} but {why}; "
                    "present, unverified -- not ready")
                next_step = "" if verified else ability.install_hint
            else:
                state = "not_installed"
                usable_now = ability.builtin_fallback is True is True
                detail = (
                    f"not installed; JARVIS will not download it "
                    f"without your approval. To enable: "
                    f"{ability.install_hint}, then recheck")
                next_step = ability.install_hint
        else:  # interface: weights are opt-in, not downloaded
            state = "interface"
            usable_now = ability.builtin_fallback is True
            detail = (
                "interface only; model/weights are NOT downloaded "
                "and need an opt-in download with consent + hash "
                f"pin ({ability.install_hint})")
            if ability.builtin_fallback:
                detail += "; the builtin layer works now"
            next_step = ability.install_hint
        return {**ability.to_dict(), "state": state,
                "detail": _redact_text(detail)[:1000],
                "enabled": enabled,
                "ready": ready, "usable_now": usable_now,
                "verified": verified,
                "detected_version": _redact_text(detected_version)[:64],
                "next_step": next_step}

    def _spec_ok(self, module) -> bool:
        try:
            return self._spec(module) is True
        except Exception:
            return False

    def _verify_python_version(self, ability: Ability):
        pinned = ability.pinned if isinstance(
            ability.pinned, str) else ""
        pins = re.findall(
            r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.!+-]+)", pinned)
        if not pins:
            return "", False
        # Every pin must verify: office-write pins docx AND
        # openpyxl, and checking only the first called a wrong
        # openpyxl "ready".
        detected_first = ""
        for distribution, want in pins[:16]:
            try:
                detected = self._version_probe(distribution)
            except Exception:
                return detected_first, False
            if not isinstance(detected, str):
                return detected_first, False
            detected = detected.strip()[:64]
            if not detected_first:
                detected_first = detected
            if detected != want:
                return detected_first, False
        if len(pins) > 16:
            return detected_first, False
        return detected_first, True

    def _probe(self, argv):
        # Full argv in the key: truncating made distinct long
        # paths collide and inherit another binary's verdict.
        key = tuple(str(a) for a in argv)
        if key not in self._probe_cache:
            try:
                result = self._runner(list(argv))
                code, out = result
            except Exception as exc:
                from friday.exc_note import exc_note
                code, out = None, exc_note(exc)
            if isinstance(code, bool) or not isinstance(code, int):
                code = None
            if not isinstance(out, str):
                out = ""
            if len(out) > 65536:
                # A GPL/version marker past the cap must not be
                # silently dropped into a verified verdict.
                code = None
            if len(self._probe_cache) >= 64:
                self._probe_cache.pop(
                    next(iter(self._probe_cache)), None)
            self._probe_cache[key] = (code, out[:65536])
        return self._probe_cache[key]

    def _verify_external(self, ability: Ability, path: str):
        """(version, verified, why_not). A same-named binary on
        PATH is not enough: version must match the expected pin
        prefix and a licence probe (FFmpeg -L) must not show a
        GPL build."""
        code, out = self._probe([path, *ability.version_args])
        version_match = re.search(r"\d+\.\d+(?:\.\d+)?", out or "")
        detected = version_match.group(0) if version_match else ""
        if code != 0:
            # A failed/timed-out probe that happens to print a
            # version-looking string is not verification.
            return detected, False, (
                "its version probe failed or timed out, so its "
                "version/licence cannot be verified")
        if ability.licence_args:
            lcode, licence_out = self._probe(
                [path, *ability.licence_args])
            if lcode != 0:
                return detected, False, (
                    "its licence probe failed or timed out, so "
                    "its build cannot be verified")
            combined = (out or "") + (licence_out or "")
            if "--enable-gpl" in combined.lower() \
                    or "--enable-nonfree" in combined.lower() \
                    or re.search(
                        r"\bgpl(?:v|-|\s)?[123]\b|"
                        r"gnu general public license",
                        (licence_out or "").lower()):
                return detected, False, (
                    "it is a GPL build (licence probe); GPL builds "
                    "are never bundled and do not count as ready")
        if not ability.expected_version:
            return detected, False, (
                "no version pin is recorded for it yet, so its "
                "version/licence cannot be verified")
        expected = ability.expected_version \
            if isinstance(ability.expected_version, str) else ""
        if not expected or not (
                detected == expected.rstrip(".")
                or detected.startswith(
                    expected if expected.endswith(".")
                    else expected + ".")):
            return detected, False, (
                f"version {detected or 'unknown'} does not match "
                f"expected {expected}*")
        return detected, True, ""

    def status_view(self) -> dict:
        return {"abilities": [self.status(aid)
                              for aid in self.abilities],
                "rejected": dict(REJECTED)}

    def load(self, ability_id: str):
        """Lazy-load an adapter; honest error when absent/off."""
        ability = self.get(ability_id)
        if ability is None:
            key = ability_id.strip().lower() \
                if isinstance(ability_id, str) else ""
            if key in REJECTED:
                raise PermissionError(
                    f"{key} is licence/owner-rejected: "
                    f"{REJECTED[key]}")
            raise KeyError(f"unknown ability {_redact_text(key)[:128]!r}")
        status = self.status(ability_id)
        if status["state"] == "toggle_off":
            raise PermissionError(status["detail"])
        if status["state"] == "interface" and \
                ability.builtin_fallback is not True:
            from friday.abilities.adapters import AbilityUnavailable
            raise AbilityUnavailable(
                f"{ability.name} is interface-only; weights are not "
                f"downloaded. To enable: {ability.install_hint}")
        if status["state"] == "present_unverified" and \
                ability.builtin_fallback is not True:
            from friday.abilities.adapters import AbilityUnavailable
            raise AbilityUnavailable(
                f"{ability.name} is present but unverified: "
                f"{status['detail']}. To enable: "
                f"{ability.install_hint}")
        if status["state"] == "not_installed" and \
                ability.builtin_fallback is not True:
            from friday.abilities.adapters import AbilityUnavailable
            raise AbilityUnavailable(
                f"{ability.name} is not installed and JARVIS will "
                f"not download it without your approval. To enable: "
                f"{ability.install_hint}, then recheck")
        if ability.adapter is None:
            raise RuntimeError(
                f"{ability_id} has no adapter wired yet")
        return ability.adapter()


def default_abilities() -> List[Ability]:
    from friday.abilities import adapters
    return [
        Ability(
            "markitdown", "MarkItDown documents",
            "PDF/Office/HTML/ZIP to Markdown, fast path",
            "MIT", "files", "python", module="markitdown",
            pinned="markitdown==0.1.10", download_mb=20,
            golden_test="offer letter + mark sheet extraction",
            adapter=adapters.documents, builtin_fallback=True),
        Ability(
            "docling", "Docling layout documents",
            "Layout/tables/reading-order with positions",
            "MIT code; per-model licence verified at download",
            "files", "python", module="docling",
            pinned="docling==2.158.0", download_mb=800,
            isolation="sidecar, first-use download",
            golden_test="table-heavy paper vs hand-checked cells",
            adapter=adapters.docling_documents),
        Ability(
            "office-write", "Office write (docx/xlsx)",
            "Create/edit Word and Excel offline",
            "MIT", "files", "python", module="docx",
            pinned="python-docx==1.1.2 openpyxl==3.1.5",
            golden_test="write then re-read values",
            adapter=adapters.office_write,
            extra_modules=("openpyxl",)),
        Ability(
            "rapidocr", "RapidOCR",
            "Offline OCR (ONNX CPU), Devanagari golden-gated",
            "Apache-2.0 code+models", "files", "python",
            module="rapidocr", pinned="rapidocr==3.10.0",
            download_mb=60,
            golden_test="Devanagari/Roman/receipt digit accuracy",
            adapter=adapters.ocr,
            alt_modules=("rapidocr_onnxruntime",)),
        Ability(
            "image-understanding", "Image understanding",
            "Vision when a caller supplies it, honest OCR "
            "fallback, never guessed image text",
            "own code + free models", "files", "interface",
            pinned="built-in",
            golden_test="image fixture + OCR fallback honesty",
            adapter=adapters.image_understanding,
            builtin_fallback=True),
        Ability(
            "trafilatura", "Trafilatura reader",
            "Clean article text + metadata from a page",
            "Apache-2.0", "browser", "python",
            module="trafilatura", pinned="trafilatura==2.4.0",
            download_mb=5,
            golden_test="article fixture main-text extraction",
            adapter=adapters.web_reader, builtin_fallback=True),
        Ability(
            "duckdb", "DuckDB analysis",
            "SQL over CSV/Parquet/Excel/JSON in-process",
            "MIT", "coding", "python", module="duckdb",
            pinned="duckdb==2.0.1", download_mb=30,
            golden_test="known-answer CSV aggregate",
            adapter=adapters.data_analysis, builtin_fallback=True),
        Ability(
            "polars", "Polars analysis",
            "Lazy/streaming DataFrames, out-of-core",
            "MIT", "coding", "python", module="polars",
            pinned="polars==2.2.0", download_mb=40,
            golden_test="known-answer CSV aggregate",
            adapter=adapters.polars_analysis),
        Ability(
            "gitleaks", "Gitleaks secret scan",
            "Secret scanning for repos/self-repair",
            "MIT (external binary)", "coding", "external",
            binary="gitleaks",
            pinned="gitleaks v8 pinned release (hash-verify at "
                   "install; binary version-checked)",
            expected_version="8.",
            isolation="pinned external subprocess",
            golden_test="seeded fake secret is caught",
            adapter=lambda: adapters.security_scanner("gitleaks")),
        Ability(
            "osv-scanner", "OSV-Scanner",
            "Lockfile vulnerability + licence scan",
            "Apache-2.0 (external binary)", "coding", "external",
            binary="osv-scanner",
            pinned="osv-scanner pinned release (pin + hash-verify "
                   "at install; until then present-unverified)",
            isolation="pinned external subprocess",
            golden_test="known-vuln lockfile is caught",
            adapter=lambda: adapters.security_scanner(
                "osv-scanner")),
        Ability(
            "trivy", "Trivy scan",
            "Deps/IaC/secrets/SBOM scan",
            "Apache-2.0 (external binary)", "coding", "external",
            binary="trivy",
            pinned="trivy pinned release, signature-verify at "
                   "install; never curl|sh latest",
            isolation="pinned external subprocess",
            golden_test="seeded secret + vuln lockfile caught",
            adapter=lambda: adapters.security_scanner("trivy")),
        Ability(
            "omniparser", "OmniParser grounding fallback",
            "Set-of-Mark UI grounding when UIA/DOM fail",
            "MIT weights v3 only; AGPL checkpoints rejected",
            "system_control", "interface",
            pinned="icon_detect_v3 MIT weights, hash-pinned",
            download_mb=400, isolation="optional sidecar",
            golden_test="labelled screenshot element recall",
            priority="P1", adapter=adapters.grounding),
        Ability(
            "indictrans2", "IndicTrans2 translation",
            "Hindi/Marathi formal translation, distilled tier",
            "MIT models+code", "messaging", "interface",
            pinned="ai4bharat/indictrans2 distilled 211M, "
                   "hash-pinned opt-in pack",
            download_mb=850, isolation="opt-in model pack",
            golden_test="50 Hinglish/Hindi lines judged",
            priority="P1", adapter=adapters.translation),
        Ability(
            "hinglish", "Hinglish layer",
            "Roman Hinglish detect/transliterate, register kept",
            "own code + free models", "messaging", "interface",
            pinned="built-in", golden_test="Hinglish command set",
            adapter=adapters.translation, builtin_fallback=True),
        Ability(
            "ffmpeg", "FFmpeg media",
            "Cut/convert/caption/loudness, external binary",
            "LGPL core; GPL builds never bundled, build checked",
            "files", "external", binary="ffmpeg",
            pinned="user-installed via winget; ffmpeg -L checked",
            version_args=("-version",), licence_args=("-L",),
            isolation="external subprocess",
            golden_test="probe + licence check + caption sync",
            adapter=adapters.media),
    ]
