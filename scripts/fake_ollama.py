"""A tiny fake Ollama for UI work and demos on machines without models.

Run:  python scripts/fake_ollama.py        (listens on http://127.0.0.1:11435)
Then set LOCAL_BASE_URL=http://127.0.0.1:11435/v1 in .env. Output is canned text, not real AI.
"""
import asyncio
import json

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

app = FastAPI()
MODELS = ["llama3.2:1b", "qwen2.5:1.5b", "gemma3:1b"]


@app.get("/api/tags")
def tags():
    return {"models": [{"name": m} for m in MODELS]}


def canned(system: str) -> str:
    s = system.lower()
    if "research analyst" in s:
        return "- Solar panels convert sunlight into electricity [1].\n- Modern panels are roughly 20 percent efficient [1]."
    if "write clear research reports" in s:
        return ("## Summary\nSolar panels turn sunlight into electricity using photovoltaic cells [1]. "
                "Typical efficiency is around 20 percent [1].\n\n## Limitations\nBased on a small number of sources.")
    if "check one claim" in s:
        return "SUPPORTED: the source states this directly."
    return "[]"


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
    words = canned(system).split(" ")

    async def gen():
        for i, w in enumerate(words):
            chunk = {"id": "fake", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
                     "choices": [{"index": 0, "delta": {"content": w + (" " if i < len(words) - 1 else "")},
                                  "finish_reason": None}]}
            yield f"data: {json.dumps(chunk)}\n\n"
            await asyncio.sleep(0.03)
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=11435)
