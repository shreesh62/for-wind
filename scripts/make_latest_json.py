"""Generate the Tauri updater manifest (latest.json).

The manifest is only as honest as its signature: this script
never signs anything and never invents a signature. It takes
the .sig produced by `tauri signer sign` with the owner's
private key (which never enters git) and refuses to emit a
manifest that friday.shell.validate would reject: non-semver
version, non-https or placeholder URL, missing/malformed
minisign signature.

Usage:
  python scripts/make_latest_json.py --version 0.2.0 \
      --url https://github.com/shreesh62/for-wind/releases/download/v0.2.0/Jarvis-Setup.exe \
      --sig-file Jarvis-Setup.exe.sig --notes "fixes" \
      --out latest.json
Publish latest.json beside the installer + .sig in the
GitHub release the updater endpoint points at.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Strict semver, identical to friday.shell.validate: the
# updater's parser refuses leading zeros / empty prerelease
# identifiers, so the generator must too.
_SEMVER = re.compile(
    r"^(0|[1-9]\d{0,9})\.(0|[1-9]\d{0,9})\.(0|[1-9]\d{0,9})"
    r"(?:-(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")


def build_manifest(*, version: str, url: str, signature: str,
                   notes: str = "", pub_date: str = "") -> dict:
    """Validated latest.json dict, or ValueError.

    Validation is delegated to friday.shell.validate so the
    generator and the shell validator can never drift: a
    manifest this emits is one the updater config accepts.
    """
    if not isinstance(version, str) or len(version) > 128 \
            or not _SEMVER.match(version):
        raise ValueError(f"version must be semver: {version!r}")
    if not isinstance(notes, str) or len(notes) > 10000:
        raise ValueError(
            "notes must be text of at most 10000 characters; "
            "refusing to silently drop or bloat them")
    if isinstance(signature, str) and len(signature) > 16384:
        raise ValueError(
            "signature implausibly large for a minisign .sig; "
            "refusing to embed it in latest.json")
    if not isinstance(signature, str) or not signature.strip():
        raise ValueError(
            "signature missing: sign the installer with the "
            "owner Tauri key first (tauri signer sign); this "
            "script never fabricates a signature")
    if pub_date:
        if not isinstance(pub_date, str):
            raise ValueError("pub_date must be an ISO-8601 string")
        try:
            parsed = datetime.fromisoformat(
                pub_date.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(
                f"pub_date must be ISO-8601: {pub_date!r}")
        if parsed.tzinfo is None:
            # A naive pub_date is ambiguous by the publisher's
            # UTC offset; the updater compares it against now.
            raise ValueError(
                f"pub_date must carry a timezone (e.g. "
                f"2026-01-01T00:00:00Z): {pub_date!r}")
        pub_date = parsed.astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    manifest = {
        "version": version,
        "notes": notes,
        "pub_date": pub_date or datetime.now(
            timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": {
            "windows-x86_64": {
                "url": url,
                "signature": signature.strip(),
            },
        },
    }
    from friday.shell.validate import validate_latest_json
    problems = validate_latest_json(manifest)
    if problems:
        raise ValueError(
            "refusing to emit invalid latest.json: "
            + "; ".join(problems))
    return manifest


def write_manifest(manifest: dict, out: Path) -> Path:
    """Atomic write; never through a symlink."""
    out = Path(out)
    if out.is_symlink():
        raise OSError(f"{out} is a symlink; refusing to write "
                      "through it")
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out.parent), prefix=".latest.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(manifest, indent=2) + "\n")
        tmp.replace(out)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--sig-file", required=True,
                        help="Tauri .sig file from the owner key")
    parser.add_argument("--notes", default="")
    parser.add_argument("--pub-date", default="")
    parser.add_argument("--out", default="latest.json")
    args = parser.parse_args()
    sig_path = Path(args.sig_file)
    if sig_path.is_symlink() or not sig_path.is_file():
        print(f"signature file not found: {sig_path}",
              file=sys.stderr)
        return 1
    # Bounded read: a .sig is a few hundred bytes; an unbounded
    # read of a wrong/huge file must not load it into memory
    # (or into the manifest).
    try:
        with sig_path.open("rb") as fh:
            raw_sig = fh.read(65537)
    except OSError as exc:
        print(f"signature file unreadable: {exc}", file=sys.stderr)
        return 1
    if len(raw_sig) > 65536:
        print("signature file implausibly large (>64KiB); "
              "refusing", file=sys.stderr)
        return 1
    try:
        signature = raw_sig.decode("utf-8").strip()
    except UnicodeDecodeError:
        print("signature file is not UTF-8 text", file=sys.stderr)
        return 1
    try:
        manifest = build_manifest(
            version=args.version, url=args.url,
            signature=signature, notes=args.notes,
            pub_date=args.pub_date)
        out = write_manifest(manifest, Path(args.out))
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"wrote {out} for JARVIS {manifest['version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
