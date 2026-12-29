"""Exported-video verification: probe + frames + audio + text.

The CapCut UI claiming "export complete" is never evidence.
This module judges the exported file itself, locally, with
ffprobe/ffmpeg (user-installed external tools, never bundled --
same licence posture as abilities.MediaAdapter) + Pillow +
stdlib ``wave``. No model, no network, no new dependency.

Checks (each measured, each pass/fail in the verdict):
- container/streams: duration in range, video codec/size/fps,
  audio stream present when expected, minimum file size;
- frames at named times: dominant colour nearest a prototype
  with margin (split/delete/trim/transition proof), and
  forbidden colours absent at probed times;
- text: near-white pixel cluster in the centre region of a
  probed frame (and OCR text when the caller supplies it --
  OCR itself stays the caller's surface concern);
- audio: RMS windows (half-volume proof is a ratio, not a
  slider position), silence floor, zero-crossing rate so
  segment order (440Hz before 880Hz) is measured, not assumed;
- watermark/outro: last-frame colour must be the expected
  tail colour, not an outro card.

A missing ffmpeg/ffprobe is a refusal-shaped verdict
(``ok=False`` with the reason), never a silent pass.
"""
from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from xml.sax.saxutils import escape as _xml_escape
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from friday.verdict import is_finite_number as _finite_number

# Colour prototypes (mean-RGB nearest neighbour). Solid-colour
# test media lands near these; real footage is judged only at
# caller-chosen probe times with a stated margin.
PROTOTYPES: Dict[str, Tuple[int, int, int]] = {
    "red": (255, 0, 0), "green": (0, 200, 0),
    "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "magenta": (255, 0, 255), "cyan": (0, 255, 255),
    "white": (255, 255, 255), "black": (0, 0, 0),
    "orange": (255, 140, 0),
}

Runner = Callable[[List[str]], Tuple[int, str, str]]

logger = logging.getLogger(__name__)
last_media_error: str = ""


def _safe_codec(value) -> str:
    if not isinstance(value, str):
        return ""
    codec = value.strip().lower()[:32]
    return codec if codec in (
        "h264", "hevc", "h265", "vp8", "vp9", "av1", "mpeg4",
        "mpeg2video", "aac", "mp3", "opus", "vorbis", "flac",
        "pcm_s16le") else ""


def _safe_expect_text(value) -> str:
    if not isinstance(value, str) or not value:
        return ""
    try:
        from friday.secrets_text import contains_secret, redact
        if contains_secret(value[:2000]):
            return ""
        return redact(value[:2000])[:500]
    except Exception:
        return ""

# ------------------------------------------------- ffmpeg font handling
# Windows ffmpeg builds ship fontconfig with no default config
# file ("Fontconfig error: Cannot load default config file:
# (null)") and no font database, so drawtext without an explicit
# fontfile fails there even though it works on Linux.  Never rely
# on fontconfig defaults: discover a real font file on disk and
# hand ffmpeg a minimal generated fontconfig when the machine
# has none that exists.

_FONT_NAMES = (
    # Windows system fonts (bold first: overlay text).
    "arialbd.ttf", "segoeuib.ttf", "calibrib.ttf",
    "tahomabd.ttf", "verdanab.ttf", "arial.ttf", "segoeui.ttf",
    "calibri.ttf", "tahoma.ttf", "verdana.ttf",
    # macOS.
    "Arial Bold.ttf", "Arial.ttf", "Helvetica.ttc",
    # Linux.
    "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf",
    "NotoSans-Bold.ttf", "DejaVuSans.ttf",
    "LiberationSans-Regular.ttf", "NotoSans-Regular.ttf",
)


def _font_dirs(env) -> List[Path]:
    dirs: List[Path] = []
    for var in ("WINDIR", "SystemRoot"):
        if env.get(var):
            dirs.append(Path(env[var]) / "Fonts")
    if env.get("LOCALAPPDATA"):
        dirs.append(Path(env["LOCALAPPDATA"]) / "Microsoft"
                    / "Windows" / "Fonts")
    dirs += [Path("/System/Library/Fonts/Supplemental"),
             Path("/System/Library/Fonts"),
             Path("/Library/Fonts"),
             Path("/usr/share/fonts/truetype/dejavu"),
             Path("/usr/share/fonts/truetype/liberation"),
             Path("/usr/share/fonts/truetype/noto"),
             Path("/usr/share/fonts"),
             Path("/usr/local/share/fonts")]
    home = env.get("USERPROFILE") or env.get("HOME")
    if home:
        dirs += [Path(home) / ".local" / "share" / "fonts",
                 Path(home) / ".fonts",
                 Path(home) / "Library" / "Fonts"]
    seen, unique = set(), []
    for d in dirs:
        if str(d) not in seen:
            seen.add(str(d))
            unique.append(d)
    return unique


