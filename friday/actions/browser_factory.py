"""Browser factory — pick and build the right controller for a goal.

Bridges the DECISION layer (browser_strategy.resolve_browser_strategy) to the
EXECUTION layer. Both controllers expose the SAME duck-typed surface
(observe_interactive / click_index / fill_index / scroll / press / navigate /
screenshot_image / viewport_size / click_xy / current_url), so whatever this
returns can be handed to GoalExecutor or WebAgent unchanged.

Modes:
  CDP_REUSE / CDP_LAUNCH -> BrowserController on the real Chrome
      profile (auto-connect / verified CDP / real Chrome launch)
  CDP_DEDICATED -> only on explicit fallback opt-in, labelled
  DESKTOP_CONTROL                        -> DesktopBrowserController
      (operates the active browser window generically via the fused perception
       stack + keyboard/mouse; browser-agnostic, no CDP required)

Never raises — returns (controller_or_None, strategy). The controller is
already started() when returned successfully.
"""

from __future__ import annotations

from typing import Optional, Tuple

from friday.actions.browser_strategy import resolve_browser_strategy, BrowserMode


def build_browser_for_goal(
    goal_text: str = "",
    port: int = 9222,
    *,
    require_real_chrome: bool = True,
    settings=None,
    explicit_dedicated_fallback: bool = False,
):
    """Resolve the strategy for `goal_text` and return a STARTED controller.

    Returns (controller, strategy). controller is None if nothing could be
    brought up (caller should degrade gracefully / report honestly).
    """
    strategy = resolve_browser_strategy(
        goal_text, port=port, settings=settings,
        explicit_dedicated_fallback=explicit_dedicated_fallback)

    if strategy.mode == BrowserMode.DESKTOP_CONTROL:
        controller = _build_desktop_controller()
        return controller, strategy

    # All CDP modes: ensure the debug port is live, then attach.
    controller = _build_cdp_controller(
        strategy, port=port,
        require_real_chrome=require_real_chrome,
        settings=settings,
        explicit_dedicated_fallback=explicit_dedicated_fallback)
    if controller is None and not strategy.needs_user_session \
            and not strategy.is_dedicated_fallback:
        # Desktop pipeline operates the visible window; only use
        # it when no specific logged-in profile was required, so
        # it cannot silently drive the wrong profile/browser.
        controller = _build_desktop_controller()
    return controller, strategy


def _build_desktop_controller():
    """Build a generic DesktopBrowserController (operates the active window).

    M23: browser-agnostic desktop control via the fused perception stack — no
    Chrome/window-title assumption.
    """
    try:
        from friday.actions.desktop_browser import DesktopBrowserController
        c = DesktopBrowserController()
        if not c.available:
            return None
        c.start()
        return c
    except Exception:
        return None


def _build_cdp_controller(strategy, port: int,
                          require_real_chrome: bool,
                          settings=None,
                          explicit_dedicated_fallback: bool = False):
    """Ensure CDP is up for the resolved strategy, then return a controller."""
    try:
        from friday.actions.chrome_launcher import ensure_chrome_debug, cdp_reachable
        from friday.actions.browser_controller import BrowserController

        # Always go through ensure_chrome_debug: it auto-connects
        # to the running real Chrome, verifies any CDP endpoint is
        # real Chrome, launches the selected profile, and refuses
        # (never Chromium / silent dedicated) otherwise.
        if strategy.mode == BrowserMode.CDP_DEDICATED:
            if not (explicit_dedicated_fallback
                    or strategy.is_dedicated_fallback):
                return None
            launch = ensure_chrome_debug(
                port=port, force_dedicated=True,
                explicit_dedicated_fallback=True)
        else:
            launch = ensure_chrome_debug(
                port=port,
                user_data_dir=strategy.user_data_dir,
                profile_directory=strategy.profile_directory,
                allow_dedicated_profile=False,
                explicit_dedicated_fallback=
                explicit_dedicated_fallback,
            )
        if not launch.ok:
            return None

        controller = BrowserController(
            chrome_user_data_dir=strategy.user_data_dir,
            remote_debug_port=launch.port,
            require_real_chrome=True,
            profile_directory=strategy.profile_directory,
            profile_settings=settings,
            dedicated_fallback_explicit=bool(
                explicit_dedicated_fallback
                or strategy.is_dedicated_fallback),
            trusted_cdp_port=launch.port,
        )
        if not controller.start():
            return None
        return controller
    except Exception:
        return None
