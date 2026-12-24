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

    python scripts/language_eval.py --live \
        --helper ~/path/to/nvidia_helper.py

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
import re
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


def live(helper_path: str, out: str = "") -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live eval will not "
              "override the safety setting")
        return 2
    helper = _load_helper(helper_path)
    rows = []
    for case in ANSWER_CASES:
        prev = case.get("prev")
        language = answer_language_for(case["text"], prev=prev)
        model = EN_MODEL if language == "en" else INDIC_MODEL
        if "openrouter" in helper_path and \
                not model.endswith(":free"):
            raise SystemExit(f"refused non-free model {model}")
        messages, _sens, _lang = build_answer_messages(
            case["text"], prev=prev)

        def call(msgs):
            body = {"model": model, "messages": msgs,
                    "provider": {"data_collection": "deny"},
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
        if Path(out).is_symlink():
            print("[abort] --out is a symlink; refusing to "
                  "write through it")
            return 2
        Path(out).write_text(json.dumps(rows, ensure_ascii=False,
                                        indent=1),
                             encoding="utf-8")
    # Live eval is evidence only when every call succeeded and
    # every keyword check passed.
    return 0 if rows and all(
        type(r["status"]) is int and r["status"] == 200
        and r["keyword_ok"] is True for r in rows) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--helper", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.live:
        if not args.helper:
            raise SystemExit("--live needs --helper <module.py>")
        raise SystemExit(live(args.helper, args.out))
    raise SystemExit(offline())
