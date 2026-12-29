"""Suite14 fix holdouts (2026-12-28).

Suite14 at c8b51181: 1 failed / 66,006 passed. The sole
failure was crazy291 cibil 782: the secret digits appeared
coincidentally inside the history entry's float timestamp
(``...788.278251``), so ``secret not in str(runner.history)``
failed although stdout/history text were redacted. Short
numeric secrets can always collide with ts/duration digits
in a serialised dict. The terminal PII holdouts now assert
on text fields only (argv/stdout/stderr/detail/category),
the pattern crazy184/308 already used; these holdouts pin
that the text-field check still catches a real leak.
"""
from friday.terminal import TerminalRunner


def _text_fields(result, runner):
    data = result.to_dict()
    return str(
        [data.get(k) for k in
         ("argv", "stdout", "stderr", "detail", "category")]
        + [(h.get("argv"), h.get("detail"), h.get("category"))
           for h in runner.history])


def test_timestamp_digits_do_not_fake_a_leak(tmp_path):
    (tmp_path / "s.txt").write_text("cibil 782 end\n",
                                    encoding="utf-8")
    runner = TerminalRunner(tmp_path)
    result = runner.run(["cat", "s.txt"])
    assert result.ok is True
    assert "782" not in result.to_dict()["stdout"]
    # Force the exact suite14 coincidence: secret digits
    # inside numeric history fields only.
    runner.history[-1]["ts"] = 1766884788.278251
    runner.history[-1]["duration_s"] = 0.782
    assert "782" in str(runner.history)  # old check fails
    assert "782" not in _text_fields(result, runner)


def test_text_field_check_still_catches_real_leak(tmp_path):
    (tmp_path / "s.txt").write_text("cibil 782 end\n",
                                    encoding="utf-8")
    runner = TerminalRunner(tmp_path)
    result = runner.run(["cat", "s.txt"])
    runner.history[-1]["detail"] = "leaked 782 here"
    assert "782" in _text_fields(result, runner)