def find_drawtext_font(env=None) -> Optional[Path]:
    """A real sans font file for ffmpeg drawtext, or None.

    Order: ``JARVIS_FONT_FILE`` override, known bold/regular
    sans names in the platform font dirs (Windows ``%WINDIR%``
    / per-user Fonts, macOS, Linux), then any bold sans TTF/OTF
    under those dirs.  Directory discovery is env-driven, not
    ``sys.platform``-gated, so a Windows layout is found (and
    testable) wherever those variables point at real fonts."""
    env = os.environ if env is None else env
    override = env.get("JARVIS_FONT_FILE")
    if override and Path(override).is_file():
        return Path(override)
    dirs = [d for d in _font_dirs(env) if d.is_dir()]
    for name in _FONT_NAMES:
        for d in dirs:
            candidate = d / name
            if candidate.is_file():
                return candidate
    found: List[Path] = []
    for d in dirs:
        for pattern in ("*.ttf", "*.otf"):
            try:
                for scanned, cand in enumerate(d.rglob(pattern)):
                    if scanned >= 20000 or len(found) >= 512:
                        break
                    if cand.is_file():
                        found.append(cand)
            except OSError as exc:
                logger.warning("font scan failed (%s)",
                               type(exc).__name__)
                continue
    if not found:
        return None

    def rank(p: Path):
        low = p.name.lower()
        return (0 if "sans" in low else 1,
                0 if "bold" in low else 1,
                str(p))

    return sorted(found, key=rank)[0]


def ffmpeg_filter_value(value) -> str:
    """Quote one literal value as an ffmpeg filter option value.

    Two parser layers apply: the filter-graph layer splits on
    ``:``/``;``/``,`` and treats ``\\`` as an escape, and the
    option-value layer re-parses the result.  A bare ``\\'``
    inside single quotes therefore does not survive as an
    apostrophe (verified against real ffmpeg 9.1: it fails or
    renders different text).  The spelling that round-trips is
    close-quote, triple-backslash-escaped quote, reopen-quote.
    """
    text = str(value).replace("\\", "\\\\").replace(":", "\\:")
    text = text.replace("'", "'\\\\\\''")
    return f"'{text}'"


def ffmpeg_filter_path(path) -> str:
    """Quote a filesystem path as an ffmpeg filter option value.

    Forward slashes (Windows accepts them, and a backslash would
    be eaten as a filter escape), an escaped drive colon and
    single quotes around the value parse on every platform
    (verified against real ffmpeg)."""
    return ffmpeg_filter_value(str(path).replace("\\", "/"))


def drawtext_filter(font, text) -> str:
    """A drawtext filter head rendering ``text`` literally.

    ``expansion=none`` is load-bearing: without it drawtext
    treats ``%`` as an expansion introducer, so ordinary text
    like "100% done" fails the whole export ("Stray %") and
    "%{localtime}" would render a timestamp instead of the
    dictated words."""
    return (f"drawtext=fontfile={ffmpeg_filter_path(font)}"
            f":text={ffmpeg_filter_value(text)}"
            ":expansion=none")


_fontconfig_dir = None


def _private_fontconfig_dir() -> Path:
    """Per-process private fontconfig dir (prod3-d).

    The old predictable ``<temp>/jarvis-fontconfig/fonts.conf``
    was written through whatever sat there: a pre-planted
    symlink redirected the write, and a planted config was
    handed to ffmpeg as ours. mkdtemp is private and unique.
    """
    global _fontconfig_dir
    if _fontconfig_dir is None or not Path(_fontconfig_dir).is_dir():
        _fontconfig_dir = Path(tempfile.mkdtemp(
            prefix="jarvis-fontconfig-"))
    return Path(_fontconfig_dir)


def ffmpeg_env(env=None) -> Dict[str, str]:
    """Environment for ffmpeg/ffprobe subprocesses.

    Scrubbed allowlist (prod3-d): ffmpeg parses untrusted
    media, so JARVIS provider keys never ride into it. If
    ``FONTCONFIG_FILE`` already points at a real file, or a
    system default config exists (typical Linux), it is
    respected. Otherwise (typical Windows) a minimal
    fonts.conf naming the real font dirs is generated in a
    private temp dir. Failure to write it is not fatal:
    callers pass an explicit ``fontfile=`` anyway."""
    from friday.bounded_subprocess import scrubbed_env
    source = dict(os.environ if env is None else env)
    result = scrubbed_env(
        source, extra_keep=("FONTCONFIG_FILE", "FONTCONFIG_PATH",
                            "JARVIS_FONT_FILE"))
    configured = result.get("FONTCONFIG_FILE")
    if configured and Path(configured).is_file():
        return result
    if not configured and sys.platform != "win32" \
            and Path("/etc/fonts/fonts.conf").is_file():
        return result
    try:
        base = _private_fontconfig_dir()
        cache = base / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        dirs = [d for d in _font_dirs(source) if d.is_dir()]
        font = find_drawtext_font(source)
        if font is not None and font.parent not in dirs:
            dirs.insert(0, font.parent)
        body = "".join(
            f"<dir>{_xml_escape(str(d))}</dir>" for d in dirs)
        conf = base / "fonts.conf"
        conf.write_text(
            '<?xml version="1.0"?>\n<fontconfig>'
            + body
            + f"<cachedir>{_xml_escape(str(cache))}</cachedir>"
            "</fontconfig>\n", encoding="utf-8")
        result["FONTCONFIG_FILE"] = str(conf)
    except OSError as exc:
        # Explicit fontfile= fallback covers callers; record.
        logger.warning("fontconfig write failed (%s)",
                       type(exc).__name__)
    return result


