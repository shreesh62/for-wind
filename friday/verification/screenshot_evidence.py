"""Screenshot evidence — visual proof + stuck-state detection.

Two jobs:
1. Capture real screenshots to disk so the operator has VISUAL evidence of
   what actually happened (not just text claims). Saved under the FRIDAY
   evidence directory with timestamped names.
2. Detect "stuck" states the Truth Report surfaced — most importantly a
   CAPTCHA / "unusual traffic" / verification wall that traps the operator
   in a loop (it kept opening Google captcha tabs and never advanced).

A captcha/verification page is NOT progress. The operator must treat it as a
blocked state, stop re-trying the same path, and surface it honestly rather
than spawning more tabs.
"""

from __future__ import annotations

import hashlib
import logging

from friday.verdict import is_finite as _is_finite

import os
import re
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


# Signals that a page is a verification/captcha/block wall, not real
# content. Challenge-shaped PHRASES only: bare "captcha"/"cloudflare"
# substrings false-positive on articles/docs ABOUT those things, which
# then trap the operator in a human-lane pause on real content. A bare
# marker word still counts when the whole visible text is tiny (a real
# wall page has almost no other text), and an exact challenge URL
# path segment counts on its own.
_BLOCK_SIGNALS = (
    "unusual traffic",
    "verify you are human",
    "verify you're human",
    "are you a robot",
    "i'm not a robot",
    "i am not a robot",
    "checking your browser",
    "detected unusual",
    "complete the security check",
    "complete the captcha",
    "complete the recaptcha",
    "solve the captcha",
    "captcha verification",
    "verification required",
    "security check required",
    "verify it's you",
    "confirm you're not a robot",
    "automated queries",
)
_BLOCK_BARE_MARKERS = ("captcha", "recaptcha", "hcaptcha")
_BLOCK_URL_SEGMENTS = frozenset(
    {"captcha", "recaptcha", "hcaptcha", "challenge", "verify",
     "verification", "security-check", "bot-check"})
_BLOCK_SHORT_TEXT_MAX = 60


_MARKER = ".jarvis-evidence"


def _designated_evidence_dir() -> Path:
    base = os.environ.get("FRIDAY_EVIDENCE_DIR")
    if base:
        return Path(base)
    return Path.home() / ".friday" / "evidence"


def _claim_evidence_dir(d: Path) -> None:
    """Mark a designated evidence dir as JARVIS-owned so the
    retention sweep can tell it from a user folder."""
    try:
        fd = os.open(d / _MARKER,
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return  # already claimed
    except OSError as exc:
        logger.warning("evidence dir claim failed (%s); "
                       "retention will skip it",
                       type(exc).__name__)
        return
    try:
        os.write(fd, b"jarvis evidence\n")
    except OSError as exc:
        logger.warning("evidence marker write failed (%s)",
                       type(exc).__name__)
    finally:
        os.close(fd)


def _evidence_dir() -> Path:
    """Directory where screenshot evidence is stored."""
    d = _designated_evidence_dir()
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)   # screenshots are personal data
    except OSError as exc:
        logger.warning("evidence dir chmod failed (%s); "
                       "screenshots may be exposed",
                       type(exc).__name__)
    _claim_evidence_dir(d)
    return d


# ------------------------------------------------------------ retention
# Evidence screenshots are personal data and were kept
# forever.  The sweep is bounded and ownership-scoped: it
# only ever deletes regular, non-symlink files directly in
# a JARVIS-designated/claimed evidence dir whose names match
# the evidence naming scheme, plus stale JARVIS-named temp
# captures.  User files, subdirectories and symlinks are
# never touched.  Config (env): JARVIS_EVIDENCE_RETENTION=0
# disables; JARVIS_EVIDENCE_MAX_AGE_DAYS (default 30) and
# JARVIS_EVIDENCE_MAX_FILES (default 500) cap the evidence
# dir; JARVIS_TEMP_CAPTURE_MAX_AGE_HOURS (default 24) caps
# temp captures.  Invalid/non-positive values fall back to
# the safe defaults rather than deleting aggressively.
_EVIDENCE_NAME = re.compile(
    r"^\d{10,}_(?:[0-9a-f]{16}_)?[A-Za-z0-9_-]{1,40}\.png$")
