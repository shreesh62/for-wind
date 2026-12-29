#!/usr/bin/env python3
"""Opt-in REAL NVIDIA test. Key from NVIDIA_API_KEY env (broker on PC
exports it for this process only). Never prints the key.
Usage: NVIDIA_API_KEY=... python scripts/live_nvidia_test.py

Importing this module does nothing; the live calls run only from
main(). Responses are read bounded, and the exit code is 0 only
when every non-expired task returned 200 with content (the
"expired" model task is expected to fail and is reported as such,
not counted either way).
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "https://integrate.api.nvidia.com/v1"
TASKS = [
    ("classifier", "nvidia/nemotron-3.5-lightning-30b-a3b",
     "Classify Hinglish one label [open_gmail,open_maps,other]: "
     "Gmail khol ke mail check kar", 64),
    ("planner", "nvidia/nemotron-3.5-lightning-30b-a3b",
     'JSON only {"steps":[{"action":"str","target":"str",'
     '"verify":"str"}],"approval_needed":true} plan Gmail '
     "Buffalo scholarship draft reply do not send", 700),
    ("vision_probe", "nvidia/nemotron-3.5-super-vl-120b-a12b",
     "Reply exactly VISION_OK", 64),
    ("expired", "meta/llama-3.1-8b-instruct", "hi", 16),
]
_MAX_RESPONSE = 65536


def main(argv=None) -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        print("usage: live_nvidia_test.py (no arguments)")
        return 2
    key = os.environ.get("NVIDIA_API_KEY", "")
    if len(key) < 16 or "REPLACE" in key or "placeholder" in key:
        print("Set a real NVIDIA_API_KEY (from JARVIS credential "
              "broker) first")
        return 2
    failures = 0
    for name, model, prompt, mt in TASKS:
        body = {"model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": mt, "temperature": 0.2,
                "chat_template_kwargs": {"enable_thinking": False}}
        req = urllib.request.Request(
            BASE + "/chat/completions",
            data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json"})
        started = time.time()
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                raw = resp.read(_MAX_RESPONSE + 1)
                status = resp.status
            if len(raw) > _MAX_RESPONSE:
                status, content, usage = status, "<oversized>", None
            else:
                data = json.loads(raw.decode("utf-8", "replace"))
                choices = data.get("choices") if isinstance(
                    data, dict) else None
                first = choices[0] if isinstance(choices, list) \
                    and choices and isinstance(choices[0], dict) else {}
                message = first.get("message")
                content = message.get("content") if isinstance(
                    message, dict) else None
                usage = data.get("usage") if isinstance(
                    data, dict) else None
        except urllib.error.HTTPError as exc:
            status = exc.code
            content = exc.read(65536).decode(
                "utf-8", "replace")[:300]
            usage = None
        except Exception as exc:  # noqa: BLE001 - reported, counted
            status, content, usage = 0, type(exc).__name__, None
        print(name, model, status, round(time.time() - started, 2),
              "s", usage, repr(content)[:200])
        if name != "expired" and not (
                status == 200 and isinstance(content, str)
                and content.strip()):
            failures += 1
        time.sleep(2)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
