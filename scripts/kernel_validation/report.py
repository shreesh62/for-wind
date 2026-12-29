"""M13 — parity report generator (legacy vs kernel, deterministic).

Consumes the (legacy, kernel) :class:`ValidationEvidence` pairs from the runner
and produces a deterministic Markdown parity report plus a machine-readable
summary comparing the two paths across behavior, correctness, reliability,
performance, recovery quality, and determinism.

Two counting rules keep the numbers honest:

* **Skipped is never a pass.** Skipped pairs are excluded from the agreement
  denominator (they would trivially "agree") and never counted as passes.
* **Probe-backed scenarios are excluded from the parity arithmetic.** A fault
  probe actuates a real fault and its verdict is path-independent, so the runner
  mirrors that one verdict onto both rows. Counting those as "paths agree" would
  inflate parity with an agreement nobody measured. They are reported separately,
  with their assertions, as actuation evidence.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from scripts.kernel_validation.evidence import ValidationEvidence

Pair = Tuple[ValidationEvidence, ValidationEvidence]


def _is_probe(pair: Pair) -> bool:
    legacy, kernel = pair
    return bool(legacy.probe_id or kernel.probe_id)


def _validate_pairs(pairs):
    for legacy, kernel in pairs:
        for ev in (legacy, kernel):
            # Re-validate: duck-typed or post-construction
            # mutated evidence (pass beside an error) is not
            # a measured verdict to count.
            if not isinstance(ev, ValidationEvidence):
                raise ValueError(
                    "evidence pair is not ValidationEvidence")
            try:
                ValidationEvidence(
                    scenario_id=ev.scenario_id, path=ev.path,
                    result=ev.result, output=ev.output,
                    event_types=tuple(ev.event_types),
                    latency_ms=ev.latency_ms, error=ev.error,
                    probe_id=ev.probe_id,
                    assertions=tuple(ev.assertions),
                    truncated=ev.truncated)
            except Exception as exc:
                raise ValueError(
                    f"evidence record contradictory: {exc}"
                ) from None
        if legacy.probe_id != kernel.probe_id:
            raise ValueError("evidence pair probe mismatch")
        if legacy.scenario_id != kernel.scenario_id:
            raise ValueError(
                "evidence pair scenario mismatch: "
                f"{legacy.scenario_id!r} vs {kernel.scenario_id!r}")
        if legacy.probe_id and legacy.result != kernel.result:
            # A probe verdict is mirrored onto both rows; rows
            # that disagree are not one measured verdict.
            raise ValueError(
                "probe evidence mirror mismatch: "
                f"{legacy.result!r} vs {kernel.result!r}")
        if legacy.path != "legacy" or kernel.path != "kernel":
            raise ValueError(
                "evidence pair paths must be (legacy, kernel), got "
                f"({legacy.path!r}, {kernel.path!r})")


def _md(text) -> str:
    """Escape a value for a Markdown table/list cell."""
    return (str(text).replace("\\", "\\\\").replace("|", "\\|")
            .replace("`", "\\`").replace("<", "\\<")
            .replace("\r", " ").replace("\n", " "))


def summarize(pairs: List[Pair]) -> Dict[str, Any]:
    """Deterministic machine-readable summary of a validation run."""
    if isinstance(pairs, (str, bytes)) or pairs is None:
        raise ValueError("pairs must be an iterable of evidence pairs")
    pairs = list(pairs)
    if len(pairs) > 10000:
        raise ValueError("too many evidence pairs; refusing "
                         "a truncated summary")
    _validate_pairs(pairs)
    import unicodedata as _ud
    _ids = ["".join(
        c for c in _ud.normalize(
            "NFKD", legacy.scenario_id)
        if _ud.category(c) != "Cf").strip().lower()
        for legacy, _k in pairs]
    if len(_ids) != len(set(_ids)):
        raise ValueError("duplicate scenario evidence pairs")
    total = len(pairs)
    skipped = sum(1 for legacy, kernel in pairs
                  if "skipped" in (legacy.result, kernel.result))
    ran = total - skipped

    parity_pairs = [p for p in pairs if not _is_probe(p)]
    probe_pairs = [p for p in pairs if _is_probe(p)]

    both_pass = sum(
        1 for legacy, kernel in parity_pairs
        if legacy.result == "pass" and kernel.result == "pass"
    )
    # Agreement is measured only over scenarios that actually RAN and that were
    # measured on BOTH paths. Skipped pairs trivially agree; probe-backed pairs
    # mirror a single path-independent verdict. Either would inflate parity.
    agree = sum(
        1 for legacy, kernel in parity_pairs
        if "skipped" not in (legacy.result, kernel.result)
        and legacy.result == kernel.result
    )
    parity_ran = sum(
        1 for legacy, kernel in parity_pairs
        if "skipped" not in (legacy.result, kernel.result)
    )
    kernel_pass = sum(1 for _l, kernel in parity_pairs
                      if kernel.result == "pass")
    legacy_pass = sum(1 for legacy, _k in parity_pairs
                      if legacy.result == "pass")

    return {
        "total": total,
        "ran": ran,
        "skipped": skipped,
        "both_pass": both_pass,
        "paths_agree": agree,
        "parity_measured": parity_ran,
        "kernel_pass": kernel_pass,
        "legacy_pass": legacy_pass,
        "parity_rate": round(agree / parity_ran, 4) if parity_ran else 0.0,
        "probe_total": len(probe_pairs),
        "probe_pass": sum(1 for _l, k in probe_pairs if k.result == "pass"),
        "probe_fail": sum(1 for _l, k in probe_pairs if k.result == "fail"),
        "probe_skipped": sum(1 for _l, k in probe_pairs if k.result == "skipped"),
    }


def render_markdown(pairs: List[Pair]) -> str:
    """Deterministic Markdown parity report for identical inputs."""
    if isinstance(pairs, (str, bytes)) or pairs is None:
        raise ValueError("pairs must be an iterable of evidence pairs")
    pairs = list(pairs)
    s = summarize(pairs)
    lines: List[str] = []
    lines.append("# Kernel vs Legacy — Parity Report")
    lines.append("")
    lines.append(f"- Scenarios total: {s['total']}")
    lines.append(f"- Ran: {s['ran']}  |  Skipped (requires_live in DRY_RUN): {s['skipped']}")
    lines.append(f"- Legacy pass: {s['legacy_pass']}  |  Kernel pass: {s['kernel_pass']}")
    lines.append(
        f"- Paths agree: {s['paths_agree']}/{s['parity_measured']} dual-path scenarios"
        f"  |  Parity rate: {s['parity_rate']}"
    )
    if s["probe_total"]:
        lines.append(
            f"- Fault-actuation probes: {s['probe_total']} "
            f"(pass {s['probe_pass']} | fail {s['probe_fail']} | "
            f"skipped {s['probe_skipped']}) — excluded from the parity rate because a "
            "probe verdict is path-independent, not a two-path measurement"
        )
    lines.append("")

    lines.append("## Dual-path scenarios (goal text on both paths)")
    lines.append("")
    lines.append("| Scenario | Legacy | Kernel | Agree | Kernel latency (ms) |")
    lines.append("|---|---|---|---|---|")
    for legacy, kernel in pairs:
        if _is_probe((legacy, kernel)):
            continue
        agree = ("—" if "skipped" in (legacy.result, kernel.result)
                 else "✓" if legacy.result == kernel.result else "✗")
        lines.append(
            f"| {_md(legacy.scenario_id)} | {legacy.result} | {kernel.result} | {agree} "
            f"| {kernel.latency_ms:.1f} |"
        )
    lines.append("")

    # A failed scenario is only actionable with its reason. Without this a report
    # showing "fail" forced the reader to guess whether the cause was the kernel,
    # the legacy path, or the environment.
    failures = [
        (legacy, kernel) for legacy, kernel in pairs
        if not _is_probe((legacy, kernel))
        and (legacy.result == "fail" or kernel.result == "fail")
    ]
    if failures:
        lines.append("### Failure detail")
        lines.append("")
        for legacy, kernel in failures:
            lines.append(f"- **{_md(legacy.scenario_id)}**")
            for ev in (legacy, kernel):
                if ev.result != "fail":
                    continue
                reason = ev.error or ev.output or "(no reason recorded)"
                lines.append(f"  - {ev.path}: {_md(str(reason)[:400])}")
        lines.append("")

    probe_pairs = [p for p in pairs if _is_probe(p)]
    if probe_pairs:
        lines.append("## Fault-actuation probes (real fault / real gate)")
        lines.append("")
        lines.append("| Scenario | Probe | Verdict | Latency (ms) |")
        lines.append("|---|---|---|---|")
        for _legacy, kernel in probe_pairs:
            lines.append(
                f"| {_md(kernel.scenario_id)} | {_md(kernel.probe_id)} | {kernel.result} "
                f"| {kernel.latency_ms:.1f} |"
            )
        lines.append("")
        for _legacy, kernel in probe_pairs:
            lines.append(f"### {_md(kernel.scenario_id)} — {kernel.result}")
            lines.append("")
            if kernel.assertions:
                for assertion in kernel.assertions:
                    lines.append(f"- {_md(assertion)}")
            else:
                lines.append("- (no assertions recorded)")
            if kernel.error:
                lines.append("")
                lines.append(f"**Reason:** {_md(kernel.error)}")
            lines.append("")

    return "\n".join(lines)
