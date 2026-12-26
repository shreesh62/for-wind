"""Install pinned agent-desktop 1.4.1 (Apache-2.0) for JARVIS.

Downloads the official npm tarball, verifies its sha512
integrity against vendor/agent-desktop/manifest.json, extracts
only the Windows x64 binary + its .sha256 sidecar, verifies
that hash, and places the exe in vendor/agent-desktop/.
No install scripts run.  --check only reports discovery.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor" / "agent-desktop"
MANIFEST = json.loads((VENDOR / "manifest.json").read_text(
    encoding="utf-8"))
TARBALL = ("https://registry.npmjs.org/agent-desktop/-/"
           f"agent-desktop-{MANIFEST['version']}.tgz")


def check() -> int:
    sys.path.insert(0, str(ROOT))
    from friday.human.agent_desktop import find_binary
    binary = find_binary(root=ROOT)
    print(json.dumps({"binary": binary,
                      "pinned": MANIFEST["version"]}))
    return 0 if binary else 1


def install() -> int:
    print(f"downloading {TARBALL}")
    with urllib.request.urlopen(TARBALL, timeout=120) as resp:
        blob = resp.read()
    digest = "sha512-" + base64.b64encode(
        hashlib.sha512(blob).digest()).decode()
    if digest != MANIFEST["npm_integrity"]:
        print("integrity mismatch; refusing", file=sys.stderr)
        return 1
    import io
    wanted = {
        f"package/bin/{MANIFEST['windows_binary']}",
        f"package/bin/{MANIFEST['windows_binary']}.sha256",
    }
    found = {}
    with tarfile.open(fileobj=io.BytesIO(blob),
                      mode="r:gz") as tar:
        for member in tar.getmembers():
            if member.name in wanted and member.isfile():
                found[member.name] = tar.extractfile(
                    member).read()
    if set(found) != wanted:
        print(f"tarball missing {wanted - set(found)}",
              file=sys.stderr)
        return 1
    exe = found[f"package/bin/{MANIFEST['windows_binary']}"]
    sidecar = found[
        f"package/bin/{MANIFEST['windows_binary']}.sha256"
    ].decode("utf-8", "replace").split()[0].lower()
    if hashlib.sha256(exe).hexdigest() != sidecar:
        print("exe sha256 mismatch; refusing", file=sys.stderr)
        return 1
    dest = VENDOR / MANIFEST["windows_binary"]
    dest.write_bytes(exe)
    print(json.dumps({"installed": str(dest),
                      "version": MANIFEST["version"],
                      "sha256": sidecar}))
    return 0


if __name__ == "__main__":
    raise SystemExit(
        check() if "--check" in sys.argv else install())
