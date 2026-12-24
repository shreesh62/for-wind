"""Generate the shell icon set from the orb's own colours.

There is no logo asset in the repo yet, and a Tauri bundle build
fails without `bundle.icon` files. This renders the same radial
gradient the orb window draws (shell/src/orb.html:
#bcd7ff -> #5b8cff at 55% -> #274b9f, highlight at 35%/35%) as a
transparent-background orb at the sizes Tauri expects, plus a
multi-size .ico for Windows. It is a generated stand-in, not
branding: when a real logo exists, replace the whole set with
`npm run tauri icon path/to/logo.png` and delete this script's
output. Deterministic: same PIL version, same bytes.

Usage: python shell/tools/make_icon.py [output-dir]
Default output dir: shell/src-tauri/icons/
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

from PIL import Image

# orb.html gradient stops: (position, RGB)
_STOPS = ((0.0, (0xBC, 0xD7, 0xFF)),
          (0.55, (0x5B, 0x8C, 0xFF)),
          (1.0, (0x27, 0x4B, 0x9F)))
# CSS radial-gradient(circle at 35% 35%, ...) sizes the gradient
# to the farthest corner; the orb div is a circle, so distance is
# normalised by the centre-to-edge radius and clamped at the rim.
_HIGHLIGHT = 0.35


def _colour(t: float):
    t = min(1.0, max(0.0, t))
    for (p0, c0), (p1, c1) in zip(_STOPS, _STOPS[1:]):
        if t <= p1:
            f = 0.0 if p1 == p0 else (t - p0) / (p1 - p0)
            return tuple(round(a + (b - a) * f)
                         for a, b in zip(c0, c1))
    return _STOPS[-1][1]


def render(size: int) -> Image.Image:
    """One orb at `size` px, supersampled 4x for a clean rim."""
    if isinstance(size, bool) or not isinstance(size, int) \
            or not 1 <= size <= 4096:
        raise ValueError("size must be an int in [1, 4096]")
    ss = 4
    big = size * ss
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    px = img.load()
    centre = big / 2.0
    radius = big / 2.0
    hx = hy = _HIGHLIGHT * big
    # Highlight-to-rim distance along the far diagonal, so the
    # dark stop lands on the rim opposite the highlight.
    span = math.hypot(big - hx, big - hy) * 0.72
    for y in range(big):
        for x in range(big):
            if math.hypot(x + 0.5 - centre, y + 0.5 - centre) \
                    > radius:
                continue
            t = math.hypot(x + 0.5 - hx, y + 0.5 - hy) / span
            px[x, y] = _colour(t) + (255,)
    return img.resize((size, size), Image.LANCZOS)


def main(argv) -> int:
    if (os.environ.get("FRIDAY_DRY_RUN") == "1" or os.environ.get("JARVIS_DRY_RUN") == "1"):
        print("[abort] FRIDAY_DRY_RUN=1: icon generation writes "
              "files; refusing under dry-run")
        return 2
    if len(argv) > 2:
        print("usage: make_icon.py [output-dir]")
        return 2
    out = Path(argv[1]) if len(argv) > 1 else (
        Path(__file__).resolve().parents[1]
        / "src-tauri" / "icons")
    out.mkdir(parents=True, exist_ok=True)
    pngs = {"32x32.png": 32, "128x128.png": 128,
            "128x128@2x.png": 256, "icon.png": 512}
    for name, size in pngs.items():
        render(size).save(out / name, format="PNG")
        print(f"wrote {out / name} ({size}x{size})")
    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    render(256).save(
        out / "icon.ico", format="ICO",
        sizes=[(s, s) for s in ico_sizes])
    print(f"wrote {out / 'icon.ico'} sizes={ico_sizes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
