"""Voice-preview single-flight / cancel-prior coordination.

Preview is an explicit panel action only; this module never
enables listening, autostart or the voice toggle.  It exists
because the preview route runs in FastAPI's threadpool: two
rapid previews used to mutate the shared TTS voice/speed/
volume concurrently, synthesize with each other's settings,
enqueue overlapping/stale audio and both report "playing".

Contract:
- ``begin()`` mints a new generation and supersedes every
  earlier one *before* waiting for the synth/play lock, and
  interrupts the previous preview's playback (best effort via
  the supplied hook).  A superseded preview therefore can
  never play or report success, even if its synthesis was
  already in flight when the newer request arrived.
- Synthesis + playback run under one lock, so shared-TTS
  mutation (generic engines without ``synthesize_preview``)
  and speaker enqueue never interleave between previews.
- ``cancel()`` (kill, voice stop, rewire, explicit cancel
  route) fences the current generation the same way.
- ``finish(token)`` only clears the active slot for the
  generation that still owns it; a stale finisher must not
  clear a newer preview's slot.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional


class VoicePreviewCoordinator:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Serialises synth+play.  Generation bumps happen
        # under _lock, never under this lock, so a newer
        # preview / cancel / kill can always fence an
        # in-flight preview without waiting for it.
        self.run_lock = threading.RLock()
        self._generation = 0
        self._active: Optional[int] = None
        self._playing: Optional[int] = None
        self._interrupt: Optional[Callable[[], None]] = None

    def _fence_locked(self, interrupt):
        """Supersede/cancel current generation. Caller holds
        _lock. Returns (generation, interrupt_to_call)."""
        self._generation += 1
        previous_interrupt = self._interrupt
        self._active = None
        self._playing = None
        self._interrupt = interrupt
        return self._generation, previous_interrupt

    @staticmethod
    def _call_interrupt(fn) -> None:
        if callable(fn):
            try:
                fn()
            except Exception:
                # Interrupting stale audio is best effort; the
                # generation fence is the guarantee that the
                # stale preview never (re)plays or reports
                # success.  A broken speaker hook must not
                # break the newer preview / kill route.
                pass

    def begin(self, interrupt=None) -> int:
        """Start a preview generation, cancelling the prior."""
        with self._lock:
            generation, previous = self._fence_locked(
                interrupt if callable(interrupt) else None)
            self._active = generation
        # Interrupt outside _lock: the hook may take speaker
        # locks; generation is already fenced either way.
        self._call_interrupt(previous)
        return generation

    def cancel(self, interrupt=None) -> bool:
        """Fence any active preview. True when one was active
        (in flight or already playing)."""
        with self._lock:
            was_active = (self._active is not None
                          or self._playing is not None)
            if not was_active:
                # Nothing to cancel: do not fence a future
                # preview and do not interrupt the speaker
                # (that audio is not preview audio).
                return False
            _generation, previous = self._fence_locked(None)
        # One interrupt only (prod28-d): previous and
        # the supplied hook target the same preview
        # lane, and calling both let the second call
        # drop a newer preview enqueued between them
        # (a racing begin) -- selectivity lost to a
        # duplicate cancel.
        self._call_interrupt(
            previous if callable(previous) else interrupt)
        return was_active

    def is_current(self, token) -> bool:
        with self._lock:
            return (isinstance(token, int)
                    and not isinstance(token, bool)
                    and token == self._generation
                    and self._active == token)

    def finish(self, token, *, playing: bool = False) -> None:
        with self._lock:
            if self._active == token:
                self._active = None
                if playing and token == self._generation:
                    # Audio may still be sounding after the
                    # route returns: keep _interrupt + playing
                    # slot so a later preview / cancel / kill
                    # still cuts exactly this preview.
                    self._playing = token
                elif token == self._generation:
                    self._interrupt = None

    @property
    def active(self) -> bool:
        with self._lock:
            return (self._active is not None
                    or self._playing is not None)


def preview_coordinator(panel) -> VoicePreviewCoordinator:
    """The panel's one coordinator, created atomically.

    PanelState creates it eagerly; duck-typed panels in tests
    get it lazily via dict.setdefault (atomic under the GIL),
    so concurrent previews on one panel always share it.
    """
    existing = getattr(panel, "_voice_preview_coordinator",
                       None)
    if isinstance(existing, VoicePreviewCoordinator):
        return existing
    created = VoicePreviewCoordinator()
    try:
        return panel.__dict__.setdefault(
            "_voice_preview_coordinator", created)
    except Exception:
        return created


def cancel_preview(panel, interrupt=None) -> bool:
    """Cancel the panel's preview if a coordinator exists.

    Never creates one just to cancel (kill on a panel that
    never previewed is a no-op here), and never raises: kill
    cleanup must not die on preview bookkeeping.
    """
    coordinator = getattr(panel, "_voice_preview_coordinator",
                          None)
    if not isinstance(coordinator, VoicePreviewCoordinator):
        return False
    return coordinator.cancel(interrupt=interrupt)


def speaker_interrupt(panel, *, preview_only: bool = True):
    """Best-effort interrupt callable for preview audio.

    Preview cancel/supersede is selective (run70): it cuts
    only the preview lane, never queued pipeline speech
    sharing the speaker.  ``preview_only=False`` is the
    kill/stop-all lane and cuts the whole speaker.  Returns
    None when no suitable hook is wired; generation fencing
    still applies, and a whole-speaker hook is never
    substituted for a selective one.
    """
    try:
        speaker = getattr(
            getattr(panel, "voice_loop", None), "speaker", None)
        if preview_only:
            interrupt_tag = getattr(
                speaker, "interrupt_tag", None)
            if callable(interrupt_tag):
                return lambda: interrupt_tag("preview")
            return None
        # Kill/stop-all lane is final (prod28-d):
        # prefer the non-resumable cut so killed
        # audio cannot resume after the kill.
        final = getattr(speaker, "interrupt_final", None)
        if callable(final):
            return final
        interrupt = getattr(speaker, "interrupt", None)
        if callable(interrupt):
            return interrupt
    except Exception:
        pass
    if preview_only:
        return None
    try:
        hook = getattr(getattr(panel, "voice", None),
                       "on_interrupt", None)
        if callable(hook):
            return hook
    except Exception:
        pass
    return None


def interrupt_speaker(panel) -> bool:
    """Cut all speaker audio now (kill lane), whether or
    not a preview was active.  Preview cancellation alone
    is gated on a preview existing, so a kill that only
    cancelled the preview left a playing pipeline chunk
    sounding until cleanup stopped the voice loop."""
    interrupt = speaker_interrupt(panel, preview_only=False)
    if not callable(interrupt):
        return False
    try:
        interrupt()
    except Exception:
        return False
    return True
