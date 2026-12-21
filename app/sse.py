"""Server-Sent Events helpers. Event types: route, stage, token, source,
claim_check, stats, approval_required, done, error."""
from __future__ import annotations

import json

from .errors import error_body


def sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def sse_error(exc: BaseException) -> str:
    """Use inside `except Exception as exc:` in every streaming generator."""
    return sse_event("error", error_body(exc))
