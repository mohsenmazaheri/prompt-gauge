"""Test a running site-chat-widget server: set SITECHAT_URL, default http://127.0.0.1:8000."""

import json
import os
import urllib.request


def answer(question: str) -> str:
    request = urllib.request.Request(
        os.environ.get("SITECHAT_URL", "http://127.0.0.1:8000") + "/api/chat",
        data=json.dumps({"message": question}).encode(),
        headers={"Content-Type": "application/json"},
    )
    text = ""
    with urllib.request.urlopen(request, timeout=90) as response:
        for line in response:
            if not line.startswith(b"data: "):
                continue
            event = json.loads(line[6:])
            if event["type"] == "error":
                raise RuntimeError(event.get("message") or event.get("code"))
            if event["type"] == "clear":  # local-shop-chat: what came so far was not the answer
                text = ""
            text += event.get("text", "")
    return text