def _default_runner(argv: List[str]) -> Tuple[int, str, str]:
    # Bounded streaming: ffprobe JSON is capped, ffmpeg's
    # verbose stderr keeps its tail (where the error is)
    # without buffering a whole encode log in RAM, and a
    # timeout reaps the tree.
    from friday.bounded_subprocess import run_bounded
    proc = run_bounded(
        argv, timeout_s=180, max_stdout_chars=4_000_000,
        max_stderr_chars=262144, stderr_tail=True,
        env=ffmpeg_env(), eof_grace_s=0.1)
    if proc.timed_out:
        raise subprocess.TimeoutExpired(argv, 180)
    code = proc.returncode if proc.returncode is not None else -1
    return code, proc.stdout, proc.stderr


@dataclass
class MediaInfo:
    path: str
    ok: bool = False
    duration_s: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    audio_codec: str = ""
    has_audio: bool = False
    bytes: int = 0
    error: str = ""

    def to_dict(self) -> dict:
        return dict(vars(self))


def probe_media(path, *, runner: Optional[Runner] = None,
                which: Callable[[str], Optional[str]] = shutil.which,
                ) -> MediaInfo:
    """ffprobe one file. Never raises for a bad/missing file or
    missing ffprobe: the verdict carries the reason."""
    p = Path(path)
    info = MediaInfo(path=str(p))
    if not p.is_file():
        info.error = f"no file at {p}"
        return info
    info.bytes = p.stat().st_size
    if info.bytes == 0:
        info.error = f"empty file at {p}"
        return info
    if which("ffprobe") is None:
        info.error = ("ffprobe not installed; user-installed "
                      "FFmpeg required, not silently installed")
        return info
    run = runner or _default_runner
    try:
        code, out, err = run([
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_format", "-show_streams", str(p)])
    except Exception as exc:  # noqa: BLE001
        from friday.exc_note import exc_note
        info.error = "ffprobe failed to run: " + exc_note(exc)
        return info
    if isinstance(code, bool) or not isinstance(code, int) \
            or code != 0:
        from friday.secrets_text import redact
        info.error = ("ffprobe failed: "
                      + (redact(err[:2000])[:300]
                         if isinstance(err, str) else ""))
        return info
    try:
        data = json.loads(out or "{}")
        if not isinstance(data, dict):
            raise ValueError("probe output is not an object")
    except ValueError as exc:
        info.error = (f"ffprobe returned unparseable JSON "
                      f"({type(exc).__name__})")
        return info
    fmt = data.get("format") if isinstance(
        data.get("format"), dict) else {}
    def _duration(value):
        # ffprobe emits duration as a numeric string; a bool or
        # non-numeric string is corrupt, never 1s/parsed success.
        if isinstance(value, bool):
            return 0.0
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError:
                return 0.0
        if not isinstance(value, (int, float)):
            return 0.0
        try:
            value = float(value)
        except OverflowError:
            return 0.0
        return value if math.isfinite(value) and value > 0 else 0.0
    info.duration_s = _duration(fmt.get("duration"))
    streams = data.get("streams")
    for stream in (streams[:64]
                   if isinstance(streams, list) else []):
        if not isinstance(stream, dict):
            continue
        kind = stream.get("codec_type")
        if kind == "video" and not info.video_codec:
            info.video_codec = _safe_codec(
                stream.get("codec_name"))
            for attr in ("width", "height"):
                raw_v = stream.get(attr)
                value = raw_v if isinstance(raw_v, int) and \
                    not isinstance(raw_v, bool) else 0
                setattr(info, attr, max(0, min(100000, value)))
            info.fps = _parse_rate(
                stream.get("avg_frame_rate")
                or stream.get("r_frame_rate"))
            if not info.duration_s:
                info.duration_s = _duration(stream.get("duration"))
        elif kind == "audio" and not info.audio_codec:
            info.audio_codec = _safe_codec(
                stream.get("codec_name"))
            info.has_audio = True
    info.ok = bool(info.video_codec
                   and math.isfinite(info.duration_s)
                   and info.duration_s > 0
                   and info.width > 0 and info.height > 0)
    if not info.ok and not info.error:
        info.error = "no video stream / zero duration in probe"
    return info


def _parse_rate(raw) -> float:
    text = str(raw or "").strip()
    if "/" in text:
        num, _, den = text.partition("/")
        try:
            rate = float(num) / float(den) if float(den) else 0.0
        except ValueError:
            return 0.0
        return rate if math.isfinite(rate) and rate > 0 else 0.0
    try:
        rate = float(text)
    except ValueError:
        return 0.0
    return rate if math.isfinite(rate) and rate > 0 else 0.0


# ------------------------------------------------------------ frames
def extract_frame(path, at_s: float, out_png, *,
                  runner: Optional[Runner] = None,
                  which: Callable[[str], Optional[str]] = shutil.which,
                  ) -> Optional[Path]:
    """One frame at ``at_s`` via ffmpeg seek. None on failure."""
    global last_media_error
    if not _finite_number(at_s) or at_s < 0:
        last_media_error = "frame time is not finite/non-negative"
        return None
    if which("ffmpeg") is None:
        last_media_error = "ffmpeg not installed"
        return None
    run = runner or _default_runner
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)  # stale frame is not evidence
    try:
        code, _o, _e = run([
            "ffmpeg", "-v", "error", "-ss", f"{max(0.0, at_s):.3f}",
            "-i", str(path), "-frames:v", "1", "-y", str(out)])
    except Exception as exc:  # noqa: BLE001
        from friday.exc_note import exc_note
        last_media_error = "ffmpeg failed to run: " + exc_note(exc)
        logger.warning("video_verify %s", last_media_error)
        out.unlink(missing_ok=True)
        return None
    if isinstance(code, bool) or not isinstance(code, int) \
            or code != 0 or not out.is_file() \
            or out.stat().st_size == 0:
        last_media_error = "ffmpeg failed or empty output"
        logger.warning("video_verify %s", last_media_error)
        out.unlink(missing_ok=True)
        return None
    return out


def frame_stats(png_path) -> dict:
    """Mean RGB, nearest prototype + margin, centre near-white
    fraction (text cluster signal). Downsamples large frames."""
    from PIL import Image
    with Image.open(png_path) as img:
        if img.size[0] * img.size[1] > 100_000_000:
            raise ValueError("frame too large to verify")
        rgb = img.convert("RGB")
        w, h = rgb.size
        small = rgb.resize((min(w, 320), max(1, min(320, int(
            h * min(w, 320) / max(1, w))))))
        get_px = getattr(small, "get_flattened_data", None) \
            or small.getdata
        px = list(get_px())
        sw, sh = small.size
    n = max(1, len(px))
    mean = tuple(sum(c[i] for c in px) / n for i in range(3))
    ranked = sorted(
        ((math.dist(mean, proto), name)
         for name, proto in PROTOTYPES.items()))
    # Centre region near-white fraction: default text sits
    # centre-frame; a solid colour frame scores ~0 there.
    cx0, cx1 = int(sw * 0.2), int(sw * 0.8)
    cy0, cy1 = int(sh * 0.3), int(sh * 0.7)
    centre = [px[y * sw + x]
              for y in range(cy0, cy1) for x in range(cx0, cx1)]
    white = sum(1 for r, g, b in centre
                if r > 235 and g > 235 and b > 235)
    return {
        "mean_rgb": [round(v, 1) for v in mean],
        "colour": ranked[0][1],
        "colour_distance": round(ranked[0][0], 1),
        "runner_up": ranked[1][1],
        "margin": round(ranked[1][0] - ranked[0][0], 1),
        "centre_white_fraction": round(
            white / max(1, len(centre)), 5),
        "width": w, "height": h,
    }


# ------------------------------------------------------------- audio
def decode_wav(path, out_wav, *, runner: Optional[Runner] = None,
               which: Callable[[str], Optional[str]] = shutil.which,
               sample_rate: int = 16000) -> Optional[Path]:
    global last_media_error
    if isinstance(sample_rate, bool) or not isinstance(
            sample_rate, int) or not 1000 <= sample_rate <= 192000:
        last_media_error = "sample rate outside 1000..192000"
        return None
    if which("ffmpeg") is None:
        last_media_error = "ffmpeg not installed"
        return None
    run = runner or _default_runner
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)  # stale audio is not evidence
    try:
        code, _o, _e = run([
            "ffmpeg", "-v", "error", "-i", str(path), "-vn",
            "-ac", "1", "-ar", str(sample_rate),
            "-c:a", "pcm_s16le", "-y", str(out)])
    except Exception as exc:  # noqa: BLE001
        from friday.exc_note import exc_note
        last_media_error = "ffmpeg failed to run: " + exc_note(exc)
        logger.warning("video_verify %s", last_media_error)
        out.unlink(missing_ok=True)
        return None
    if isinstance(code, bool) or not isinstance(code, int) \
            or code != 0 or not out.is_file() \
            or out.stat().st_size == 0:
        last_media_error = "ffmpeg failed or empty output"
        logger.warning("video_verify %s", last_media_error)
        out.unlink(missing_ok=True)
        return None
    return out