_TEMP_CAPTURE_NAME = re.compile(
    r"^jarvis-(?:browser|desktop|vision|capture)-"
    r"[A-Za-z0-9_-]+\.png$")
_MAX_DELETE_PER_SWEEP = 1000


def retention_enabled(environ=None) -> bool:
    env = os.environ if environ is None else environ
    if not hasattr(env, "get"):
        return True
    value = str(env.get("JARVIS_EVIDENCE_RETENTION", "")
                ).strip().lower()
    # Unknown values keep retention on (bounded store); only an
    # explicit off disables it.
    return value not in ("0", "off", "false", "no")


def _env_positive(env, key, default, cast, maximum=None):
    raw = env.get(key, "")
    if isinstance(raw, bool):
        return default
    try:
        value = cast(raw.strip() if isinstance(raw, str) else raw)
    except (TypeError, ValueError, OverflowError):
        return default
    # inf passes "> 0" and later crashes int() / disables
    # the cap entirely; corrupt config falls back or clamps.
    if value != value or value in (float("inf"), float("-inf")):
        return default
    if value <= 0:
        return default
    return min(value, maximum) if maximum is not None else value


def _sweep(directory, name_re, *, cutoff, max_files,
           dry_run, owned, skipped_reason="", protect=None):
    # Only a real True is owned; only a real False deletes.
    owned = owned is True
    dry_run = dry_run is not False
    report = {"dir": str(directory)[:500], "owned": owned,
              "dry_run": dry_run, "scanned": 0,
              "matched": 0, "deleted": 0, "would_delete": 0,
              "kept": 0, "remaining": 0, "errors": 0,
              "skipped_reason": skipped_reason}
    if not owned:
        return report
    matched = []
    try:
        entries = list(os.scandir(directory))[:20000]
    except OSError:
        report["errors"] += 1
        report["skipped_reason"] = "unreadable"
        return report
    for entry in entries:
        report["scanned"] += 1
        if not name_re.match(entry.name):
            continue
        try:
            if entry.is_symlink() or \
                    not entry.is_file(follow_symlinks=False):
                continue
            matched.append((entry.stat(
                follow_symlinks=False).st_mtime, entry.name,
                entry.path))
        except OSError:
            report["errors"] += 1
    report["matched"] = len(matched)
    matched.sort(reverse=True)   # newest first
    protected = str(protect) if protect else ""
    doomed = [m for rank, m in enumerate(matched)
              if m[2] != protected and (m[0] < cutoff
              or (max_files is not None and rank >= max_files))]
    report["kept"] = len(matched) - len(doomed)
    report["would_delete"] = len(doomed)
    if dry_run:
        return report
    for _mtime, _name, path in doomed[:_MAX_DELETE_PER_SWEEP]:
        try:
            os.unlink(path)
            report["deleted"] += 1
        except OSError:
            report["errors"] += 1
    report["remaining"] = len(doomed) - report["deleted"]
    return report


def sweep_evidence(directory=None, *, max_age_days=None,
                   max_files=None, dry_run=False, now=None,
                   environ=None, protect=None) -> dict:
    """Age+count retention for the evidence dir.  An explicit
    directory is swept only when JARVIS-owned (claimed marker
    or the designated evidence dir); anything else is
    reported skipped and left completely alone."""
    env = os.environ if environ is None else environ
    if max_age_days is None:
        max_age_days = _env_positive(
            env, "JARVIS_EVIDENCE_MAX_AGE_DAYS", 30.0, float,
            maximum=3650.0)
    else:
        max_age_days = _env_positive(
            {"v": max_age_days}, "v", 30.0, float, maximum=3650.0)
    if max_files is None:
        max_files = _env_positive(
            env, "JARVIS_EVIDENCE_MAX_FILES", 500, int,
            maximum=100000)
    else:
        max_files = _env_positive(
            {"v": max_files}, "v", 500, int, maximum=100000)
    designated = _designated_evidence_dir()
    if directory is None:
        directory = _evidence_dir() if not dry_run else designated
        owned = True
    else:
        directory = Path(directory)
        try:
            owned = (directory / _MARKER).is_file() or \
                directory.resolve() == designated.resolve()
        except OSError:
            owned = False
        if owned and not dry_run:
            _claim_evidence_dir(directory)
    stamp = now if isinstance(now, (int, float)) and not isinstance(
        now, bool) and _is_finite(now) and 0 < now <= 253402300800 \
        else time.time()
    return _sweep(
        directory, _EVIDENCE_NAME,
        cutoff=stamp - float(max_age_days) * 86400,
        max_files=max(1, int(max_files)), dry_run=dry_run,
        owned=owned, protect=protect,
        skipped_reason="" if owned else "not_jarvis_owned")


