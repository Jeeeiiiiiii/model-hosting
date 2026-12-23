"""A stand-in for a hosted LLM provider (no API key is available in this lab).

Speaks the OpenAI chat completions API, reports token usage like a real provider, and can be
told to fail, so fallback and budgets can be tested on demand.

    POST /v1/chat/completions      OpenAI-compatible; usage counts words as tokens
    PUT  /admin/fault              {"mode": "normal" | "http_500" | "hang" | "late", "seconds": 25}
                                   late: does the work and bills for it, then answers after `seconds`
    GET  /admin/usage              every call billed so far, one entry per call; DELETE clears it
    GET  /health
"""

from __future__ import annotations

import asyncio
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

app = FastAPI(docs_url=None, redoc_url=None)
state = {"mode": "normal", "served": 0, "seconds": 25.0}
usage: list[dict] = []      # what a real provider would put on the bill


@app.get("/health")
def health():
    return {"ok": True, **state}


@app.put("/admin/fault")
async def fault(request: Request):
    body = await request.json()
    mode = body.get("mode")
    if mode not in ("normal", "http_500", "hang", "late"):
        raise HTTPException(400, "mode must be normal, http_500, hang or late")
    state["mode"], state["seconds"] = mode, float(body.get("seconds", 25))
    return state


@app.get("/admin/usage")
def billed():
    return usage


@app.delete("/admin/usage")
def clear():
    usage.clear()
    return usage


@app.post("/v1/chat/completions")
async def chat(request: Request):
    if state["mode"] == "http_500":
        return JSONResponse({"error": {"message": "provider unavailable (injected)", "type": "server_error"}}, 500)
    if state["mode"] == "hang":
        await asyncio.sleep(120)
    body = await request.json()
    prompt = " ".join(str(m.get("content", "")) for m in body.get("messages", []))
    answer = ("This is the hosted-provider stand-in. A real provider would answer: " + prompt[:200]).strip()
    max_tokens = int(body.get("max_tokens") or 64)
    words = answer.split()[:max_tokens]
    state["served"] += 1
    p, c = len(prompt.split()), len(words)
    usage.append({"request_id": request.headers.get("x-request-id"), "model": "hosted-stand-in",
                  "input_tokens": p, "output_tokens": c})
    if state["mode"] == "late":
        await asyncio.sleep(state["seconds"])
    return {
        "id": f"chatcmpl-mock-{state['served']}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": "hosted-stand-in",
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": " ".join(words)}}],
        "usage": {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c},
    }