def wav_window_stats(wav_path, start_s: float, end_s: float) -> dict:
    """RMS (dBFS), peak, zero-crossing rate over one window."""
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        width = wf.getsampwidth()
        channels = wf.getnchannels()
        total = wf.getnframes()
        if any(not _finite_number(v)
               for v in (start_s, end_s)) or rate <= 0 or \
                channels <= 0 or channels > 64:
            return {"rms_dbfs": -120.0, "peak": 0.0,
                    "zero_crossings_per_s": 0.0, "samples": 0,
                    "error": "invalid wav window"}
        lo = max(0, int(start_s * rate))
        hi = min(total, int(end_s * rate),
                 lo + rate * 3600)
        if hi <= lo:
            return {"rms_dbfs": -120.0, "peak": 0.0,
                    "zero_crossings_per_s": 0.0, "samples": 0}
        wf.setpos(lo)
        raw = wf.readframes(hi - lo)
    if width != 2:
        return {"rms_dbfs": -120.0, "peak": 0.0,
                "zero_crossings_per_s": 0.0, "samples": 0,
                "error": f"expected 16-bit WAV, got {width * 8}-bit"}
    import array
    samples = array.array("h")
    samples.frombytes(raw[:len(raw) - (len(raw) % 2)])
    if channels > 1:
        samples = samples[::channels]
    n = len(samples)
    if not n:
        return {"rms_dbfs": -120.0, "peak": 0.0,
                "zero_crossings_per_s": 0.0, "samples": 0}
    mean_sq = sum(float(s) * s for s in samples) / n
    rms = math.sqrt(mean_sq) / 32768.0
    crossings = sum(1 for a, b in zip(samples, samples[1:])
                    if (a < 0) != (b < 0))
    seconds = n / float(rate)
    return {
        "rms": round(rms, 5),
        "rms_dbfs": round(20 * math.log10(rms), 2) if rms > 0
        else -120.0,
        "peak": round(max(abs(s) for s in samples) / 32768.0, 4),
        "zero_crossings_per_s": round(crossings / seconds, 1)
        if seconds else 0.0,
        "samples": n,
    }