def sweep_stale_temp_captures(directory=None, *,
                              max_age_hours=None,
                              dry_run=False, now=None,
                              environ=None) -> dict:
    """Delete JARVIS-named temp captures older than the cap
    (crash orphans).  Name-scoped only: no other temp file,
    however old, is ever touched."""
    env = os.environ if environ is None else environ
    if max_age_hours is None:
        max_age_hours = _env_positive(
            env, "JARVIS_TEMP_CAPTURE_MAX_AGE_HOURS", 24.0, float,
            maximum=87600.0)
    else:
        max_age_hours = _env_positive(
            {"v": max_age_hours}, "v", 24.0, float,
            maximum=87600.0)
    if directory is None:
        directory = Path(env.get("JARVIS_TEMP_CAPTURE_DIR")
                         or tempfile.gettempdir())
    stamp = now if isinstance(now, (int, float)) and not isinstance(
        now, bool) and _is_finite(now) and 0 < now <= 253402300800 \
        else time.time()
    return _sweep(
        Path(directory), _TEMP_CAPTURE_NAME,
        cutoff=stamp - float(max_age_hours) * 3600,
        max_files=None, dry_run=dry_run, owned=True)


# Retention used to scan the evidence dir AND the whole temp
# dir on every capture (measured ~3.8ms p50 with 500 evidence
# + 5,000 temp entries, worse on a cluttered Windows temp).
# Sweeps are throttled per directory: evidence every 10s,
# stale temp captures (24h age cap) every 300s. A new
# directory always sweeps immediately.
_RETENTION_LAST: dict = {}
_RETENTION_LOCK = threading.Lock()


def _retention_due(key: str, interval_s: float) -> bool:
    now = time.monotonic()
    with _RETENTION_LOCK:
        last = _RETENTION_LAST.get(key)
        if last is not None and now - last < interval_s:
            return False
        _RETENTION_LAST[key] = now
        while len(_RETENTION_LAST) > 128:
            _RETENTION_LAST.pop(next(iter(_RETENTION_LAST)))
        return True


def _run_retention_quietly(protect=None) -> None:
    if not retention_enabled():
        return
    if _retention_due(
            "evidence:" + str(_designated_evidence_dir()), 10.0):
        try:
            sweep_evidence(protect=protect)
        except Exception as exc:  # noqa: BLE001
            # Retention never fails a capture, but a silently
            # growing personal-screenshot store is recorded.
            logger.warning("evidence retention failed: %s",
                           type(exc).__name__)
    temp_dir = os.environ.get("JARVIS_TEMP_CAPTURE_DIR") \
        or tempfile.gettempdir()
    if _retention_due("temp:" + str(temp_dir), 300.0):
        try:
            sweep_stale_temp_captures()
        except Exception as exc:  # noqa: BLE001
            logger.warning("temp capture retention failed: %s",
                           type(exc).__name__)


@dataclass
class ScreenshotResult:
    """Outcome of a screenshot capture."""

    path: str = ""
    size: int = 0
    captured: bool = False
    label: str = ""
    sha256: str = ""
    captured_at: float = 0.0
    # Byte-identical to an earlier, differently-labelled
    # capture: a stale surface / reused frame, not evidence
    # of the current moment however non-blank it is.
    stale_duplicate: bool = False
    error: str = ""
    # What was actually captured: "full_screen",
    # "monitor:<n>", "region:x,y,w,h" or "browser_page".
    # Evidence must never claim a narrower scope than taken.
    scope: str = "full_screen"

    @property
    def is_real(self) -> bool:
        # A capture whose hash could not be read is unverified
        # evidence, however non-empty the file looks.
        return self.captured is True and isinstance(self.size, int) \
            and not isinstance(self.size, bool) \
            and 0 < self.size <= 50_000_000 \
            and isinstance(self.path, str) and bool(self.path) \
            and not (isinstance(self.error, str) and self.error) \
            and isinstance(self.captured_at, (int, float)) \
            and not isinstance(self.captured_at, bool) \
            and _is_finite(self.captured_at) and self.captured_at > 0 \
            and isinstance(self.sha256, str) \
            and len(self.sha256) == 64 \
            and all(c in "0123456789abcdef" for c in self.sha256) \
            and self.stale_duplicate is False \
            and self.captured_at <= time.time() + 300 \
            and _valid_scope(self.scope)


