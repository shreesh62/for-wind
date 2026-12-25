"""WASAPI endpoints + GSMTC media session. Local OS state only.

GSMTC controls whatever is playing (Spotify/Chrome/any player)
through the OS -- that is not a service connector, it is the
media keys with metadata. Mic privacy indicator is OS-enforced
and never circumvented.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

from friday.secrets_text import redact as _redact


def _strict_number(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{what} must be a number")
    if abs(value) > 10 ** 15 or (isinstance(value, float)
                                  and not math.isfinite(value)):
        raise ValueError(f"{what} must be finite")
    return float(value)


def _parse_number(value, what: str) -> float:
    """Command-string numbers: "50.5" ok, bool/nan/inf refused."""
    if isinstance(value, bool):
        raise TypeError(f"{what} must be a number")
    if isinstance(value, (int, float)):
        return _strict_number(value, what)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if len(text) > 32 or "_" in text:
            raise ValueError(f"{what} must be a finite number")
        try:
            return _strict_number(float(text), what)
        except ValueError:
            raise ValueError(f"{what} must be a finite number") \
                from None
    raise TypeError(f"{what} must be a number")


def _clean_text(value, limit: int = 500) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(
        ch if ch >= " " and ch != "\x7f" else " "
        for ch in value[:limit])


def _clean_seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0 or (isinstance(value, float)
                      and not math.isfinite(value)):
        return None
    return 86400.0 if value > 86400 else float(value)


def _clean_media(media) -> "MediaState":
    if not isinstance(media, MediaState):
        raise TypeError("backend returned non-MediaState media")
    genres = media.genres if isinstance(
        media.genres, (tuple, list)) else ()
    return MediaState(
        title=_clean_text(media.title),
        artist=_clean_text(media.artist),
        playing=media.playing is True,
        source_app=_clean_text(media.source_app, 200),
        position_s=_clean_seconds(media.position_s),
        duration_s=_clean_seconds(media.duration_s),
        album=_clean_text(media.album),
        album_artist=_clean_text(media.album_artist),
        subtitle=_clean_text(media.subtitle),
        playback_type=_clean_text(media.playback_type, 80),
        genres=tuple(_clean_text(g, 80) for g in list(genres)[:20]
                     if isinstance(g, str)))


def _media_view(media) -> dict:
    if not isinstance(media, MediaState):
        raise TypeError("backend returned non-MediaState media")
    return {"title": _clean_text(media.title),
            "artist": _clean_text(media.artist),
            "playing": media.playing is True,
            "source_app": _clean_text(media.source_app, 200),
            "position_s": _clean_seconds(media.position_s),
            "duration_s": _clean_seconds(media.duration_s)}


@dataclass
class MediaState:
    title: str = ""
    artist: str = ""
    playing: bool = False
    source_app: str = ""
    # GSMTC timeline, when the session reports one.  None means
    # unknown (older fakes / players without a timeline), never
    # zero: position 0 is a real start-of-track reading and the
    # advancing-playback check must tell the two apart.
    position_s: Optional[float] = None
    duration_s: Optional[float] = None
    # Extended GSMTC identity, when the session exposes it.
    # Title+artist alone cannot tell a track from a podcast
    # episode whose title field carries "<episode> by <host>"
    # with an empty artist and the show name in the album
    # field; album/subtitle/genres/playback-type are the
    # evidence that separates the two.  Empty = not exposed,
    # never guessed.
    album: str = ""
    album_artist: str = ""
    subtitle: str = ""
    playback_type: str = ""
    genres: tuple = ()


class AudioAdapter:
    def __init__(self, backend: Any = None):
        self._backend = backend

    def _real(self) -> Any:
        if self._backend is None:
            from friday.windows.real_backends import (
                PycawAudioBackend)
            self._backend = PycawAudioBackend()
        return self._backend

    def set_volume(self, level: float) -> str:
        value = _strict_number(level, "volume level")
        if not 0.0 <= value <= 1.0:
            # Clamping 50 to 100% would fabricate the level the
            # caller asked for; out of range is refused.
            raise ValueError("volume level must be within 0..1")
        result = self._real().set_volume(level)
        self._require_level_evidence(result, value)
        return _redact(result)[:500]

    @staticmethod
    def _require_level_evidence(result, level: float) -> None:
        """Absolute-set evidence must report a measured level
        within tolerance of the request.  A backend returning
        success wording beside a different (or no) level --
        app-session volume, a stale endpoint, a bare "done"
        -- is not proof the system volume is at the target,
        and must not be claimed as such upstream."""
        from friday.actions.result import failure_evidence_text
        if failure_evidence_text(result):
            raise TypeError("backend returned no volume evidence")
        import re as _re
        text = str(result).lower()
        # A read-back figure outranks any other labelled
        # number: "volume set to 30, read-back 55" reports
        # the requested level beside the actual one, and
        # only the actual one is evidence.
        labelled = _re.findall(
            r"read-?back[^0-9]{0,24}(\d+(?:\.\d+)?)\s*%?",
            text) or _re.findall(
            r"(?:level|volume)\s*[:=]?\s*"
            r"(\d+(?:\.\d+)?)\s*%?", text)
        if labelled:
            # The LAST read-back is the settled endpoint:
            # an earlier figure at target followed by a
            # settled figure elsewhere is drift, not proof,
            # and correction history ending on target is.
            got = float(labelled[-1])
            fraction = got / 100.0 if got > 1.5 else got
            if abs(fraction - level) <= 0.02 + 1e-9:
                return
        raise TypeError(
            "backend volume evidence does not report the "
            f"requested level {level:.2f}: "
            + _redact(str(result))[:200])

    def volume_control(self, action: str, value: str = "") -> str:
        if not isinstance(action, str) or not action:
            raise TypeError("volume action must be text")
        if isinstance(value, bool):
            raise TypeError("volume value must be a number")
        result = self._real().volume_control(action, value)
        if action == "set":
            percent = _parse_number(value, "volume percent") \
                if value != "" else 0.0
            self._require_level_evidence(
                result, max(0.0, min(1.0, percent / 100.0)))
            return _redact(result)[:500]
        from friday.actions.result import failure_evidence_text
        if failure_evidence_text(result):
            raise TypeError("backend returned no volume evidence")
        # Opposite-state wording is not evidence for this
        # action: "unmuted" contains "muted", and a backend
        # reporting the other direction/state beside success
        # wording must not be claimed upstream.  A measured
        # read-back figure is required, as for absolute set.
        import re as _re
        text = str(result).lower()
        if action == "mute" and not (
                _re.search(r"\bmuted\b", text)
                and not _re.search(r"\bunmuted\b", text)):
            raise TypeError(
                "backend mute evidence does not report muted: "
                + _redact(str(result))[:200])
        if action == "unmute" and not _re.search(
                r"\bunmuted\b", text):
            raise TypeError(
                "backend unmute evidence does not report "
                "unmuted: " + _redact(str(result))[:200])
        if action in ("up", "down"):
            opposite = "down" if action == "up" else "up"
            if _re.search(
                    r"\bvolume\s+" + opposite + r"\b", text):
                raise TypeError(
                    "backend volume evidence reports the "
                    "opposite direction: "
                    + _redact(str(result))[:200])
        if action in ("up", "down", "mute", "unmute") and not (
                _re.search(
                    r"read-?back[^0-9]{0,24}\d", text)
                or _re.search(r"\bat\s+\d+(?:\.\d+)?\s*%", text)):
            raise TypeError(
                "backend volume evidence has no measured "
                "read-back: " + _redact(str(result))[:200])
        return _redact(result)[:500]

    def media(self, action: str, prefer_app: str = "",
              text: str = "") -> str:
        if not isinstance(action, str) or not action:
            raise TypeError("media action must be text")
        backend = self._real()
        # Inspect the signature instead of retrying on TypeError:
        # an internal TypeError retry double-fired play/pause.
        import inspect
        try:
            params = inspect.signature(
                backend.media_control).parameters
            accepts_text = "text" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in params.values())
        except (TypeError, ValueError):
            accepts_text = True
        if accepts_text:
            result = backend.media_control(
                action, prefer_app=prefer_app, text=text)
        elif text:
            raise TypeError(
                "backend media_control does not accept text")
        else:
            result = backend.media_control(
                action, prefer_app=prefer_app)
        from friday.actions.result import failure_evidence_text
        if failure_evidence_text(result):
            raise TypeError("backend returned no media evidence")
        return _redact(result)[:1000]

    def now_playing(self, prefer_app: str = "") -> MediaState:
        backend = self._real()
        refresh = getattr(backend, "now_playing", None)
        media = refresh(prefer_app) if callable(refresh) \
            else getattr(backend, "media", None)
        return _clean_media(media)

    def status(self) -> dict:
        backend = self._real()
        status = getattr(backend, "status", None)
        if callable(status):
            result = status()
            if not isinstance(result, dict):
                raise TypeError("backend returned non-dict status")
            # Re-sanitise every field: corrupt volume/muted/
            # errors from a backend never pass through raw.
            volume = result.get("volume")
            if isinstance(volume, bool) or not isinstance(
                    volume, (int, float)) or not 0 <= volume <= 100 \
                    or (isinstance(volume, float)
                        and not math.isfinite(volume)):
                volume = None
            errors = result.get("errors")
            if isinstance(errors, (list, tuple)):
                from itertools import islice
                clean_errors = [_redact(e)[:300] for e in
                                islice(errors, 20)
                                if isinstance(e, str)]
                if len(clean_errors) != min(len(errors), 20) \
                        or len(errors) > 20:
                    clean_errors.append(
                        "some backend errors unreadable/truncated")
            elif errors is None:
                clean_errors = ["backend errors unknown"]
            else:
                clean_errors = ["backend errors unreadable"]
            return {"volume": volume,
                    "muted": result.get("muted") is True
                    if isinstance(result.get("muted"), bool)
                    else None,
                    "media": _media_view(self.now_playing())
                    if "media" in result else None,
                    "errors": clean_errors}
        return {"media": _media_view(self.now_playing()),
                "errors": []}