# ----------------------------------------------------------- verdict
@dataclass
class ExportExpectation:
    duration_min_s: float = 0.0
    duration_max_s: float = 0.0      # 0 = unbounded above
    width: int = 0                   # 0 = any
    height: int = 0
    fps: float = 0.0                 # 0 = any
    fps_tolerance: float = 0.6
    video_codec: str = ""            # "" = any (h264 expected)
    require_audio: bool = False
    min_bytes: int = 10_000
    # (time_s, colour_name) dominant-colour probes.
    colour_probes: List[Tuple[float, str]] = field(
        default_factory=list)
    # Colours that must NOT dominate at any colour-probe time.
    forbidden_colours: List[str] = field(default_factory=list)
    # Text must be visible (centre white cluster) at this time.
    text_probe_s: Optional[float] = None
    text_min_white_fraction: float = 0.002
    ocr_text: str = ""               # caller-supplied OCR, if any
    expect_text: str = ""
    # ((a0,a1),(b0,b1),ratio_min,ratio_max): RMS(B)/RMS(A).
    audio_ratio: Optional[Tuple[Tuple[float, float],
                                Tuple[float, float],
                                float, float]] = None
    # ((start,end),min_hz,max_hz) dominant-tone windows via ZCR/2.
    tone_windows: List[Tuple[Tuple[float, float], float, float]] \
        = field(default_factory=list)
    tail_colour: str = ""            # last-frame colour (no outro)

    def to_dict(self) -> dict:
        def _num(value, default=0.0):
            return float(value) if _finite_number(value) else default
        def _int(value, default=0):
            return value if isinstance(value, int) \
                and not isinstance(value, bool) \
                and 0 <= value <= 10_000_000 else default
        probes = []
        # Checks past the cap / invalid checks must fail the
        # verdict, never silently drop out of it.
        dropped_check = False
        if isinstance(self.colour_probes, (list, tuple)):
            dropped_check = len(self.colour_probes) > 100
            for item in self.colour_probes[:100]:
                if isinstance(item, (list, tuple)) and len(item) == 2 \
                        and _finite_number(item[0]) \
                        and isinstance(item[1], str) \
                        and item[1] in PROTOTYPES:
                    probes.append([float(item[0]), item[1]])
                else:
                    probes.append([-1.0, "red"])  # invalid: must fail
        tones = []
        if isinstance(self.tone_windows, (list, tuple)):
            dropped_check = dropped_check \
                or len(self.tone_windows) > 100
            for item in self.tone_windows[:100]:
                if isinstance(item, (list, tuple)) and len(item) == 3 \
                        and isinstance(item[0], (list, tuple)) \
                        and len(item[0]) == 2 and all(
                            _finite_number(v) for v in (
                                item[0][0], item[0][1],
                                item[1], item[2])):
                    tones.append([[float(item[0][0]),
                                   float(item[0][1])],
                                  float(item[1]), float(item[2])])
                else:
                    tones.append([[-1.0, -1.0], 0.0, 0.0])
        forbidden = []
        if isinstance(self.forbidden_colours, (list, tuple)):
            dropped_check = dropped_check \
                or len(self.forbidden_colours) > 100
            for colour in self.forbidden_colours[:100]:
                if isinstance(colour, str) \
                        and colour in PROTOTYPES:
                    forbidden.append(colour)
                else:
                    dropped_check = True
        if dropped_check:
            probes.append([-1.0, "red"])  # invalid: must fail
        ratio = None
        if isinstance(self.audio_ratio, (list, tuple)) \
                and len(self.audio_ratio) == 4:
            try:
                a, b, lo, hi = self.audio_ratio
                vals = [a[0], a[1], b[0], b[1], lo, hi]
                if all(_finite_number(v) for v in vals):
                    ratio = [[float(a[0]), float(a[1])],
                             [float(b[0]), float(b[1])],
                             float(lo), float(hi)]
            except Exception:
                ratio = [[-1.0, -1.0], [-1.0, -1.0], 0.0, 0.0]
        elif self.audio_ratio:
            ratio = [[-1.0, -1.0], [-1.0, -1.0], 0.0, 0.0]
        return {
            "duration_min_s": _num(self.duration_min_s),
            "duration_max_s": _num(self.duration_max_s),
            "width": _int(self.width), "height": _int(self.height),
            "fps": _num(self.fps),
            "fps_tolerance": _num(self.fps_tolerance, 0.6),
            "video_codec": _safe_codec(self.video_codec)
            or ("__invalid__" if self.video_codec else ""),
            "require_audio": self.require_audio is True,
            "min_bytes": _int(self.min_bytes, 10_000),
            "colour_probes": probes,
            "forbidden_colours": forbidden,
            "text_probe_s": (_num(self.text_probe_s, -1.0)
                             if self.text_probe_s is not None
                             else None),
            "text_min_white_fraction": _num(
                self.text_min_white_fraction, 0.002),
            "ocr_text": _safe_expect_text(self.ocr_text),
            "expect_text": _safe_expect_text(self.expect_text),
            "audio_ratio": ratio,
            "tone_windows": tones,
            "tail_colour": self.tail_colour
            if isinstance(self.tail_colour, str)
            and self.tail_colour in PROTOTYPES
            else ("__invalid__" if self.tail_colour else ""),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ExportExpectation":
        exp = cls()
        if not isinstance(data, dict):
            return exp
        dropped_check = len(data) > 64
        for key, value in list(data.items())[:64]:
            if not hasattr(exp, key):
                continue
            def _num(v):
                try:
                    return float(v) if not isinstance(v, bool) \
                        and isinstance(v, (int, float)) and \
                        math.isfinite(float(v)) else None
                except OverflowError:
                    return None
            if key == "colour_probes":
                probes = []
                if isinstance(value, (list, tuple)):
                    dropped_check = dropped_check \
                        or len(value) > 100
                    for item in value[:100]:
                        if isinstance(item, (list, tuple)) \
                                and len(item) == 2 \
                                and _num(item[0]) is not None \
                                and isinstance(item[1], str):
                            probes.append((_num(item[0]),
                                           item[1][:32]))
                        else:
                            dropped_check = True
                value = probes
            elif key == "tone_windows":
                windows = []
                if isinstance(value, (list, tuple)):
                    dropped_check = dropped_check \
                        or len(value) > 100
                    for item in value[:100]:
                        if isinstance(item, (list, tuple)) \
                                and len(item) == 3 \
                                and isinstance(item[0], (list, tuple)) \
                                and len(item[0]) == 2 and all(
                                    _num(v) is not None for v in
                                    (item[0][0], item[0][1],
                                     item[1], item[2])):
                            windows.append(((_num(item[0][0]),
                                             _num(item[0][1])),
                                            _num(item[1]),
                                            _num(item[2])))
                        else:
                            dropped_check = True
                value = windows
            elif key == "audio_ratio" and value:
                try:
                    a, b, lo, hi = value
                    vals = [_num(v) for v in
                            (a[0], a[1], b[0], b[1], lo, hi)]
                    value = ((vals[0], vals[1]), (vals[2], vals[3]),
                             vals[4], vals[5]) \
                        if all(v is not None for v in vals) else \
                        ((-1.0, -1.0), (-1.0, -1.0), 0.0, 0.0)
                except (TypeError, ValueError, IndexError):
                    value = ((-1.0, -1.0), (-1.0, -1.0), 0.0, 0.0)
            if key == "require_audio":
                value = value is True
            elif key in ("duration_min_s", "duration_max_s", "fps",
                         "fps_tolerance", "text_min_white_fraction",
                         "text_probe_s"):
                if value is not None and not _finite_number(value):
                    continue
            elif key == "video_codec":
                value = _safe_codec(value) or (
                    "__invalid__" if value else "")
            elif key in ("ocr_text", "expect_text"):
                value = _safe_expect_text(value)
            elif key == "tail_colour":
                value = value if isinstance(value, str) \
                    and value in PROTOTYPES else (
                        "__invalid__" if value else "")
            elif key in ("width", "height", "min_bytes"):
                if isinstance(value, bool) or not isinstance(
                        value, int) or value < 0:
                    continue
            elif key == "forbidden_colours":
                if isinstance(value, (list, tuple)):
                    dropped_check = dropped_check \
                        or len(value) > 100
                    kept = []
                    for colour in value[:100]:
                        if isinstance(colour, str) \
                                and colour in PROTOTYPES:
                            kept.append(colour)
                        else:
                            dropped_check = True
                    value = kept
                else:
                    # Wholly wrong type = absent field (pinned);
                    # only dropped items inside a list fail.
                    value = []
            setattr(exp, key, value)
        if dropped_check and (-1.0, "red") \
                not in exp.colour_probes:
            # A dropped/invalid requested check fails the
            # verdict instead of vanishing from it.
            exp.colour_probes = list(exp.colour_probes) \
                + [(-1.0, "red")]
        exp.text_min_white_fraction = max(
            0.0, min(1.0, exp.text_min_white_fraction)) \
            if isinstance(exp.text_min_white_fraction,
                          (int, float)) else 0.002
        exp.fps_tolerance = max(0.0, exp.fps_tolerance) \
            if isinstance(exp.fps_tolerance, (int, float)) else 0.6
        return exp


def verify_export(path, expect: Optional[ExportExpectation] = None,
                  *, runner: Optional[Runner] = None,
                  which: Callable[[str], Optional[str]] = shutil.which,
                  work_dir=None) -> dict:
    """Full verdict on an exported file. ``ok`` only if every
    requested check passes; measured values ride along so a
    failure says what the file actually is."""
    # Normalize direct/corrupt expectations through the same
    # strict shape as persisted ones.
    expect = ExportExpectation.from_dict(expect.to_dict()) \
        if isinstance(expect, ExportExpectation) \
        else ExportExpectation()
    checks: List[dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        from friday.secrets_text import redact
        clean = redact(detail[:2000])[:500] \
            if isinstance(detail, str) else ""
        checks.append({"name": name, "ok": ok is True,
                       "detail": clean})

    info = probe_media(path, runner=runner, which=which)
    check("probe", info.ok,
          info.error or f"{info.video_codec} "
          f"{info.width}x{info.height} {info.fps:.2f}fps "
          f"{info.duration_s:.2f}s audio={info.audio_codec or 'none'}")
    check("min_bytes", info.bytes >= expect.min_bytes,
          f"{info.bytes} bytes (min {expect.min_bytes})")
    if not info.ok:
        return _verdict(path, info, checks)
    if expect.duration_min_s or expect.duration_max_s:
        hi = expect.duration_max_s or float("inf")
        check("duration",
              expect.duration_min_s <= info.duration_s <= hi,
              f"{info.duration_s:.2f}s in "
              f"[{expect.duration_min_s:.2f}, "
              f"{hi if hi != float('inf') else 'inf'}]")
    if expect.width or expect.height:
        # 0 means "any" per dimension, as documented.
        check("resolution",
              (not expect.width or info.width == expect.width)
              and (not expect.height
                   or info.height == expect.height),
              f"{info.width}x{info.height} "
              f"(want {expect.width}x{expect.height})")
    if expect.fps:
        check("fps",
              abs(info.fps - expect.fps) <= expect.fps_tolerance,
              f"{info.fps:.2f}fps (want {expect.fps} "
              f"+/-{expect.fps_tolerance})")
    if expect.video_codec:
        check("video_codec",
              info.video_codec.lower()
              == expect.video_codec.lower(),
              f"{info.video_codec} (want {expect.video_codec})")
    if expect.require_audio is True:
        check("audio_stream", info.has_audio,
              info.audio_codec or "no audio stream")

    tmp = Path(work_dir) if work_dir else Path(
        tempfile.mkdtemp(prefix="jarvis-video-verify-"))
    try:
        expect.colour_probes = list(expect.colour_probes)[:100]
        expect.tone_windows = list(expect.tone_windows)[:100]
        frame_times = [t for t, _c in expect.colour_probes
                       if isinstance(t, (int, float))
                       and not isinstance(t, bool)
                       and math.isfinite(float(t)) and t >= 0]
        if expect.forbidden_colours and not expect.colour_probes:
            check("forbidden_colours", False,
                  "forbidden colours requested but no colour "
                  "probe times given; absence unproven")
        if expect.expect_text and expect.text_probe_s is None:
            _ocr_ok = bool(expect.ocr_text and
                           expect.expect_text.lower()
                           in expect.ocr_text.lower())
            check("text_visible", _ocr_ok,
                  "expected text "
                  + ("found in supplied OCR" if _ocr_ok else
                     "not proven: no text probe time and OCR "
                     "does not contain it"))
        if expect.text_probe_s is not None:
            frame_times.append(expect.text_probe_s)
        stats_by_time: Dict[float, dict] = {}
        for at in sorted(set(frame_times)):
            png = extract_frame(path, at, tmp / f"frame-{at:.2f}.png",
                                runner=runner, which=which)
            if png is None:
                stats_by_time[at] = {"error": "frame extraction failed"}
            else:
                try:
                    stats_by_time[at] = frame_stats(png)
                except Exception as exc:
                    from friday.exc_note import exc_note
                    stats_by_time[at] = {
                        "error": "frame read: " + exc_note(exc)}
        for at, colour in expect.colour_probes:
            if not isinstance(at, (int, float)) or isinstance(
                    at, bool) or not math.isfinite(float(at)) or at < 0:
                check("colour@invalid", False,
                      "colour probe time is not finite/non-negative")
                continue
            stats = stats_by_time.get(at) or {}
            if "error" in stats:
                check(f"colour@{at:.1f}s", False, stats["error"])
                continue
            check(f"colour@{at:.1f}s",
                  stats["colour"] == colour and stats["margin"] > 0,
                  f"dominant {stats['colour']} mean "
                  f"{stats['mean_rgb']} margin {stats['margin']} "
                  f"(want {colour})")
            for banned in expect.forbidden_colours:
                if stats["colour"] == banned:
                    check(f"forbidden@{at:.1f}s", False,
                          f"{banned} still dominates at {at:.1f}s")
        if expect.tail_colour:
            at = max(0.0, info.duration_s - 0.3)
            png = extract_frame(path, at, tmp / "frame-tail.png",
                                runner=runner, which=which)
            if png is None:
                check("tail_colour", False, "tail frame extraction failed")
            else:
                try:
                    stats = frame_stats(png)
                except Exception as exc:
                    from friday.exc_note import exc_note
                    check("tail_colour", False,
                          "tail frame read: " + exc_note(exc))
                    stats = None
                if stats is not None:
                    check("tail_colour",
                          stats["colour"] == expect.tail_colour,
                          f"last frame dominant {stats['colour']} "
                          f"(want {expect.tail_colour}; "
                          "outro/watermark?)")
        if expect.forbidden_colours and not expect.colour_probes:
            check("forbidden_colours", False,
                  "forbidden colours requested but no colour "
                  "probe times given; absence unproven")
        if expect.expect_text and expect.text_probe_s is None:
            _ocr_ok = bool(expect.ocr_text and
                           expect.expect_text.lower()
                           in expect.ocr_text.lower())
            check("text_visible", _ocr_ok,
                  "expected text "
                  + ("found in supplied OCR" if _ocr_ok else
                     "not proven: no text probe time and OCR "
                     "does not contain it"))
        if expect.text_probe_s is not None:
            _tp = expect.text_probe_s
            _tp_ok = isinstance(_tp, (int, float)) and \
                not isinstance(_tp, bool) and \
                math.isfinite(float(_tp)) and _tp >= 0
            stats = stats_by_time.get(_tp) or {} \
                if _tp_ok else {"error": "invalid text probe time"}
            ocr_ok = bool(expect.expect_text and expect.ocr_text
                          and expect.expect_text.lower()
                          in expect.ocr_text.lower())
            white = stats.get("centre_white_fraction", 0.0)
            check("text_visible",
                  "error" not in stats and (
                      ocr_ok or white
                      >= expect.text_min_white_fraction),
                  f"centre white fraction {white} "
                  f"(min {expect.text_min_white_fraction})"
                  + (f"; OCR contains {expect.expect_text!r}"
                     if ocr_ok else ""))
        if expect.audio_ratio or expect.tone_windows:
            wav = decode_wav(path, tmp / "audio.wav",
                             runner=runner, which=which)
            if wav is None:
                check("audio_decode", False,
                      "ffmpeg could not decode audio to WAV")
            else:
                if expect.audio_ratio:
                    (a, b, lo, hi) = expect.audio_ratio
                    sa = wav_window_stats(wav, a[0], a[1])
                    sb = wav_window_stats(wav, b[0], b[1])
                    ratio = (sb.get("rms", 0) / sa["rms"]
                             if sa.get("rms") else 0.0)
                    check("audio_ratio",
                          lo <= ratio <= hi
                          and sa["rms_dbfs"] > -40
                          and sb["rms_dbfs"] > -40,
                          f"RMS {a}={sa['rms_dbfs']}dBFS "
                          f"{b}={sb['rms_dbfs']}dBFS ratio "
                          f"{ratio:.2f} (want {lo}-{hi})")
                for (window, lo_hz, hi_hz) in expect.tone_windows:
                    stats = wav_window_stats(
                        wav, window[0], window[1])
                    tone = stats["zero_crossings_per_s"] / 2.0
                    check(f"tone@{window[0]:.0f}-{window[1]:.0f}s",
                          lo_hz <= tone <= hi_hz
                          and stats["rms_dbfs"] > -40,
                          f"~{tone:.0f}Hz {stats['rms_dbfs']}dBFS "
                          f"(want {lo_hz:.0f}-{hi_hz:.0f}Hz)")
        return _verdict(path, info, checks)
    finally:
        if not work_dir:
            # Extracted frames/audio are temp evidence;
            # a caller-supplied work_dir stays theirs.
            shutil.rmtree(tmp, ignore_errors=True)


def _verdict(path, info: MediaInfo, checks: List[dict]) -> dict:
    passed = sum(1 for c in checks if c["ok"])
    return {
        "ok": bool(checks) and passed == len(checks),
        "path": str(path),
        "media": info.to_dict(),
        "checks": checks,
        "checks_passed": passed,
        "checks_total": len(checks),
        "failed": [c["name"] for c in checks if not c["ok"]],
    }
