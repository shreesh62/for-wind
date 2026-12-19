#!/usr/bin/env python3
"""Opt-in REAL NVIDIA test. Key from NVIDIA_API_KEY env (broker on PC
exports it for this process only). Never prints the key.
Usage: NVIDIA_API_KEY=... python scripts/live_nvidia_test.py"""
import json, os, sys, time, urllib.request, urllib.error
KEY = os.environ.get("NVIDIA_API_KEY", "")
if not KEY:
    sys.exit("Set NVIDIA_API_KEY (from JARVIS credential broker) first")
BASE = "https://integrate.api.nvidia.com/v1"
TASKS = [
 ("classifier", "nvidia/nemotron-3.5-lightning-30b-a3b",
  "Classify Hinglish one label [open_gmail,open_maps,other]: Gmail khol ke mail check kar", 64),
 ("planner", "nvidia/nemotron-3.5-lightning-30b-a3b",
  'JSON only {"steps":[{"action":"str","target":"str","verify":"str"}],"approval_needed":true} plan Gmail Buffalo scholarship draft reply do not send', 700),
 ("vision_probe", "nvidia/nemotron-3.5-super-vl-120b-a12b", "Reply exactly VISION_OK", 64),
 ("expired", "meta/llama-3.1-8b-instruct", "hi", 16),
]
for name, model, prompt, mt in TASKS:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": mt, "temperature": 0.2,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(BASE + "/chat/completions",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + KEY,
                 "Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.load(r); status = r.status
            content = d["choices"][0]["message"].get("content")
            usage = d.get("usage")
    except urllib.error.HTTPError as e:
        status, content, usage = e.code, e.read().decode()[:300], None
    print(name, model, status, round(time.time()-t, 2), "s", usage,
          repr(content)[:200])
    time.sleep(2)
