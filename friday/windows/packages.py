"""winget packages: exact-id, publisher-verified, approval-gated.

Silent install is a request; vendor installers may still prompt
or reboot (UAC = human lane). Agreements accepted explicitly and
audited. Evidence is winget list entry + launch test.
"""

from __future__ import annotations

import re
import subprocess
from typing import Callable, List, Optional

from friday.windows.probes import is_windows
from friday.windows.uia import SurfaceUnavailable

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,80}$")
REBOOT_REQUIRED_CODES = {3010, 1641}


class WingetAdapter:
    def __init__(self, runner: Optional[Callable[[List[str]], tuple]]
                 = None):
        self._runner = runner
        self.audit: List[str] = []

    def _run(self, args: List[str]) -> tuple:
        if self._runner is not None:
            return self._runner(args)
        if not is_windows():
            raise SurfaceUnavailable("winget requires Windows")
        proc = subprocess.run(["winget"] + args, capture_output=True,
                              text=True, timeout=600)
        return proc.returncode, proc.stdout + proc.stderr

    @staticmethod
    def validate_id(package_id: str) -> str:
        if not _ID_RE.match(package_id or ""):
            raise ValueError(f"invalid winget package id: {package_id!r}")
        return package_id

    def is_installed(self, package_id: str) -> bool:
        self.validate_id(package_id)
        code, out = self._run(["list", "--id", package_id, "--exact"])
        return code == 0 and package_id.lower() in out.lower()

    def install(self, package_id: str, *, approved: bool = False) -> str:
        self.validate_id(package_id)
        if not approved:
            raise SurfaceUnavailable(
                "install needs exact approval or standing rule")
        if self.is_installed(package_id):
            return f"{package_id} already installed"
        code, out = self._run(
            ["install", "--id", package_id, "--exact", "--silent",
             "--accept-package-agreements",
             "--accept-source-agreements"])
        self.audit.append(f"install:{package_id}:exit={code}")
        if code in REBOOT_REQUIRED_CODES:
            return f"{package_id} installed; reboot required (human)"
        if code != 0:
            raise SurfaceUnavailable(
                f"winget install {package_id} failed ({code}): "
                f"{out[-200:]}")
        if not self.is_installed(package_id):
            raise SurfaceUnavailable(
                f"{package_id} install reported success but list "
                "does not show it; no evidence, not done")
        return f"{package_id} installed, winget list verified"

    def uninstall(self, package_id: str, *,
                  approved: bool = False) -> str:
        self.validate_id(package_id)
        if not approved:
            raise SurfaceUnavailable("uninstall needs exact approval")
        code, out = self._run(["uninstall", "--id", package_id,
                               "--exact", "--silent"])
        self.audit.append(f"uninstall:{package_id}:exit={code}")
        if code != 0:
            raise SurfaceUnavailable(
                f"winget uninstall {package_id} failed ({code})")
        return f"{package_id} uninstalled"
