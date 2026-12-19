"""Ch 41 software domain: real edit/run/test composition, confined.

Edits stay inside the workspace root, commands are argv lists
(no shell), tests return evidence. Toggle/approval/kill are the
caller's gate; this domain refuses paths escaping the root.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, List


class SoftwareDomain:
    DEFERRED = False

    def __init__(self, registry: Any = None,
                 root: Path | None = None,
                 terminal_runner: Any = None) -> None:
        self.registry = registry
        self.root = Path(root or Path.cwd()).resolve()
        # Injected by the runtime (domains are composition
        # leaves and import no other friday modules).
        self.terminal_runner = terminal_runner

    def _confine(self, path: str) -> Path:
        target = (self.root / path).resolve()
        if self.root not in target.parents and target != self.root:
            raise ValueError(f"path escapes workspace: {path}")
        return target

    def status(self) -> dict:
        return {"domain": "software", "deferred": False,
                "verbs": ["edit", "run", "test"],
                "root": str(self.root)}

    def edit(self, path: str, content: str) -> dict:
        target = self._confine(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"ok": True, "path": str(target),
                "bytes": len(content.encode())}

    def run(self, argv: List[str], *, timeout_s: float = 60,
            approved: bool = False) -> dict:
        """Allowlisted terminal only: no free shell, env scrubbed,
        timeout kills the tree, output capped. Approval-class
        commands (tests, installs, writes) need approved=True
        from the caller's gate."""
        if not argv or any(not isinstance(a, str) for a in argv):
            return {"ok": False, "detail": "argv list required"}
        if self.terminal_runner is None:
            return {"ok": False, "classification": "refused",
                    "detail": "terminal runner not injected; "
                              "refusing unallowlisted execution"}
        result = self.terminal_runner.run(
            argv, approved=approved,
                            timeout_s=timeout_s)
        return {"ok": result.ok, "returncode": result.returncode,
                "stdout": result.stdout[-4000:],
                "stderr": result.stderr[-4000:],
                "classification": result.classification,
                "category": result.category,
                "detail": result.detail,
                "timed_out": result.timed_out}

    def test(self, targets: List[str] | None = None) -> dict:
        argv = [sys.executable, "-m", "pytest", "-q",
                *(targets or ["tests"])]
        return self.run(argv, timeout_s=600, approved=True)
