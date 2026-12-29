"""Holdouts from the 2026-12-24 overnight audit stream.

Each test pins a general defect class found by literal reading /
adversarial probing, not a task-specific behaviour.
"""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------- ffmpeg quoting
def test_ffmpeg_filter_path_apostrophe_round_trips():
    from friday.motor.video_verify import ffmpeg_filter_path

    # Inside an ffmpeg single-quoted filter value, an apostrophe is
    # written close-quote + escaped quote + reopen-quote. A bare \'
    # inside the quotes silently renders the wrong path/text.
    assert ffmpeg_filter_path("/tmp/o'brien fonts/f.ttf") == \
        r"'/tmp/o'\\\''brien fonts/f.ttf'"
    assert ffmpeg_filter_path(r"C:\Windows\Fonts\arialbd.ttf") == \
        r"'C\:/Windows/Fonts/arialbd.ttf'"


def test_drawtext_filter_disables_percent_expansion_and_quotes_text():
    from friday.motor.video_verify import drawtext_filter

    filt = drawtext_filter("/tmp/o'brien/f.ttf", "it's: 100% \\done")
    assert "expansion=none" in filt
    assert r"fontfile='/tmp/o'\\\''brien/f.ttf'" in filt
    assert r"text='it'\\\''s\: 100% \\done'" in filt


@pytest.mark.skipif(shutil.which("ffmpeg") is None,
                    reason="ffmpeg not available on this host")
def test_drawtext_filter_renders_literal_percent_and_apostrophe(tmp_path):
    from friday.motor.video_verify import (
        drawtext_filter, ffmpeg_env, find_drawtext_font)

    font = find_drawtext_font()
    if font is None:
        pytest.skip("no drawtext font available on this host")
    text = "it's: 100% \\done, [x]; a=b"

    def render(filter_graph, name):
        out = tmp_path / name
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
             "-i", "color=c=black:s=640x160:d=0.1",
             "-vf", filter_graph, "-frames:v", "1", str(out)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60, env=ffmpeg_env())
        assert proc.returncode == 0, proc.stderr
        return out.read_bytes()

    got = render(
        drawtext_filter(font, text)
        + ":fontsize=32:fontcolor=white:x=10:y=10", "got.png")
    textfile = tmp_path / "gold.txt"
    textfile.write_text(text, encoding="utf-8")
    from friday.motor.video_verify import ffmpeg_filter_path
    gold = render(
        f"drawtext=fontfile={ffmpeg_filter_path(font)}"
        f":textfile={ffmpeg_filter_path(textfile)}"
        ":expansion=none:fontsize=32:fontcolor=white:x=10:y=10",
        "gold.png")
    assert got == gold


# ------------------------------------------------- cmd terminal plan injection
def _typed_write(goal):
    from friday.brain.planner import _plan_terminal

    plan = _plan_terminal(goal)
    assert plan is not None
    writes = [s.text for s in plan[1]
              if s.action == "type" and "write_text" in s.text]
    assert len(writes) == 1
    return writes[0]


def test_cmd_terminal_dictated_content_cannot_break_out():
    write = _typed_write(
        'open cmd and run a python command that writes '
        'say "hi" & echo PWNED into notes.txt')
    # The only double quotes left are cmd's own -c delimiters; the
    # dictated quote/ampersand must be encoded, not raw shell syntax.
    assert write.count('"') == 2
    assert "&" not in write
    assert "\\u0026" in write
    assert "\\u0022" in write


def test_cmd_terminal_dictated_content_no_env_expansion():
    write = _typed_write(
        "open cmd and run a python command that writes "
        "100%PATH% done into notes.txt")
    assert "%PATH%" not in write
    assert "%" not in write
    assert "\\u0025" in write


def test_cmd_terminal_encoded_literal_decodes_to_exact_content():
    content = "a'b\"c & %PATH% ^ | < > $ ` \\ done"
    write = _typed_write(
        "open cmd and run a python command that writes "
        f"{content} into notes.txt")
    m = re.search(r"write_text\(('(?:[^'\\]|\\.)*')", write)
    assert m, write
    assert ast.literal_eval(m.group(1)) == content


# ------------------------------------------------------- autostart argv quoting
def test_autostart_profile_dir_windows_quoting_round_trips(tmp_path):
    from friday.daemon.autostart import default_spec

    spec = default_spec(
        tmp_path,
        profile_dir=Path(r"C:\Users\me\profile dir"))
    # CommandLineToArgvW: backslashes not before a quote are literal,
    # so doubling every separator corrupts the argument.
    assert spec.arguments.endswith(
        r'--profile-dir "C:\Users\me\profile dir"')


# ---------------------------------------------------------- atomic long names
def test_write_text_atomic_legal_long_filename(tmp_path):
    from friday.atomic_io import write_text_atomic

    target = tmp_path / ("a" * 240 + ".txt")  # 244 chars, legal
    write_text_atomic(target, "payload")
    assert target.read_text(encoding="utf-8") == "payload"
    assert not list(tmp_path.glob("*.tmp"))


def test_write_text_atomic_multibyte_long_filename(tmp_path):
    from friday.atomic_io import write_text_atomic

    # 120 x 2-byte chars + suffix: under the byte limit, but a temp
    # prefix copied from the full name overflows it.
    target = tmp_path / ("é" * 120 + ".txt")
    write_text_atomic(target, "payload")
    assert target.read_text(encoding="utf-8") == "payload"


