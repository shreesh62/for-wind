"""Browser Access Strategy — choose HOW to operate the browser for a goal.

The browser is just one environment. When FRIDAY cannot get CDP control of the
user's real profile, it should NOT fail and should NOT silently use a clean
profile that lacks the user's logins. Instead it picks the best available path,
falling back to operating the already-open Chrome window like a human would
(desktop control: UIA + vision + keyboard + mouse).

Decision matrix:

  CDP already reachable
      -> CDP_REUSE            (attach to the running debug session; best)

  Chrome NOT running, profile configured
      -> CDP_LAUNCH          (launch user's profile with --remote-debugging-port,
                              then attach via CDP; full control + logins)

  Chrome running WITHOUT debug port (profile locked):
      task needs the user's logins / specific profile
        -> DESKTOP_CONTROL   (operate the visible Chrome window via desktop
                              automation — the user's real session, no relaunch)
      task does NOT need the user's profile
        -> DESKTOP_CONTROL   (operate the visible real Chrome; the
                              dedicated JARVIS profile is used only
                              when explicitly opted in, and labelled)

This module only DECIDES. Execution uses existing components:
  - CDP_*       -> BrowserController (Playwright over CDP)
  - DESKTOP_*   -> Universal Action Layer desktop/vision adapters

M23 (Browser as a Generic Desktop Environment): the DESKTOP pipeline is the
canonical, primary path. CDP is an OPTIONAL optimization, enabled only when
FRIDAY_ENABLE_CDP is truthy. With the flag off (default), every goal resolves to
DESKTOP_CONTROL and the browser is operated as a generic desktop application —
no CDP/Playwright dependency for correctness.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Optional


def cdp_optimization_enabled() -> bool:
    """Whether the optional CDP acceleration plugin is enabled (M23).

    Default OFF: the desktop pipeline is canonical. Set FRIDAY_ENABLE_CDP=1 to
    let the strategy resolver prefer CDP when it is available. This same switch
    is the milestone's rollback control (re-enables CDP-first behavior).
    """
    return os.environ.get("FRIDAY_ENABLE_CDP", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


class BrowserMode(str, Enum):
    CDP_REUSE = "cdp_reuse"            # attach to existing debug session
    CDP_LAUNCH = "cdp_launch"         # launch user's profile + attach
    CDP_DEDICATED = "cdp_dedicated"   # explicit dedicated fallback only
    DESKTOP_CONTROL = "desktop_control"  # operate visible Chrome like a human


# Keywords that imply the goal needs the user's logged-in session / identity.
_LOGIN_SIGNALS = (
    "my ", "instagram", "insta", "dm", "gmail", "email", "inbox", "whatsapp",
    "messages", "account", "profile", "logged in", "my feed", "my posts",
    "facebook", "twitter", "linkedin", "youtube studio", "drive", "calendar",
    "order", "my orders", "cart", "bank", "subscription", "notifications",
    "send a message", "reply", "post ", "upload",
    "login", "log in", "sign in", "signin", "dmed", "dm me",
    "send hi", "send hello", "message me", "text me",
    "sign up", "signup", "register", "checkout", "buy",
    "purchase", "pay", "passwords", "saved passwords",
    "bookmarks", "history", "spotify", "comment", "follow",
    "subscribe", "call",
)


def goal_needs_user_session(goal_text: str) -> bool:
    """Heuristic: does this goal require the user's real logged-in profile?

    Conservative — when a goal references personal/account surfaces, assume it
    needs the user's session (so FRIDAY won't use a clean profile that lacks
    their logins).
    """
    if not isinstance(goal_text, str) or not goal_text:
        # Corrupt goal shape: conservative -- assume the session
        # may be needed rather than substituting a clean profile.
        return goal_text is not None and goal_text != ""
    # Scan the whole goal: a login signal past an arbitrary
    # truncation point must not read as "no session needed".
    # Chunked NFKC + format-char stripping: fullwidth or
    # zero-width spellings of a login surface are the same
    # signal, not a clean-profile invitation.
    import re
    import unicodedata
    # Word-boundary signals: "admin"/"border"/"cartoon"/
    # "recorder" contain dm/order/cart as substrings but are
    # not login surfaces. Plurals (dms/emails) still count.
    pattern = re.compile(
        r"(?<![a-z0-9])(?:"
        + "|".join(
            re.escape(sig.strip())
            + (r"(?:s|es)?" if " " not in sig.strip() else "")
            for sig in _LOGIN_SIGNALS)
        + r")(?![a-z0-9])")
    # "send/message/text <person> ..." needs the logged-in
    # session even with no app named; "send a file to disk"
    # style goals are excluded by requiring a short person
    # phrase with no file/path words.
    _send_person = re.compile(
        r"(?<![a-z0-9])(?:send|message|text|dm)\s+"
        r"(?:a\s+|an\s+)?(?:message\s+|text\s+)?to\s+"
        r"(?![a-z0-9])|"
        r"(?<![a-z0-9])(?:send|message|text)\s+"
        r"(?:hi|hello|hey)\s+to\s+")
    for start in range(0, len(goal_text), 4000):
        chunk = unicodedata.normalize(
            "NFKC", goal_text[start:start + 4000 + 32])
        chunk = "".join(
            ch for ch in chunk
            if unicodedata.category(ch) not in ("Cf", "Cc"))
        chunk = chunk.lower()
        if pattern.search(chunk) or _send_person.search(chunk):
            return True
        if re.match(r"\s*(?:message|text|dm|send|tell|call)"
                    r"\s+\w+\s+\S", chunk) and not re.match(
                    r"\s*send\s+(?:a\s+)?(?:file|photo|image|"
                    r"document|link|email\s+to\s+disk)\b", chunk):
            # "send mom hi" / "tell dad bye" need the logged-in
            # session exactly like "message mom hi".
            return True
    return False


@dataclass
class BrowserStrategy:
    """The resolved approach for operating the browser for a goal."""

    mode: BrowserMode
    reason: str
    needs_user_session: bool
    profile_display_name: Optional[str] = None
    profile_directory: Optional[str] = None
    user_data_dir: Optional[str] = None
    profile_label: str = ""
    is_dedicated_fallback: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.mode, BrowserMode):
            # A corrupt mode string is not a CDP authorisation.
            self.mode = BrowserMode.DESKTOP_CONTROL
        self.needs_user_session = self.needs_user_session is True
        self.is_dedicated_fallback = \
            self.is_dedicated_fallback is True
        # Contradictory mode/flag pairs normalise to the mode:
        # desktop control is the visible real Chrome, never the
        # dedicated profile; CDP_DEDICATED always is.
        if self.mode is BrowserMode.DESKTOP_CONTROL:
            self.is_dedicated_fallback = False
        elif self.mode is BrowserMode.CDP_DEDICATED:
            self.is_dedicated_fallback = True
        if isinstance(self.reason, str):
            try:
                from friday.browser_unknown import _bounded_note
                self.reason = _bounded_note(self.reason, 1000)
            except Exception:
                self.reason = "[withheld]"
        else:
            self.reason = ""
        for name, cap in (("profile_display_name", 200),
                          ("profile_directory", 200),
                          ("user_data_dir", 2000),
                          ("profile_label", 500)):
            value = getattr(self, name)
            if name in ("profile_directory", "user_data_dir") \
                    and isinstance(value, str) and len(value) > cap:
                setattr(self, name, None)
                continue
            setattr(self, name, value[:cap]
                    if isinstance(value, str) and value else
                    ("" if name == "profile_label" else None))

    @property
    def uses_cdp(self) -> bool:
        return isinstance(self.mode, BrowserMode) and self.mode in (
            BrowserMode.CDP_REUSE, BrowserMode.CDP_LAUNCH, BrowserMode.CDP_DEDICATED,
        )

    @property
    def uses_desktop(self) -> bool:
        return self.mode is BrowserMode.DESKTOP_CONTROL


def _choice_attr(choice, name, default=None):
    """Choice attribute that cannot raise into the resolver
    (its contract is never-raises): a raising property is
    unknown identity, reported as the default."""
    try:
        return getattr(choice, name, default)
    except Exception:
        return default


def _choice_flag(choice, name) -> bool:
    return _choice_attr(choice, name, False) is True


def resolve_browser_strategy(
    goal_text: str = "",
    port: int = 9222,
    *,
    cdp_reachable_fn=None,
    chrome_running_fn=None,
    cdp_enabled_fn=None,
    settings=None,
    explicit_dedicated_fallback: bool = False,
) -> BrowserStrategy:
    """Decide how FRIDAY should operate the browser for this goal.

    Args:
        goal_text: the goal, used to judge whether the user's session is needed.
        port: CDP debug port.
        cdp_reachable_fn / chrome_running_fn / cdp_enabled_fn: injectable for testing.

    M23: unless the CDP optimization is enabled (FRIDAY_ENABLE_CDP), the result is
    always DESKTOP_CONTROL — the desktop pipeline is the primary path. When CDP is
    enabled, the historical decision matrix (reuse/launch/dedicated/desktop) applies.

    Never raises. Returns a BrowserStrategy.
    """
    from friday.actions.chrome_launcher import (
        cdp_reachable as _cdp, chrome_running_without_debug as _running,
    )
    from friday.config.browser_config import resolve_browser_choice

    cdp_reachable_fn = cdp_reachable_fn or _cdp
    chrome_running_fn = chrome_running_fn or _running
    cdp_enabled_fn = cdp_enabled_fn or cdp_optimization_enabled

    # Only an explicit True opts into the dedicated fallback;
    # "false"/1 from a corrupt caller/settings blob never does.
    explicit_dedicated_fallback = explicit_dedicated_fallback is True
    needs_session = goal_needs_user_session(goal_text)
    if isinstance(port, bool) or not isinstance(port, int) \
            or not (1024 <= port <= 65535):
        # A corrupt port must never reach a probe/endpoint.
        return BrowserStrategy(
            mode=BrowserMode.DESKTOP_CONTROL,
            reason="CDP port unknown; operating the visible "
                   "real Chrome via desktop control instead of "
                   "probing a corrupt endpoint",
            needs_user_session=needs_session)
    try:
        choice = resolve_browser_choice(
            settings=settings,
            explicit_dedicated_fallback=explicit_dedicated_fallback)
    except Exception as exc:  # never raises: desktop, no substitution
        return BrowserStrategy(
            mode=BrowserMode.DESKTOP_CONTROL,
            reason=f"profile choice unknown ({type(exc).__name__}); "
                   "operating the visible real Chrome via desktop "
                   "control instead of guessing a profile",
            needs_user_session=needs_session)

    # Snapshot identity once: a choice whose attributes change
    # between reads must not mix one profile's name with
    # another's directory in a single decision.
    _snap = {name: _choice_attr(choice, name, default)
             for name, default in (
                 ("display_name", None), ("label", ""),
                 ("profile_directory", None),
                 ("user_data_dir", None))}
    _snap_dedicated = _choice_flag(choice, "is_dedicated_fallback")
    try:
        _missing = getattr(choice, "configured_missing", False)
    except Exception:
        _missing = True  # unreadable selection is unknown
    if _missing is not False:
        # Corrupt ("true"/1) is unknown selection, exactly
        # like an explicit True: never substitute a profile.
        # Configured-but-missing/corrupt profile: launching or
        # attaching with no profile directory would substitute
        # the default profile.  Desktop control on the visible
        # real Chrome, never a silent substitution.  The
        # explicit dedicated fallback is the only exception.
        if not explicit_dedicated_fallback and \
                not _snap_dedicated:
            return BrowserStrategy(
                mode=BrowserMode.DESKTOP_CONTROL,
                reason="Configured Chrome profile unknown/missing; "
                       "operating the visible real Chrome via "
                       "desktop control instead of substituting "
                       "a profile",
                needs_user_session=needs_session,
                profile_display_name=_snap["display_name"],
                profile_label=_snap["label"],
                is_dedicated_fallback=False)
    if needs_session and (explicit_dedicated_fallback
                          or _snap_dedicated):
        # The dedicated profile has separate sign-ins: choosing
        # it for a goal that needs the user's session is a
        # silent identity substitution, explicit opt-in or not.
        # Operate the visible real Chrome instead.  (A reachable
        # CDP session on the real profile is the controller's
        # verified-attach lane, not this decision's guess.)
        if _snap_dedicated or _missing is not False:
            return BrowserStrategy(
                mode=BrowserMode.DESKTOP_CONTROL,
                reason="This task needs your logged-in session; "
                       "the dedicated fallback profile has "
                       "separate sign-ins, so operating the "
                       "visible real Chrome via desktop control",
                needs_user_session=True,
                profile_display_name=_snap["display_name"],
                profile_label=_snap["label"],
                is_dedicated_fallback=False)
    # M23: the desktop pipeline is canonical. CDP is opt-in — when it is not
    # enabled, always operate the browser as a generic desktop application.
    try:
        cdp_enabled = cdp_enabled_fn() is True
    except Exception:
        cdp_enabled = False
    if not cdp_enabled:
        return BrowserStrategy(
            mode=BrowserMode.DESKTOP_CONTROL,
            reason="Desktop pipeline is the primary path; CDP optimization "
                   "disabled (set FRIDAY_ENABLE_CDP=1 to enable CDP acceleration)",
            needs_user_session=needs_session,
            profile_display_name=_snap["display_name"],
            profile_label=_snap["label"],
            is_dedicated_fallback=(_snap_dedicated),
        )

    # --- CDP optimization enabled: historical decision matrix ---
    # 1. A debug session is already up — just reuse it (best case).
    try:
        reachable = cdp_reachable_fn(port) is True
    except Exception as exc:
        return BrowserStrategy(
            mode=BrowserMode.DESKTOP_CONTROL,
            reason=f"CDP reachability unknown ({type(exc).__name__}); "
                   "operating via desktop control instead of "
                   "attaching blind",
            needs_user_session=needs_session,
            profile_display_name=_snap["display_name"],
            profile_label=_snap["label"],
            is_dedicated_fallback=(_snap_dedicated))
    if reachable:
        return BrowserStrategy(
            mode=BrowserMode.CDP_REUSE,
            reason="CDP already reachable — attaching to the running session",
            needs_user_session=needs_session,
            profile_display_name=_snap["display_name"],
            profile_directory=_snap["profile_directory"],
            user_data_dir=_snap["user_data_dir"],
            profile_label=_snap["label"],
            is_dedicated_fallback=(_snap_dedicated),
        )

    try:
        running = chrome_running_fn(port)
    except Exception:
        running = None
    if running is not True and running is not False:
        # Unknown lock state is not "Chrome closed": launching
        # into a locked profile is ignored / mislabelled.
        return BrowserStrategy(
            mode=BrowserMode.DESKTOP_CONTROL,
            reason="Could not determine whether Chrome is already "
                   "running; operating via desktop control instead "
                   "of launching blind",
            needs_user_session=needs_session,
            profile_display_name=_snap["display_name"],
            profile_label=_snap["label"],
            is_dedicated_fallback=(_snap_dedicated))
    chrome_locked = running
    if not chrome_locked and chrome_running_fn is _running:
        from friday.actions import chrome_launcher as _cl
        if getattr(_cl, "last_chrome_probe_error", ""):
            # Unknown != Chrome closed: do not choose CDP_LAUNCH
            # (a relaunch into a locked profile is ignored).
            return BrowserStrategy(
                mode=BrowserMode.DESKTOP_CONTROL,
                reason=("Could not determine whether Chrome is "
                        "already running; operating via desktop "
                        "control instead of launching blind"),
                needs_user_session=needs_session,
                profile_display_name=_snap["display_name"],
                profile_label=_snap["label"],
                is_dedicated_fallback=(_snap_dedicated),
            )

    # 2. Chrome not running — launch the chosen profile cleanly.
    if not chrome_locked and (_snap_dedicated):
        from friday.actions.chrome_profiles import DEDICATED_LABEL
        return BrowserStrategy(
            mode=BrowserMode.CDP_DEDICATED,
            reason=f"Explicit fallback: {DEDICATED_LABEL}",
            needs_user_session=needs_session,
            profile_display_name=_snap["display_name"],
            profile_directory=_snap["profile_directory"],
            user_data_dir=_snap["user_data_dir"],
            profile_label=DEDICATED_LABEL,
            is_dedicated_fallback=True,
        )
    if not chrome_locked:
        return BrowserStrategy(
            mode=BrowserMode.CDP_LAUNCH,
            reason="Chrome closed — launching your profile with the debug port",
            needs_user_session=needs_session,
            profile_display_name=_snap["display_name"],
            profile_directory=_snap["profile_directory"],
            user_data_dir=_snap["user_data_dir"],
            profile_label=_snap["label"],
            is_dedicated_fallback=(_snap_dedicated),
        )

    # 3. Chrome IS running without debug → the user's profile is locked.
    if needs_session:
        # Must use the user's real, logged-in session → operate it as a human.
        return BrowserStrategy(
            mode=BrowserMode.DESKTOP_CONTROL,
            reason="Your Chrome is open (profile locked) and this task needs "
                   "your logins — operating the visible Chrome via desktop "
                   "control (UIA/vision/keyboard) instead of relaunching",
            needs_user_session=True,
            profile_display_name=_snap["display_name"],
            profile_label=_snap["label"],
            is_dedicated_fallback=(_snap_dedicated),
        )

    # 4. Task doesn't need the session. Dedicated fallback ONLY on
    #    explicit opt-in (labelled); otherwise operate the visible
    #    real Chrome. Never Chromium, never a silent profile swap.
    if explicit_dedicated_fallback or (_snap_dedicated):
        from friday.actions.chrome_profiles import DEDICATED_LABEL
        return BrowserStrategy(
            mode=BrowserMode.CDP_DEDICATED,
            reason=f"Explicit fallback: {DEDICATED_LABEL}",
            needs_user_session=False,
            profile_display_name="JARVIS (dedicated fallback)",
            profile_directory=_snap["profile_directory"] or "Default",
            user_data_dir=_snap["user_data_dir"],
            profile_label=DEDICATED_LABEL,
            is_dedicated_fallback=True,
        )
    return BrowserStrategy(
        mode=BrowserMode.DESKTOP_CONTROL,
        reason="Your real Chrome is open (profile locked) and the "
               "dedicated JARVIS fallback was not explicitly "
               "enabled — operating the visible real Chrome via "
               "desktop control instead of substituting a profile",
        needs_user_session=False,
        profile_display_name=_snap["display_name"],
        profile_label=_snap["label"],
    )
