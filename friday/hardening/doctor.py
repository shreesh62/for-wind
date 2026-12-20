"""Doctor / security-audit JSON (Stream F patch 1, Stream G).

One machine-readable health report aggregating checks JARVIS
already has: bind/auth posture, telemetry, toggles, audit-chain
verification, ability licence registry, background capability
report, installer signing status, offline drill. Mechanism shape
after DeskDive ``doctor --json`` (MIT-or-Apache) and OpenClaw
``security audit`` (MIT); original code, no code copied.

Pure function over injected facts so tests can flip exactly one
check at a time. Output never contains secret values: details are
run through the shared redactor and only booleans/counts/names of
checks are reported.

CLI:  python -m friday.hardening.doctor --json [--profile DIR]
      [--bind HOST] [--auth on|off] [--telemetry on|off]
Exit code 1 when any check fails, 0 otherwise (warns allowed).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def _check(name: str, status: str, detail: str) -> dict:
    from friday.secrets_text import redact
    return {"name": name, "status": status,
            "detail": redact(detail)[:300]}


def doctor_report(*, bind_host: str = "127.0.0.1",
                  auth_enabled: Optional[bool] = None,
                  telemetry_enabled: bool = False,
                  toggles: Optional[Dict[str, Any]] = None,
                  audit_path: Optional[Path] = None,
                  abilities: Optional[dict] = None,
                  background: Optional[list] = None,
                  installer_signed: Optional[bool] = None,
                  local_model: bool = False,
                  queue_available: bool = False) -> dict:
    """Aggregate existing checks into one JSON-serialisable dict.

    Every fact is injectable; defaults are the safe posture, and
    unknown facts report ``warn`` rather than pretending ``ok``.
    """
    checks = []

    if bind_host in LOOPBACK:
        checks.append(_check("bind", "ok",
                             f"loopback only ({bind_host})"))
    elif auth_enabled:
        checks.append(_check(
            "bind", "warn",
            f"non-loopback bind ({bind_host}) with auth enabled; "
            "confirm this exposure is intended"))
    else:
        checks.append(_check(
            "bind", "fail",
            f"non-loopback bind ({bind_host}) without auth; "
            "refusing this posture"))

    if auth_enabled is None:
        checks.append(_check(
            "auth", "warn",
            "auth state unknown to doctor; pass --auth or wire "
            "the panel fact in"))
    elif auth_enabled:
        checks.append(_check("auth", "ok", "API auth enabled"))
    elif bind_host in LOOPBACK:
        checks.append(_check(
            "auth", "warn",
            "auth disabled on loopback (explicit local-only "
            "opt-in); set a key before any remote access"))
    else:
        checks.append(_check("auth", "fail",
                             "auth disabled on a non-loopback bind"))

    checks.append(_check(
        "telemetry", "fail" if telemetry_enabled else "ok",
        "telemetry on: JARVIS posture is telemetry off"
        if telemetry_enabled else "telemetry off"))

    if toggles is None:
        checks.append(_check("toggles", "warn",
                             "toggle states not supplied"))
    else:
        enabled = sorted(k for k, v in toggles.items() if v)
        checks.append(_check(
            "toggles", "ok",
            f"{len(enabled)} toggles enabled: "
            + (", ".join(enabled) or "none")))

    if audit_path is not None and Path(audit_path).exists():
        from friday.hardening.core import verify_audit_chain
        audit = verify_audit_chain(Path(audit_path))
        checks.append(_check(
            "audit_chain", "ok" if audit.get("ok") else "fail",
            f"{audit.get('entries', 0)} entries; "
            + str(audit.get("detail", ""))))
    else:
        checks.append(_check("audit_chain", "warn",
                             "no audit trail found yet"))

    if abilities is None:
        try:
            from friday.abilities.registry import REJECTED
            abilities = {"rejected": REJECTED}
        except Exception:
            abilities = {}
    rejected = abilities.get("rejected", {}) if abilities else {}
    checks.append(_check(
        "ability_licences", "ok" if rejected else "warn",
        f"{len(rejected)} licence/owner-rejected abilities "
        "registered and refused"
        if rejected else
        "ability rejection registry empty or unavailable"))

    if background is None:
        try:
            from friday.human.background import capability_report
            background = capability_report()
        except Exception:
            background = []
    honest = [b for b in background
              if isinstance(b, dict) and b.get("feasible") in (False, "no")]
    checks.append(_check(
        "background_capabilities", "ok" if background else "warn",
        f"{len(background)} background capabilities reported, "
        f"{len(honest)} honestly infeasible (no fake background)"
        if background else "background capability report empty"))

    if installer_signed is None:
        checks.append(_check(
            "installer_signing", "warn",
            "installer signing status unknown; state it honestly "
            "in the release notes, never disable Smart App "
            "Control/SmartScreen to install"))
    elif installer_signed:
        checks.append(_check("installer_signing", "ok",
                             "installer signed"))
    else:
        checks.append(_check(
            "installer_signing", "warn",
            "installer unsigned: expect SmartScreen prompts; "
            "do not instruct disabling Smart App Control"))

    from friday.hardening.core import offline_drill
    drill = offline_drill(local_model=local_model,
                          queue_available=queue_available)
    checks.append(_check("offline_drill", "ok",
                         str(drill.get("summary", ""))))

    status = ("fail" if any(c["status"] == "fail" for c in checks)
              else "warn" if any(c["status"] == "warn"
                                 for c in checks) else "ok")
    return {"status": status, "checks": checks,
            "counts": {s: sum(1 for c in checks
                               if c["status"] == s)
                       for s in ("ok", "warn", "fail")}}


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="JARVIS doctor / security audit")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable output")
    parser.add_argument("--profile", default="",
                        help="profile dir (audit trail lookup)")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--auth", choices=("on", "off", "unknown"),
                        default="unknown")
    parser.add_argument("--telemetry", choices=("on", "off"),
                        default="off")
    parser.add_argument("--installer-signed",
                        choices=("yes", "no", "unknown"),
                        default="unknown")
    args = parser.parse_args(argv)
    audit = None
    if args.profile:
        audit = (Path(args.profile) / "repair"
                 / "repair-audit.jsonl")
    report = doctor_report(
        bind_host=args.bind,
        auth_enabled={"on": True, "off": False}.get(args.auth),
        telemetry_enabled=args.telemetry == "on",
        audit_path=audit,
        installer_signed={"yes": True, "no": False}.get(
            args.installer_signed))
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        for check in report["checks"]:
            print(f"[{check['status']:4s}] {check['name']}: "
                  f"{check['detail']}")
        print("status:", report["status"])
    return 1 if report["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
