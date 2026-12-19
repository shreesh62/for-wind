"""WASAPI endpoints + GSMTC media session. Local OS state only.

GSMTC controls whatever is playing (Spotify/Chrome/any player)
through the OS -- that is not a service connector, it is the
media keys with metadata. Mic privacy indicator is OS-enforced
and never circumvented.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from friday.windows.uia import SurfaceUnavailable


@dataclass
class MediaState:
    title: str = ""
    artist: str = ""
    playing: bool = False
    source_app: str = ""


class FakeAudioBackend:
    def __init__(self):
        self.volume = 0.5
        self.muted = False
        self.media = MediaState("Song", "Artist", True, "Spotify")
        self.actions = []

    def set_volume(self, level: float) -> str:
        self.volume = max(0.0, min(1.0, level))
        self.actions.append(f"volume:{self.volume}")
        return f"endpoint volume read-back: {self.volume:.2f}"

    def media_control(self, action: str) -> str:
        if action not in ("play", "pause", "next", "previous"):
            raise ValueError(f"unknown media action {action!r}")
        if action == "pause":
            self.media.playing = False
        elif action == "play":
            self.media.playing = True
        self.actions.append(f"media:{action}")
        return (f"playback {'playing' if self.media.playing else 'paused'}"
                f": {self.media.title} by {self.media.artist}")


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
        return self._real().set_volume(level)

    def media(self, action: str) -> str:
        return self._real().media_control(action)

    def now_playing(self) -> MediaState:
        return self._real().media