def _valid_scope(scope) -> bool:
    if scope in ("full_screen", "browser_page"):
        return True
    if not isinstance(scope, str):
        return False
    m = re.fullmatch(r"monitor:(\d{1,2})", scope)
    if m:
        return 1 <= int(m.group(1)) <= 64
    m = re.fullmatch(r"region:(-?\d+),(-?\d+),(\d+),(\d+)", scope)
    if m:
        return _valid_region(tuple(int(g) for g in m.groups()))
    return False


_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _is_png_file(path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(8) == _PNG_MAGIC
    except OSError:
        return False


def file_sha256(path) -> str:
    """Content hash of a capture file, "" when unreadable."""
    try:
        import stat as _stat
        st = os.stat(path)
        if not _stat.S_ISREG(st.st_mode) or st.st_size > 50_000_000:
            return ""
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except Exception as exc:  # noqa: BLE001
        logger.warning("evidence hash failed (%s)",
                       type(exc).__name__)
        return ""


def is_stale_duplicate(digest: str, previous) -> bool:
    """True when ``digest`` matches an earlier capture.

    ``previous`` holds digests (or ScreenshotResults) from
    earlier captures of a *different* moment/task; the
    caller scopes it, because identical frames inside one
    deliberate frame pair (paused video) are legitimate.
    An empty digest proves nothing and is never stale by
    this rule alone -- it is unverified, judged elsewhere."""
    if not isinstance(digest, str) or not digest:
        return False
    if isinstance(previous, (str, bytes, dict)) or previous is None:
        return False
    try:
        from itertools import islice
        items = list(islice(iter(previous), 1000))
    except TypeError:
        return False
    for item in items:
        other = getattr(item, "sha256", item)
        if other and other == digest:
            return True
    return False


def _valid_region(region):
    return isinstance(region, (list, tuple)) and len(region) == 4 \
        and all(isinstance(v, int) and not isinstance(v, bool)
                for v in region) \
        and -100000 <= region[0] <= 100000 \
        and -100000 <= region[1] <= 100000 \
        and 1 <= region[2] <= 16384 and 1 <= region[3] <= 16384


def capture_screenshot(label: str = "", screen_capture=None,
                       previous_digests=(), region=None,
                       monitor: int = 0) -> ScreenshotResult:
    """Capture a scoped screenshot to a file and return proof.

    Scope is explicit: ``region=(x,y,w,h)`` captures only that
    desktop region, ``monitor=n`` only that monitor; the
    default is the full virtual screen and is labelled
    scope="full_screen" so it is never passed off as a
    window/page capture.  An invalid scope refuses instead
    of capturing some other area.
    """
    path = None
    label = label[:100] if isinstance(label, str) else ""
    from friday.secrets_text import contains_secret as _cs
    if _cs(label):
        label = "[redacted]"
    if region is not None and not _valid_region(region):
        return ScreenshotResult(
            captured=False, label=label, scope="invalid",
            error="capture region invalid; nothing captured")
    if isinstance(monitor, bool) or not isinstance(monitor, int) \
            or not 0 <= monitor <= 64:
        return ScreenshotResult(
            captured=False, label=label, scope="invalid",
            error="capture monitor invalid; nothing captured")
    if region is not None and monitor != 0:
        return ScreenshotResult(
            captured=False, label=label, scope="invalid",
            error="region+monitor scope ambiguous; "
                  "nothing captured")
    scope = (f"region:{region[0]},{region[1]},"
             f"{region[2]},{region[3]}" if region is not None
             else f"monitor:{monitor}" if monitor else
             "full_screen")
    try:
        if screen_capture is None:
            from friday.perception.screen import ScreenCapture
            screen_capture = ScreenCapture()

        try:
            shot = screen_capture.grab(
                monitor=monitor,
                region=tuple(region) if region else None)
        except TypeError:
            # Legacy fake with grab() only: a scoped request
            # must not silently become a full-screen grab.
            if region is not None or monitor:
                return ScreenshotResult(
                    captured=False, label=label, scope=scope,
                    error="capture backend cannot scope; "
                          "nothing captured")
            shot = screen_capture.grab()
        if shot is None:
            return ScreenshotResult(
                captured=False, label=label, scope=scope,
                error=str(getattr(screen_capture, "last_error", "")
                          or "screen capture returned no frame")[:300])

        from friday.secrets_text import contains_secret
        safe_label = "".join(
            c for c in label if c.isalnum() or c in ("_", "-")
        )[:40] if not contains_secret(label) else "page" if not contains_secret(label) else "screen"
        # Unguessable name: timestamp-only names let another
        # local process predict/plant the next evidence file.
        fname = (f"{int(time.time()*1000)}_{secrets.token_hex(8)}_"
                 f"{safe_label or 'screen'}.png")
        claimed = _evidence_dir() / fname
        # Claim the name O_EXCL 0600 first: save() then
        # overwrites our file, never a planted symlink.
        # ``path`` is set only after the claim succeeds, so
        # failure cleanup can never delete another's file.
        fd = os.open(claimed, os.O_WRONLY | os.O_CREAT
                     | os.O_EXCL, 0o600)
        os.close(fd)
        path = claimed
        shot.save(str(path))
        chmod_error = ""
        try:
            os.chmod(path, 0o600)
        except OSError as exc:
            chmod_error = f"chmod failed: {type(exc).__name__}"
            logger.warning("evidence %s", chmod_error)

        size = path.stat().st_size if path.exists() else 0
        if size > 50_000_000:
            path.unlink(missing_ok=True)
            return ScreenshotResult(
                captured=False, label=label, scope=scope,
                error="capture exceeded evidence size cap")
        if size == 0:
            path.unlink(missing_ok=True)
            return ScreenshotResult(
                captured=False, label=label, scope=scope,
                error="capture produced an empty file")
        if not _is_png_file(path):
            # Bytes that are not a PNG are not screenshot
            # evidence, however the backend labelled them.
            path.unlink(missing_ok=True)
            return ScreenshotResult(
                captured=False, label=label, scope=scope,
                error="capture is not a PNG image")
        digest = file_sha256(path)
        result = ScreenshotResult(
            path=str(path), size=size, captured=size > 0,
            label=label, sha256=digest,
            captured_at=time.time(),
            stale_duplicate=is_stale_duplicate(
                digest, previous_digests),
            error=chmod_error or (
                "" if digest else
                "capture hash unreadable; unverified"),
            scope=scope,
        )
        _run_retention_quietly(protect=path)
        return result
    except Exception as exc:  # noqa: BLE001
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError as unlink_exc:
                logger.warning(
                    "failed capture cleanup failed (%s); "
                    "partial screenshot may remain at %s",
                    type(unlink_exc).__name__, path)
        return ScreenshotResult(
            captured=False, label=label, scope=scope,
            error=f"capture failed: {type(exc).__name__}")


def capture_browser_screenshot(browser, label: str = "",
                               previous_digests=()
                               ) -> ScreenshotResult:
    """Page-scoped screenshot evidence from a browser controller.

    Uses the controller's own page capture (viewport only),
    never a full-desktop grab: other windows/apps on screen
    are not evidence for this page and must not leak into it.
    No usable browser capture is an honest failure, not a
    silent full-screen substitute.
    """
    label = label[:100] if isinstance(label, str) else ""
    from friday.secrets_text import contains_secret as _cs
    if _cs(label):
        label = "[redacted]"
    if browser is None or getattr(browser, "available", False) \
            is not True or not callable(
                getattr(browser, "screenshot_image", None)):
        return ScreenshotResult(
            captured=False, label=label, scope="browser_page",
            error="browser page capture unavailable; "
                  "no full-screen substitute taken")
    try:
        shot = browser.screenshot_image()
    except Exception as exc:  # noqa: BLE001
        return ScreenshotResult(
            captured=False, label=label, scope="browser_page",
            error=f"browser page capture failed: "
                  f"{type(exc).__name__}")
    image = getattr(shot, "image", None)
    save = getattr(image, "save", None) or getattr(
        shot, "save", None)
    if shot is None or not callable(save):
        return ScreenshotResult(
            captured=False, label=label, scope="browser_page",
            error="browser page capture returned no image")
    path = None
    try:
        from friday.secrets_text import contains_secret
        safe_label = "".join(
            c for c in label if c.isalnum() or c in ("_", "-")
        )[:40] if not contains_secret(label) else "page"
        fname = (f"{int(time.time()*1000)}_"
                 f"{secrets.token_hex(8)}_"
                 f"{safe_label or 'page'}.png")
        claimed = _evidence_dir() / fname
        fd = os.open(claimed, os.O_WRONLY | os.O_CREAT
                     | os.O_EXCL, 0o600)
        os.close(fd)
        path = claimed
        save(str(path))
        chmod_error = ""
        try:
            os.chmod(path, 0o600)
        except OSError as exc:
            chmod_error = f"chmod failed: {type(exc).__name__}"
        size = path.stat().st_size if path.exists() else 0
        if size == 0 or size > 50_000_000 or not _is_png_file(path):
            path.unlink(missing_ok=True)
            return ScreenshotResult(
                captured=False, label=label, scope="browser_page",
                error="browser page capture empty/oversized")
        digest = file_sha256(path)
        result = ScreenshotResult(
            path=str(path), size=size, captured=True,
            label=label, sha256=digest,
            captured_at=time.time(),
            stale_duplicate=is_stale_duplicate(
                digest, previous_digests),
            error=chmod_error or ("" if digest else
            "capture hash unreadable; unverified"),
            scope="browser_page")
        _run_retention_quietly(protect=path)
        return result
    except Exception as exc:  # noqa: BLE001
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        return ScreenshotResult(
            captured=False, label=label, scope="browser_page",
            error=f"browser page capture failed: "
                  f"{type(exc).__name__}")


def is_blocked_page(page_text: str, url: str = "", title: str = "") -> bool:
    """Detect a captcha / verification / block wall.

    Returns True when the page looks like a verification wall rather than the
    real content the operator was trying to reach. This is the signal to STOP
    re-trying the same path (which previously caused the captcha tab-spam loop).
    """
    return bool(blocked_reason(page_text, url, title))


def blocked_reason(page_text: str, url: str = "", title: str = "") -> str:
    """Return the specific block signal matched, for honest reporting."""
    # Scan head AND tail: a wall signal past a prefix cap must
    # not read as a clean page.
    _page = page_text if isinstance(page_text, str) else ""
    if len(_page) > 40000:
        _page = _page[:20000] + " " + _page[-20000:]
    text = " ".join([
        _page,
        title[:1000] if isinstance(title, str) else ""]).lower()
    for sig in _BLOCK_SIGNALS:
        if sig in text:
            return f"verification/captcha wall detected ('{sig}')"
    # Bare marker on a near-empty page is a wall; in a long article
    # it is just the topic.
    if len(text.strip()) <= _BLOCK_SHORT_TEXT_MAX:
        for marker in _BLOCK_BARE_MARKERS:
            if marker in text:
                return f"verification/captcha wall detected ('{marker}')"
    # Exact challenge path segment ("/captcha"), not a substring of
    # a slug ("/captcha-history") or host.
    from urllib.parse import unquote, urlsplit
    try:
        def _decode(seg):
            for _ in range(3):
                decoded = unquote(seg)
                if decoded == seg:
                    break
                seg = decoded
            return seg.lower()
        segments = [_decode(s) for s in
                    urlsplit(url[:8192] if isinstance(url, str)
                             else "").path.split("/") if s]
    except ValueError:
        # Malformed URL is not a clean page.
        return "malformed URL; treating as blocked"
    for seg in segments:
        # Encoded separators, matrix params, page extensions
        # and trailing dots still name the same wall segment:
        # /foo%2fcaptcha, /captcha;jsessionid, /verify.html.
        for part in re.split(r"[/\\]", seg):
            part = part.split(";", 1)[0].rstrip(".")
            part = re.sub(r"\.(?:html?|php|aspx?|jsp)$", "", part)
            if part in _BLOCK_URL_SEGMENTS:
                return ("verification/captcha wall detected "
                        f"('/{part}')")
    return ""
