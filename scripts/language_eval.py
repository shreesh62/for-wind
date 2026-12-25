#!/usr/bin/env python3
"""Language/script answer-quality eval (Stream A).

Corpus: tests/friday/conversation/language_corpus.py (53 answer
cases + 83 detection cases across English, roman Hinglish,
Devanagari Hindi, Devanagari + roman Marathi).

Default run is offline: detection + routing only, no keys, no
network. Live run needs an OpenAI-compatible free endpoint the
caller already has credentials for, supplied through a helper
module exposing ``call(method, path, body, timeout) ->
(status, latency_s, parsed_json)`` (the shape Muse's secure
connector helpers use; keys never enter this script):

    python scripts/language_eval.py --live --provider nvidia \
        --helper ~/path/to/nvidia_helper.py

The provider is explicit (--provider nvidia|openrouter), never
inferred from the helper's filename. OpenRouter runs need
explicit --en-model/--indic-model ids ending in :free; any
non-:free OpenRouter id is refused whatever the helper is
called.

Production routing is simulated: English -> Lightning, Indic ->
Super-VL, quality gate + one corrected retry, temperature 0.2,
max_tokens 320 (the ANSWER role budget). OpenRouter models must
end in :free and are sent data_collection=deny; this script
refuses paid ids. Personal data is never in the corpus.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests/friday/conversation"))

from language_corpus import ANSWER_CASES, DETECTION_CASES  # noqa: E402
from friday.conversation.answers import (  # noqa: E402
    answer_language_for, build_answer_messages,
    check_answer_quality, correction_instruction)
from friday.conversation.parser import detect_language, parse  # noqa: E402

EN_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
INDIC_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
PROVIDERS = ("nvidia", "openrouter")


def resolve_models(provider, en_model="", indic_model=""):
    """(en, indic) model ids for an explicit provider, or raise.

    OpenRouter: both ids must be given explicitly and end in
    :free (paid ids refused regardless of helper filename).
    NVIDIA: the NIM defaults, and a :free suffix is refused as
    a provider/model mismatch rather than sent to the wrong API.
    """
    if provider not in PROVIDERS:
        raise ValueError(
            f"--provider must be one of {PROVIDERS}, "
            f"got {provider!r}")
    en = en_model or (EN_MODEL if provider == "nvidia" else "")
    indic = indic_model or (
        INDIC_MODEL if provider == "nvidia" else "")
    for label, model in (("--en-model", en),
                         ("--indic-model", indic)):
        if not isinstance(model, str) or not model.strip():
            raise ValueError(
                f"{label} is required for --provider "
                f"{provider} (explicit :free id)"
                if provider == "openrouter" else
                f"{label} must be a non-empty model id")
        if provider == "openrouter" \
                and not model.endswith(":free"):
            raise ValueError(
                f"refused non-free OpenRouter model {model!r}: "
                "only :free ids may be called")
        if provider == "nvidia" and model.endswith(":free"):
            raise ValueError(
                f"model {model!r} is an OpenRouter :free id; "
                "pass --provider openrouter for it")
    return en, indic


def _write_text_atomic(out, text: str) -> Path:
    """Redacted, atomic, never-through-a-symlink report write.

    Reports can echo model/page text, so the shared
    friday.secrets_text policy runs before anything lands on
    disk; the write goes to a unique temp in the same directory
    and is renamed over the target (a pre-planted symlink at
    the target is refused, never followed).
    """
    import tempfile
    from friday.secrets_text import redact
    path = Path(out)
    if path.is_symlink():
        raise OSError(f"{path} is a symlink; refusing to write "
                      "through it")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".report.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(redact(text))
        if path.is_symlink():
            raise OSError(f"{path} became a symlink; refusing "
                          "to write through it")
        tmp.replace(path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return path


def offline() -> int:
    wrong = [(t, e, detect_language(t))
             for t, e in DETECTION_CASES if detect_language(t) != e]
    print(f"detection {len(DETECTION_CASES) - len(wrong)}/"
          f"{len(DETECTION_CASES)}")
    for row in wrong:
        print("  WRONG", row)
    bad = [c["id"] for c in ANSWER_CASES
           if parse(c["text"]).intent != "answer"
           or parse(c["text"]).language != c["lang"]]
    print(f"answer routing {len(ANSWER_CASES) - len(bad)}/"
          f"{len(ANSWER_CASES)}", bad or "")
    if not DETECTION_CASES or not ANSWER_CASES:
        print("empty corpus: no evidence")
        return 1
    return 1 if wrong or bad else 0


def _load_helper(path: str):
    if not Path(path).is_file():
        raise SystemExit(f"helper not found: {path}")
    spec = importlib.util.spec_from_file_location("eval_helper",
                                                  path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load helper: {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def live(helper_path: str, out: str = "", provider: str = "",
         en_model: str = "", indic_model: str = "") -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live eval will not "
              "override the safety setting")
        return 2
    try:
        en_model, indic_model = resolve_models(
            provider, en_model, indic_model)
    except ValueError as exc:
        print(f"[abort] {exc}")
        return 2
    helper = _load_helper(helper_path)
    rows = []
    for case in ANSWER_CASES:
        prev = case.get("prev")
        language = answer_language_for(case["text"], prev=prev)
        model = en_model if language == "en" else indic_model
        messages, _sens, _lang = build_answer_messages(
            case["text"], prev=prev)

        def call(msgs):
            body = {"model": model, "messages": msgs,
                    # data_collection=deny is an OpenRouter
                    # field; NVIDIA never receives it.
                    **({"provider": {"data_collection": "deny"}}
                       if provider == "openrouter" else {}),
                    "max_tokens": 320, "temperature": 0.2,
                    "reasoning_effort": "low",
                    "chat_template_kwargs":
                        {"enable_thinking": False}}
            status, lat, data = helper.call(
                "POST", "/chat/completions", body, timeout=45)
            text = ""
            if type(status) is int and status == 200 and isinstance(data, dict):
                choices = data.get("choices")
                first = choices[0] if isinstance(choices, list) \
                    and choices and isinstance(choices[0], dict) else {}
                message = first.get("message")
                content = message.get("content") \
                    if isinstance(message, dict) else ""
                text = content if isinstance(content, str) else ""
            return status, lat, text

        status, lat, text = call(messages)
        calls = 1
        problems = check_answer_quality(text, language)
        if problems and status == 200:
            status2, lat2, text2 = call(
                messages + [{"role": "assistant",
                             "content": text},
                            {"role": "user", "content":
                             correction_instruction(problems,
                                                    language)}])
            calls, lat = 2, lat + lat2
            if text2 and len(check_answer_quality(
                    text2, language)) < len(problems):
                text, status = text2, status2
        low = text.lower()
        if not case["groups"] or any(
                not group for group in case["groups"]):
            # all([]) is True: empty keyword groups must be a
            # failure, never a fabricated keyword pass.
            print(f"{case['id']:16} FAIL empty keyword groups")
            kw = False
        else:
            kw = all(any(k in low for k in group)
                     for group in case["groups"])
        rows.append(dict(id=case["id"], want=case["lang"],
                         model=model, status=status,
                         latency=round(lat, 2), calls=calls,
                         keyword_ok=kw, answer=text))
        print(f"{case['id']:16} kw={kw!s:5} {lat:5.2f}s "
              f"calls={calls} status={status}")
        time.sleep(0.4)
    n = len(rows)
    print(f"keyword {sum(r['keyword_ok'] for r in rows)}/{n} "
          f"median_lat {sorted(r['latency'] for r in rows)[n//2]}s")
    if out:
        try:
            _write_text_atomic(
                out, json.dumps(rows, ensure_ascii=False,
                                indent=1))
        except OSError as exc:
            print(f"[abort] --out not written: {exc}")
            return 2
    # Live eval is evidence only when every call succeeded and
    # every keyword check passed.
    return 0 if rows and all(
        type(r["status"]) is int and r["status"] == 200
        and r["keyword_ok"] is True for r in rows) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--helper", default="")
    ap.add_argument("--provider", default="",
                    choices=("",) + PROVIDERS)
    ap.add_argument("--en-model", default="")
    ap.add_argument("--indic-model", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.live:
        if not args.helper:
            raise SystemExit("--live needs --helper <module.py>")
        if not args.provider:
            raise SystemExit(
                "--live needs --provider nvidia|openrouter "
                "(never inferred from the helper filename)")
        raise SystemExit(live(
            args.helper, args.out, provider=args.provider,
            en_model=args.en_model,
            indic_model=args.indic_model))
    raise SystemExit(offline())
