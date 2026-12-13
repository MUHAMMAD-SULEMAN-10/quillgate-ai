"""Redaction: replace personal data with placeholders before anything can leave the device.

redact() is regex-based and instant. redact_with_names() also asks the LOCAL router model
to find person names (best effort: if the model is down, regex redaction still applies).
The mapping (placeholder -> original) stays in memory only.
"""
from __future__ import annotations

import json
import re

from .config import get_settings
from .errors import QuillgateError
from .llm import stream_llm

_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("CNIC", re.compile(r"\b\d{5}-\d{7}-\d\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
]
_LONG_NUMBER = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_PLACEHOLDER = re.compile(r"\[[A-Z]+_\d+\]")


def _digits(s: str) -> int:
    return sum(c.isdigit() for c in s)


class _Mapper:
    def __init__(self) -> None:
        self.mapping: dict[str, str] = {}
        self._rev: dict[str, str] = {}
        self._count: dict[str, int] = {}

    def token(self, kind: str, original: str) -> str:
        if original in self._rev:
            return self._rev[original]
        self._count[kind] = self._count.get(kind, 0) + 1
        ph = f"[{kind}_{self._count[kind]}]"
        self.mapping[ph] = original
        self._rev[original] = ph
        return ph


def _apply(text: str, m: _Mapper, names: list[str] | None = None) -> str:
    for kind, pat in _PATTERNS:
        text = pat.sub(lambda mo, k=kind: m.token(k, mo.group(0)), text)

    def number(mo: re.Match) -> str:
        raw = mo.group(0)
        n = _digits(raw)
        if 13 <= n <= 19 and re.fullmatch(r"[\d\s-]+", raw):
            return m.token("CARD", raw)
        if 9 <= n <= 15:
            return m.token("PHONE", raw)
        if n >= 8 and re.fullmatch(r"\d+", raw):
            return m.token("ID", raw)
        return raw

    text = _LONG_NUMBER.sub(number, text)
    for name in sorted(set(names or []), key=len, reverse=True):
        if len(name) >= 3:
            text = re.sub(rf"\b{re.escape(name)}\b", lambda mo: m.token("NAME", mo.group(0)), text)
    return text


def redact(text: str) -> tuple[str, dict[str, str]]:
    m = _Mapper()
    return _apply(text, m), m.mapping


def restore(text: str, mapping: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda mo: mapping.get(mo.group(0), mo.group(0)), text)


async def find_names(text: str) -> list[str]:
    """Ask the local model for person names. Never raises: returns [] on any failure."""
    s = get_settings()
    system = ("Extract person names from the text. Reply with ONLY a JSON array of strings, "
              "for example [\"Jane Doe\"]. Reply [] if there are none.")
    try:
        out = ""
        async for tok in stream_llm("local", s.router_model, system, text[:4000], temperature=0):
            out += tok
        start, end = out.find("["), out.rfind("]")
        data = json.loads(out[start:end + 1]) if start != -1 and end > start else []
        return [n for n in data if isinstance(n, str)][:50]
    except (QuillgateError, ValueError):
        return []


async def redact_with_names(text: str) -> tuple[str, dict[str, str]]:
    m = _Mapper()
    return _apply(text, m, await find_names(text)), m.mapping


class StreamRestorer:
    """Restores placeholders in a token stream without cutting [NAME_1] in half."""

    def __init__(self, mapping: dict[str, str]) -> None:
        self.mapping = mapping
        self._buf = ""

    def feed(self, token: str) -> str:
        self._buf += token
        cut = self._buf.rfind("[")
        if cut != -1 and "]" not in self._buf[cut:] and len(self._buf) - cut <= 20:
            ready, self._buf = self._buf[:cut], self._buf[cut:]
        else:
            ready, self._buf = self._buf, ""
        return restore(ready, self.mapping)

    def flush(self) -> str:
        ready, self._buf = self._buf, ""
        return restore(ready, self.mapping)