# ---------------------------------------------------- placeholder key prefixes
@pytest.mark.parametrize("value", [
    "SK-XXXX", "NVAPI-XXXX", "SK-OR-XXXX", "GSK_XXXX",
    "AIZAxxxx", "Sk-XxXx", "nvapi-XXXX",
])
def test_placeholder_key_prefix_case_insensitive(value):
    from friday.placeholder_keys import is_placeholder_key

    assert is_placeholder_key(value) is True


@pytest.mark.parametrize("value", [
    "SK-proj-9f8e7d6c5b4a3210fedcba9876543210",
    "NVAPI-9f8e7d6c5b4a3210fedcba9876543210",
])
def test_real_looking_uppercase_prefix_key_not_placeholder(value):
    from friday.placeholder_keys import is_placeholder_key

    assert is_placeholder_key(value) is False


# ------------------------------------------------------- home path redaction
@pytest.mark.parametrize("raw", [
    "C:/Users/Alice Smith/proj/file.txt",
    r"C:\Users\Alice Smith\proj\file.txt",
    "//server/share/Users/Alice Smith/file.txt",
    r"\\server\share\Users\Alice Smith\file.txt",
])
def test_home_redaction_spaced_username_both_separators(raw):
    from friday.browser_unknown import _bounded_note
    from friday.exc_note import exc_note

    for out in (_bounded_note(raw), exc_note(RuntimeError(raw))):
        assert "Alice" not in out, out
        assert "Smith" not in out, out


def test_exc_note_forward_slash_home_masks_whole_prefix():
    from friday.exc_note import exc_note

    assert exc_note(RuntimeError(
        "open C:/Users/alice/proj/file.txt failed")) == \
        "RuntimeError: open ~/proj/file.txt failed"


# ---------------------------------------------------------------- shell wiring
def test_shell_orb_drag_uses_tauri_mechanism():
    orb = (ROOT / "shell/src/orb.html").read_text(encoding="utf-8")
    assert "-webkit-app-region:" not in orb
    assert orb.count("startDragging();") == 1
    assert "data-tauri-drag-region" not in orb


def test_shell_panel_close_hides_instead_of_destroying():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    assert "CloseRequested" in lib
    assert "prevent_close" in lib


# ---------------------------------------------------------- parser speed gate
def test_parser_arithmetic_gate_skips_non_math_and_keeps_math():
    import friday.conversation.parser as parser

    calls = []
    original = parser._arithmetic_impl

    def counting(clean, today=None):
        calls.append(clean)
        return original(clean, today=today)

    parser._arithmetic_impl = counting
    try:
        parser._arithmetic_cache_clear()
        assert parser.parse("open chrome").intent == "operator_task"
        assert calls == []
        got = parser.parse("what is 17 plus 25")
        assert got.slots["result"] == 42.0
        assert calls
        # Word-number Hinglish maths still reaches the matcher.
        got = parser.parse("kitna hota hai paanch guna chhe")
        assert got.slots["result"] == 30.0
    finally:
        parser._arithmetic_impl = original
        parser._arithmetic_cache_clear()


# ------------------------------------------------------------- windows matrix
def test_matrix_every_row_is_classifiable():
    from friday.windows.matrix import MATRIX, classify_goal

    goals = {
        "notify_approve": "show my pending approvals",
        "credentials": "open my saved credentials",
    }
    for task, goal in goals.items():
        entry = classify_goal(goal)
        assert entry is not None and entry.task == task, goal
    assert len(MATRIX) == 24


def test_matrix_wifi_surface_is_not_media_session():
    from friday.windows.matrix import BY_TASK

    # GSMTC is the media-session surface; its presence proves
    # nothing about WiFi/Bluetooth radios.
    assert "gsmtc" not in BY_TASK["wifi_bluetooth"].surfaces
    assert "gsmtc" in BY_TASK["media_control"].surfaces


def test_matrix_file_gui_route_uses_preferred_file_manager():
    from friday.windows.matrix import MATRIX

    for entry in MATRIX:
        assert "Explorer" not in entry.gui_route, entry.task


def test_matrix_backup_route_matches_implemented_export():
    from friday.windows.matrix import BY_TASK

    # export_profile writes a secret-stripped profile.toml at
    # mode 0600; there is no age-encrypted export in the tree.
    route = BY_TASK["backup_profile"].official_route.lower()
    assert "age-encrypted" not in route
    assert "secret-stripped" in route


def test_matrix_entry_human_lane_is_wired_not_dead_metadata():
    from friday.windows.matrix import (
        HumanLaneReason, WindowsPlanner)

    # credentials/install_app declare a potential human lane
    # (2FA / UAC). It must reach the route decision so ladder
    # exhaustion can pause for the human instead of failing.
    decision = WindowsPlanner().route("open my saved credentials")
    assert decision is not None
    assert decision.route in ("official", "gui")
    assert decision.human_lane.reason is HumanLaneReason.TWO_FACTOR
    assert decision.human_lane is not None
    assert decision.human_lane.reason is HumanLaneReason.TWO_FACTOR


def test_shell_readme_build_command_matches_canonical_installer():
    readme = (ROOT / "shell/README.md").read_text(encoding="utf-8")
    # bundle.active=false: a plain tauri build cannot produce
    # the NSIS installer + updater artifacts the README claimed.
    assert "npm run tauri build   # NSIS installer" not in readme
    assert "--no-bundle" in readme
    assert "packaging/installer.nsi" in readme
