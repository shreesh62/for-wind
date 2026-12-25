"""Audit visual18 holdouts: panel visual/CSS accessibility.

Defects pinned (synthetic-state headless screenshots, VM only):
approval buttons squeezed to one-character columns at 360px,
input placeholders unstyled/dim, control borders ~1.3:1, primary
shell button white-on-blue 3.16:1, sub-44px targets (presets,
task actions, summaries, switches, checkboxes), no light theme,
no forced-colors boundaries (primary button/switch invisible),
wizard box clipped when taller than the viewport, reduced-motion
covering only the progress bar, and a canvas orb with no fallback
text.  Text-token contrast was already AA in dark; light tokens
must stay AA too.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PANEL = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
SHELL = (ROOT / "shell/src/panel.html").read_text(encoding="utf-8")
ORB = (ROOT / "shell/src/orb.html").read_text(encoding="utf-8")
CSS = PANEL[PANEL.index("<style>"):PANEL.index("</style>")]


def _tokens(block: str) -> dict:
    return dict(re.findall(r"(--[\w-]+):(#[0-9a-fA-F]{6})", block))


def _lum(h: str) -> float:
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928
         else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted([_lum(a), _lum(b)], reverse=True)
    return (hi + .05) / (lo + .05)


DARK = _tokens(CSS[:CSS.index("@media (prefers-color-scheme: light)")])
LIGHT = _tokens(CSS[CSS.index("@media (prefers-color-scheme: light)"):])
# Light inherits any token it does not override.
LIGHT = {**DARK, **LIGHT}


def test_text_tokens_aa_in_dark_and_light():
    for name, tok in (("dark", DARK), ("light", LIGHT)):
        for fg in ("--text", "--muted", "--accent2", "--ok",
                   "--warn", "--err"):
            for bg in ("--bg", "--card", "--field"):
                assert _ratio(tok[fg], tok[bg]) >= 4.5, \
                    (name, fg, bg, _ratio(tok[fg], tok[bg]))
        # Gradient button label against both gradient ends.
        for end in ("--accent", "--accent2"):
            assert _ratio(tok["--on-accent"], tok[end]) >= 4.5, \
                (name, end)
        # Placeholder text is the muted token at full opacity.
        assert _ratio(tok["--muted"], tok["--field"]) >= 4.5, name


def test_control_boundaries_and_focus_nontext_contrast():
    for name, tok in (("dark", DARK), ("light", LIGHT)):
        for bg in ("--bg", "--card", "--field"):
            assert _ratio(tok["--control-line"], tok[bg]) >= 3.0, \
                (name, bg)
            # Focus ring colour against every surface it can sit on.
            assert _ratio(tok["--accent2"], tok[bg]) >= 3.0, \
                (name, bg)


def test_focus_visible_indicator_everywhere():
    assert "outline:3px solid var(--accent2);outline-offset:2px" in CSS
    for sel in ("button:focus-visible", "input:focus-visible",
                "select:focus-visible", "textarea:focus-visible",
                "summary:focus-visible", "a:focus-visible",
                "[tabindex]:focus-visible", ".switch:focus-visible"):
        assert sel in CSS, sel
    assert "button:focus-visible,input:focus-visible" in SHELL
    assert "#orb:focus-visible" in ORB


def test_target_sizes_at_least_44():
    # Global, not only under the mobile breakpoint.
    assert re.search(r"button\{[^}]*min-height:44px", CSS)
    assert re.search(r"input,select,textarea\{[^}]*min-height:44px",
                     CSS)
    assert re.search(r"summary\{[^}]*min-height:44px", CSS)
    assert re.search(r"label\{[^}]*min-height:44px", CSS)
    # Switch visual stays 30px; the hit area reaches 44px.
    assert ".switch::before{content:\"\";position:absolute;" \
        "inset:-8px -4px}" in CSS
    assert 'input[type="checkbox"]{width:20px;height:20px' in CSS
    assert "min-height:44px" in SHELL


def test_narrow_rows_wrap_instead_of_squeezing():
    for rule in (".approval{", ".toggle{"):
        block = re.search(re.escape(rule) + r"([^}]*)", CSS).group(1)
        assert "flex-wrap:wrap" in block, rule
    assert ".approval>span:first-child{flex:1 1 16rem}" in CSS
    assert ".toggle>span:first-child{flex:1 1 14rem}" in CSS
    # Button labels never break one character per line.
    assert re.search(r"button\{[^}]*overflow-wrap:normal", CSS)
    assert "header{display:flex;align-items:center;gap:20px;" \
        "flex-wrap:wrap}" in CSS
    assert "#cmd{flex:1;min-width:min(240px,100%)}" in CSS


def test_no_fixed_height_clipping():
    for sel in ("section", ".taskcard", ".approval", ".toggle"):
        for block in re.findall(re.escape(sel) + r"\{([^}]*)\}", CSS):
            assert not re.search(r"(?<!max-)(?<!min-)height:", block), \
                (sel, block)
    # Wizard scrolls inside the viewport instead of clipping.
    wizard = re.search(r"#wizard \.box\{([^}]*)\}", CSS).group(1)
    assert "max-height:calc(100dvh - 36px)" in wizard
    assert "overflow:auto" in wizard


def test_reduced_motion_forced_colors_light_and_print():
    reduced = CSS[CSS.index("@media (prefers-reduced-motion: reduce)"):]
    assert "animation-iteration-count:1!important" in reduced
    assert "transition-duration:.01ms!important" in reduced
    for doc in (CSS, SHELL, ORB):
        assert "@media (forced-colors: active)" in doc
    forced = CSS[CSS.index("@media (forced-colors: active)"):]
    # Primary buttons and switches keep a visible boundary/state.
    assert "border:1px solid ButtonText" in forced
    assert ".switch.on{background:Highlight}" in forced
    assert "outline:3px solid Highlight" in forced
    assert "@media (prefers-color-scheme: light)" in CSS
    assert "color-scheme:light" in CSS
    assert "@media print" in CSS


def test_text_scales_with_root_font_size():
    assert "font-size:.9375rem" in CSS
    assert "main{max-width:55rem" in CSS
    assert not re.search(r"font:15px", CSS)


def test_placeholder_styled_full_opacity():
    assert "input::placeholder,textarea::placeholder{" \
        "color:var(--muted);opacity:1}" in CSS
    assert "input::placeholder{color:#93a0c2;opacity:1}" in SHELL


def test_orb_fallback_text_and_live_label():
    assert 'role="img"' in PANEL
    assert "Jarvis status orb. The current state is shown in text" \
        in PANEL
    assert '"Jarvis status: " + label' in PANEL
    # Shell orb is keyboard-operable and announces its state.
    assert 'role="button" tabindex="0"' in ORB
    assert 'data-state="unknown"' in ORB
    assert 'aria-label="Jarvis status: unknown. Open panel"' in ORB
    assert 'orb.addEventListener("keydown"' in ORB
    assert '"Jarvis status: " + stateLabel(orb.dataset.state)' in ORB


def test_shell_panel_contrast_and_viewport():
    assert 'name="viewport"' in SHELL
    for bg in re.findall(r"button\{background:(#[0-9a-f]{6})", SHELL) \
            + re.findall(r"#kill\{background:(#[0-9a-f]{6})", SHELL):
        assert _ratio("#ffffff", bg) >= 4.5, bg
