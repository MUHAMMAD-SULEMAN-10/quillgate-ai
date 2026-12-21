"""Automatic research: ask Groq's browser search for page links on trusted health sites.

Only the search text leaves the device. Pages are then downloaded by collector.py, so the
SSRF guard, robots.txt and the offline cache still apply.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urlparse

import httpx

from .errors import CloudAuthFailed, CloudUnavailable, LLMError, LLMRateLimited

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
TRUSTED = ("who.int", "medlineplus.gov", "cdc.gov", "nhs.uk", "nih.gov")
_URL = re.compile(r"https?://[^\s\"'<>()\[\]{}\\|`]+|https?://[^\s\"'<>\\]+\([^\s\"'<>\\]*\)")


def search_key() -> str:
    return os.getenv("GROQ_API_KEY", "")


def search_model() -> str:
    return os.getenv("SEARCH_MODEL", "openai/gpt-oss-20b")


def search_prompt(topic: str) -> str:
    return (f"Search the web for: {topic}\n"
            f"Use only these sites: {', '.join(TRUSTED)}.\n"
            "Reply with up to 3 full page URLs, one per line, and nothing else.")


def trusted_urls(text: str, limit: int = 3) -> list[str]:
    found: list[str] = []
    for url in _URL.findall(text):
        url = url.rstrip(".,;:*")
        try:
            host = (urlparse(url).hostname or "").lower()
        except ValueError:
            continue
        ok = any(host == d or host.endswith("." + d) for d in TRUSTED)
        if ok and url not in found:
            found.append(url)
    return found[:limit]


async def find_pages(topic: str, transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    body = {"model": search_model(), "tools": [{"type": "browser_search"}],
            "tool_choice": "required", "reasoning_effort": "low",
            "messages": [{"role": "user", "content": search_prompt(topic)}]}
    try:
        async with httpx.AsyncClient(timeout=60.0, transport=transport) as client:
            r = await client.post(GROQ_URL, json=body,
                                  headers={"Authorization": f"Bearer {search_key()}"})
    except httpx.HTTPError as exc:
        raise CloudUnavailable() from exc
    if r.status_code in (401, 403):
        raise CloudAuthFailed("Groq rejected the API key.", hint="Check GROQ_API_KEY in .env.")
    if r.status_code == 429:
        raise LLMRateLimited()
    if r.status_code != 200:
        raise LLMError(f"Web search failed with status {r.status_code}.")
    try:
        message = r.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("Web search returned an unreadable answer.") from exc
    # The model's own list first, then any links in the tool results.
    return trusted_urls(f"{message.get('content') or ''}\n{json.dumps(message)}")
