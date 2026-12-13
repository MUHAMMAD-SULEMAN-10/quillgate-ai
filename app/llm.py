"""The ONLY place that talks to a model. Local (Ollama) or cloud, always streaming.

Safety rules enforced here:
- Cloud needs approved=True. Without it we raise CloudBlocked.
- No automatic local -> cloud fallback. Callers may fall back cloud -> local.
- All provider errors become QuillgateError subclasses with safe messages.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import AsyncIterator

import httpx
import openai
from openai import AsyncOpenAI

from .config import get_settings
from .errors import (CloudAuthFailed, CloudBlocked, CloudNotConfigured, CloudUnavailable,
                     LLMError, LLMRateLimited, LLMTimeout, LocalModelUnavailable,
                     ModelNotFound, QuillgateError)

log = logging.getLogger("quillgate.llm")


@lru_cache
def _client(where: str) -> AsyncOpenAI:
    s = get_settings()
    if where == "local":
        return AsyncOpenAI(base_url=s.local_base_url, api_key="ollama",
                           timeout=s.llm_timeout, max_retries=s.llm_max_retries)
    if not s.cloud_configured:
        raise CloudNotConfigured()
    return AsyncOpenAI(base_url=s.cloud_base_url, api_key=s.cloud_api_key,
                       timeout=s.llm_timeout, max_retries=s.llm_max_retries)


def map_error(exc: Exception, where: str, model: str) -> QuillgateError:
    """Translate provider exceptions. Order matters: timeout is a kind of connection error."""
    if isinstance(exc, openai.APITimeoutError):
        return LLMTimeout()
    if isinstance(exc, openai.APIConnectionError):
        return LocalModelUnavailable() if where == "local" else CloudUnavailable()
    if isinstance(exc, openai.NotFoundError):
        return ModelNotFound(model, where)
    if isinstance(exc, openai.RateLimitError):
        return LLMRateLimited()
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)) and where == "cloud":
        return CloudAuthFailed()
    return LLMError()


async def stream_llm(where: str, model: str, system: str, prompt: str, *,
                     temperature: float = 0.3, approved: bool = False) -> AsyncIterator[str]:
    """Yield text tokens as they arrive. `where` is 'local' or 'cloud'."""
    if where not in ("local", "cloud"):
        raise ValueError("where must be 'local' or 'cloud'")
    if where == "cloud" and not approved:
        raise CloudBlocked()
    client = _client(where)
    try:
        stream = await client.chat.completions.create(
            model=model, temperature=temperature, stream=True,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": prompt}],
        )
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content
    except QuillgateError:
        raise
    except openai.OpenAIError as exc:
        # Log the class only, never the message (it can echo request content).
        log.warning("llm_failure where=%s model=%s kind=%s", where, model, type(exc).__name__)
        raise map_error(exc, where, model) from exc


async def list_local_models() -> list[str]:
    """Names of models installed in Ollama. Raises LocalModelUnavailable if it is down."""
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=2.0) as http:
            r = await http.get(f"{s.ollama_root}/api/tags")
            r.raise_for_status()
            return [m["name"] for m in r.json().get("models", [])]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise LocalModelUnavailable() from exc
