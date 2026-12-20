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
        if self.kind == "python":
            hint = f"pip install {self.pinned}"
        elif self.kind == "external":
            hint = self.pinned
        else:
            hint = self.pinned
        if self.download_mb:
            hint += f" (~{self.download_mb} MB download)"
        return hint

    def to_dict(self) -> dict:
        out = {k: getattr(self, k) for k in (
            "id", "name", "promise", "licence", "toggle", "kind",
            "module", "binary", "pinned", "download_mb",
            "isolation", "golden_test", "offline", "priority",
            "builtin_fallback")}
        out["expected_version"] = self.expected_version
        out["extra_modules"] = list(self.extra_modules)
        out["alt_modules"] = list(self.alt_modules)
        out["install_hint"] = self.install_hint
        return out


def _spec(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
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
        try:
            proc = subprocess.run(argv, capture_output=True,
                                  text=True, timeout=5)
            return proc.returncode, (proc.stdout or "") + \
                (proc.stderr or "")
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"

    @staticmethod
    def _dist_version(distribution: str) -> str:
        try:
            from importlib import metadata
            return metadata.version(distribution)
        except Exception:
            return ""

    def register(self, ability: Ability) -> None:
        # Rejected check covers id, module, binary and licence
        # text, not only the id a registrant chose to claim.
        for claimed in (ability.id, ability.module, ability.binary):
            key = (claimed or "").strip().lower()
            if key in REJECTED:
                raise ValueError(
                    f"{ability.id} is licence/owner-rejected "
                    f"({claimed}): {REJECTED[key]}")
        licence_low = (ability.licence or "").lower()
        for marker in ("agpl", "sustainable use", "openrail",
                       "cc-by-nc", "non-commercial", "flux-dev"):
            if marker in licence_low and \
                    "rejected" not in licence_low:
                raise ValueError(
                    f"{ability.id} licence {ability.licence!r} is "
                    "not licence-clean for JARVIS")
        if ability.id in self.abilities:
            raise ValueError(
                f"duplicate ability registration refused: "
                f"{ability.id} already registered")
        self.abilities[ability.id] = ability

    def get(self, ability_id: str) -> Optional[Ability]:
        aliases = {"ocr": "rapidocr", "osv": "osv-scanner",
                   "indictrans": "indictrans2",
                   "documents": "markitdown", "data": "duckdb"}
        key = (ability_id or "").strip().lower()
        return self.abilities.get(aliases.get(key, key))

    def enabled(self, ability: Ability) -> bool:
        if self.profile is None:
            return True
        try:
            return bool(self.profile.is_enabled(ability.toggle))
        except Exception:
            return False  # toggle state unknown: fail closed

    def status(self, ability_id: str) -> dict:
        ability = self.get(ability_id)
        if ability is None:
            if (ability_id or "").lower() in REJECTED:
                return {"id": ability_id, "state": "rejected",
                        "detail": REJECTED[ability_id.lower()]}
            return {"id": ability_id, "state": "unknown",
                    "detail": "not in the capability registry"}
        ready = usable_now = False
        verified = False
        detected_version = ""
        next_step = ""
        if not self.enabled(ability):
            state, detail = "toggle_off", (
                f"{ability.toggle} toggle is off")
            next_step = f"turn the {ability.toggle} toggle on"
        elif ability.kind == "python":
            present = (self._spec(ability.module) or any(
                self._spec(m) for m in ability.alt_modules)) and all(
                self._spec(m) for m in ability.extra_modules)
            if present:
                detected_version, verified = \
                    self._verify_python_version(ability)
                state = "ready" if verified else "present_unverified"
                ready = verified
                usable_now = True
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
                usable_now = ability.builtin_fallback
                detail = (
                    f"not installed; JARVIS will not download it "
                    f"without your approval. To enable: "
                    f"{ability.install_hint}, then recheck")
                if ability.builtin_fallback:
                    detail += ("; a builtin fallback works now for "
                               "basic cases")
                next_step = ability.install_hint
        elif ability.kind == "external":
            path = self._which(ability.binary)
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
                usable_now = ability.builtin_fallback
                detail = (
                    f"not installed; JARVIS will not download it "
                    f"without your approval. To enable: "
                    f"{ability.install_hint}, then recheck")
                next_step = ability.install_hint
        else:  # interface: weights are opt-in, not downloaded
            state = "interface"
            usable_now = ability.builtin_fallback
            detail = (
                "interface only; model/weights are NOT downloaded "
                "and need an opt-in download with consent + hash "
                f"pin ({ability.install_hint})")
            if ability.builtin_fallback:
                detail += "; the builtin layer works now"
            next_step = ability.install_hint
        return {**ability.to_dict(), "state": state,
                "detail": detail, "enabled": self.enabled(ability),
                "ready": ready, "usable_now": usable_now,
                "verified": verified,
                "detected_version": detected_version,
                "next_step": next_step}

    def _verify_python_version(self, ability: Ability):
        match = re.search(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.!+-]+)",
                          ability.pinned or "")
        if not match:
            return "", False
        distribution, want = match.group(1), match.group(2)
        detected = self._version_probe(distribution) or ""
        return detected, detected == want

    def _probe(self, argv):
        key = tuple(argv)
        if key not in self._probe_cache:
            self._probe_cache[key] = self._runner(list(argv))
        return self._probe_cache[key]

    def _verify_external(self, ability: Ability, path: str):
        """(version, verified, why_not). A same-named binary on
        PATH is not enough: version must match the expected pin
        prefix and a licence probe (FFmpeg -L) must not show a
        GPL build."""
        _code, out = self._probe([path, *ability.version_args])
        version_match = re.search(r"\d+\.\d+(?:\.\d+)?", out or "")
        detected = version_match.group(0) if version_match else ""
        if ability.licence_args:
            _lcode, licence_out = self._probe(
                [path, *ability.licence_args])
            combined = (out or "") + (licence_out or "")
            if "--enable-gpl" in combined or \
                    re.search(r"\bGPLv?[23]\b", licence_out or ""):
                return detected, False, (
                    "it is a GPL build (licence probe); GPL builds "
                    "are never bundled and do not count as ready")
        if not ability.expected_version:
            return detected, False, (
                "no version pin is recorded for it yet, so its "
                "version/licence cannot be verified")
        if not detected.startswith(ability.expected_version):
            return detected, False, (
                f"version {detected or 'unknown'} does not match "
                f"expected {ability.expected_version}*")
        return detected, True, ""

    def status_view(self) -> dict:
        return {"abilities": [self.status(aid)
                              for aid in self.abilities],
                "rejected": REJECTED}

    def load(self, ability_id: str):
        """Lazy-load an adapter; honest error when absent/off."""
        ability = self.get(ability_id)
        if ability is None:
            if (ability_id or "").lower() in REJECTED:
                raise PermissionError(
                    f"{ability_id} is licence/owner-rejected: "
                    f"{REJECTED[ability_id.lower()]}")
            raise KeyError(f"unknown ability {ability_id!r}")
        status = self.status(ability_id)
        if status["state"] == "toggle_off":
            raise PermissionError(status["detail"])
        if status["state"] == "interface" and \
                not ability.builtin_fallback:
            from friday.abilities.adapters import AbilityUnavailable
            raise AbilityUnavailable(
                f"{ability.name} is interface-only; weights are not "
                f"downloaded. To enable: {ability.install_hint}")
        if status["state"] == "present_unverified" and \
                ability.kind == "external":
            from friday.abilities.adapters import AbilityUnavailable
            raise AbilityUnavailable(
                f"{ability.name} is present but unverified: "
                f"{status['detail']}. To enable: "
                f"{ability.install_hint}")
        if status["state"] == "not_installed" and \
                not ability.builtin_fallback:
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
