
"""The research pipeline, streamed as Server-Sent Events.

Router -> Collector -> Analyst (always local) -> Writer (local, or cloud after approval)
-> Fact-checker (always local) -> save encrypted report -> stats.

Privacy design: raw documents never leave the device. Only the Analyst's extracted facts
can go to the cloud, and only after redaction and explicit approval of the exact payload.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from typing import AsyncIterator
from urllib.parse import urlparse

from . import search, storage
from .auth import Session
from .collector import Source, collect_url, source_from_text, source_to_dict
from .config import get_settings
from .errors import QuillgateError, SourceFetchError, error_body
from .llm import stream_llm
from .redact import StreamRestorer, redact, redact_with_names
from .router import HEALTH_WORDS, RouteDecision, decide_route
from .sse import sse_error, sse_event
from .stats import compute_stats

ANALYST_SYSTEM = (
    "You are a careful research analyst. Use ONLY the numbered sources provided. "
    "List the key facts as short bullet points. End every bullet with the source number "
    "in square brackets, like [2]. Do not add facts that are not in the sources.")
WRITER_SYSTEM = (
    "You write clear research reports in Markdown with short headings. Use ONLY the facts "
    "provided. After every claim cite its source number in square brackets, like [1]. "
    "Never diagnose or prescribe for a person. "
    "If the facts are limited, say so. End with a short 'Limitations' section.")
CHECK_SYSTEM = (
    "You check ONE claim against source text. Reply with exactly SUPPORTED or UNSUPPORTED, "
    "then a colon and a short reason of at most 15 words.")
HEALTH_NOTE = ("\n\n> Not medical advice. This tool does not diagnose or prescribe. A qualified "
               "professional should review this report before it is used for any health decision.")
NOTE_WORDS = re.compile(r"\b(health|disease|diabet\w+|blood pressure|cancer|asthma|heart|doctor)\b", re.I)
MAX_CLAIMS = 12
CONTEXT_BUDGET = 6000
_CITE = re.compile(r"\[(\d+)\]")
# Only files named like "patient-ayesha.txt" are remembered between runs.
_LABEL = re.compile(r"\bpatient-[a-z0-9_]+(?:-[a-z0-9_]+)*", re.I)


@dataclass
class Upload:
    name: str
    text: str


# ---------- approval handshake ----------
class ApprovalBroker:
    """Lets the stream wait for the user's click on the approval dialog."""

    def __init__(self) -> None:
        self._pending: dict[str, tuple[str, asyncio.Future]] = {}

    def create(self, user_id: str) -> tuple[str, asyncio.Future]:
        rid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = (user_id, fut)
        return rid, fut

    def resolve(self, rid: str, user_id: str, approved: bool) -> bool:
        item = self._pending.get(rid)
        if not item or item[0] != user_id or item[1].done():
            return False
        item[1].set_result(approved)
        return True

    def discard(self, rid: str) -> None:
        self._pending.pop(rid, None)


BROKER = ApprovalBroker()


# ---------- helpers ----------
def build_context(sources: list[Source], budget: int = CONTEXT_BUDGET) -> str:
    per = max(400, budget // max(1, len(sources)))
    parts = []
    for s in sources:
        text = ""
        for c in s.chunks:
            if len(text) + len(c) > per:
                break
            text += c + "\n"
        parts.append(f"[{s.id}] {s.title}\n{(text or s.chunks[0][:per]).strip()}")
    return "\n\n".join(parts)


def split_claims(report: str) -> list[tuple[str, list[int]]]:
    claims = []
    for line in report.splitlines():
        line = line.strip().lstrip("-*• ").strip()
        if not line or line.startswith(("#", ">")):
            continue
        # "end. [2]" -> "end [2]."
        line = re.sub(r"([.!?])((?:\s*\[\d+\])+)", r"\2\1", line)
        for sent in re.split(r"(?<=[.!?])\s+", line):
            ids = [int(x) for x in _CITE.findall(sent)]
            if ids and _CITE.sub("", sent).strip(" ."):  # skip a number on its own
                claims.append((sent, ids))
    return claims


def best_excerpt(sources: dict[int, Source], ids: list[int], claim: str) -> str:
    words = set(re.findall(r"\w{4,}", _CITE.sub("", claim).lower()))
    parts = []
    for i in ids:
        best = max(sources[i].chunks,
                   key=lambda c: len(words & set(re.findall(r"\w{4,}", c.lower()))))
        parts.append(f"[{i}] {best[:700]}")
    return "\n\n".join(parts)


def parse_verdict(text: str) -> str:
    t = text.strip().upper()
    if t.startswith("UNSUPPORTED"):
        return "unsupported"
    if t.startswith("SUPPORTED"):
        return "supported"
    return "unverified"


def _b(*parts: str) -> int:
    return sum(len(p.encode()) for p in parts)


def _warn(exc: BaseException) -> str:
    return sse_event("warning", error_body(exc))


def _host(url: str) -> str:
    try:
        return (urlparse(url).netloc or "invalid")[:80]
    except ValueError:
        return "invalid"


def _tool(log: list, name: str, detail: str, *, status: str = "ok", t0: float | None = None) -> str:
    """Record one tool call. `detail` is METADATA ONLY: never document text, topics or values."""
    item = {"name": name, "detail": detail, "status": status,
            "ms": round((time.perf_counter() - t0) * 1000) if t0 else 0}
    log.append(item)
    return sse_event("tool", item)


# ---------- memory (reads this user's own encrypted reports) ----------
def _saved_reports(session: Session) -> list[dict]:
    """Newest first. Empty if storage cannot be read."""
    try:
        return [storage.get_report(session.user_id, session.key, r["id"])
                for r in storage.list_reports(session.user_id, session.key)]
    except QuillgateError:
        return []


def past_records(reports: list[dict], labels: set[str], current: set[str],
                 limit: int = 3) -> list[tuple[str, str]]:
    found, seen = [], set(current)
    for report in reports:
        for rec in report.get("records", []):
            if rec["label"] in labels and rec["text"] not in seen:
                seen.add(rec["text"])
                day = time.strftime("%Y-%m-%d", time.localtime(report["created"]))
                found.append((f"{rec['label']} (saved {day})", rec["text"]))
    return found[:limit]


def past_urls(reports: list[dict], topic: str) -> list[str]:
    """Web pages used the last time this exact topic was researched."""
    for report in reports:
        if report.get("topic", "").strip().lower() == topic.strip().lower():
            urls = [s["url"] for s in report["sources"] if s["url"].startswith("http")]
            if urls:
                return urls[:5]
    return []


# ---------- pipeline ----------
async def run_research(*, session: Session, topic: str, urls: list[str],
                       documents: list[Upload], offline: bool = False,
                       allow_cloud: bool = False, opt_in_cloud: bool = False,
                       broker: ApprovalBroker = BROKER,
                       approval_timeout: float = 120.0) -> AsyncIterator[str]:
    s = get_settings()
    bytes_local = bytes_cloud = 0
    approval_result: bool | None = None
    tool_log: list[dict] = []
    try:
        urls = [u for u in urls if u.strip()]
        records = [{"label": m.group(0).lower(), "text": d.text} for d in documents
                   if (m := _LABEL.match(d.name))]
        labels = {r["label"] for r in records} | {x.lower() for x in _LABEL.findall(topic)}
        reports = _saved_reports(session) if labels or (offline and not urls) else []
        history = past_records(reports, labels, {d.text for d in documents})

        # 1. Router
        yield sse_event("stage", {"name": "router"})
        decision = decide_route(topic, source_kind="upload" if documents or history else "user_input",
                                offline=offline, allow_cloud=allow_cloud,
                                user_opted_in_cloud=opt_in_cloud)
        if decision.route == "cloud" and not s.cloud_configured:
            yield sse_event("warning", {"code": "cloud_not_configured",
                                        "message": "Cloud is not set up, so this stays local."})
            decision = RouteDecision("local", decision.level, "cloud not configured: staying local")
        yield _tool(tool_log, "route_task",
                    f"{decision.route} · {decision.level} data · {decision.reason}")
        yield sse_event("route", {"stage": "plan", "analyst": "local", "writer": decision.route,
                                  "level": decision.level, "reason": decision.reason})

        # 2. Collector
        yield sse_event("stage", {"name": "collector"})
        sources: list[Source] = []
        for doc in documents:
            try:
                sources.append(source_from_text(len(sources) + 1, doc.name, doc.text))
                yield _tool(tool_log, "load_document",
                            f"{doc.name[:60]} · {len(sources[-1].chunks)} chunks")
                yield sse_event("source", source_to_dict(sources[-1]))
            except QuillgateError as exc:
                yield _tool(tool_log, "load_document", exc.code, status="error")
                yield _warn(exc)
        for name, text in history:
            try:
                sources.append(source_from_text(len(sources) + 1, name, text))
                yield _tool(tool_log, "load_history", f"{name[:60]} · on-device")
                yield sse_event("source", source_to_dict(sources[-1]))
            except QuillgateError as exc:
                yield _warn(exc)
        if offline and not urls:
            urls = past_urls(reports, topic)
        # Automatic research: only with no addresses given, cloud allowed, and a click on Approve.
        if allow_cloud and not offline and not urls:
            query = " ".join(_LABEL.sub("", topic).split())
            if not search.search_key():
                yield sse_event("warning", {"code": "search_not_configured",
                                            "message": "Add GROQ_API_KEY to .env for automatic research."})
            elif redact(query)[1]:
                yield sse_event("warning", {"code": "search_blocked",
                                            "message": "Your topic has personal data, so it was not sent."})
            else:
                payload = search.search_prompt(query)
                rid, fut = broker.create(session.user_id)
                yield sse_event("approval_required", {
                    "id": rid, "payload": payload, "bytes": _b(payload),
                    "model": search.search_model(), "redactions": 0})
                try:
                    approved = await asyncio.wait_for(fut, approval_timeout)
                except asyncio.TimeoutError:
                    approved = False
                finally:
                    broker.discard(rid)
                approval_result = approved
                storage.audit(session.user_id, "cloud_approval", route="cloud",
                              bytes_cloud=_b(payload) if approved else 0, approved=approved)
                if approved:
                    t0 = time.perf_counter()
                    bytes_cloud += _b(payload)
                    try:
                        urls = await search.find_pages(query)
                        yield _tool(tool_log, "web_search", f"groq · {len(urls)} trusted pages", t0=t0)
                    except QuillgateError as exc:
                        yield _tool(tool_log, "web_search", exc.code, status="error", t0=t0)
                        yield _warn(exc)
        for url in urls:
            t0 = time.perf_counter()
            try:
                sources.append(await collect_url(len(sources) + 1, url, offline=offline))
                yield _tool(tool_log, "collect_url",
                            f"{_host(url)} · {len(sources[-1].chunks)} chunks"
                            f"{' (saved copy)' if offline else ''}", t0=t0)
                yield sse_event("source", source_to_dict(sources[-1]))
            except QuillgateError as exc:
                yield _tool(tool_log, "collect_url", f"{_host(url)} · {exc.code}",
                            status="error", t0=t0)
                yield _warn(exc)
        if not sources:
            raise SourceFetchError("No usable sources. Add a web address or a document.")
        by_id = {src.id: src for src in sources}

        # 3. Analyst (always local)
        yield sse_event("stage", {"name": "analyst"})
        t_analyst = time.perf_counter()
        a_prompt = (f"Topic: {topic}\n\nSources:\n{build_context(sources)}\n\n"
                    "List the key facts relevant to the topic.")
        facts = ""
        async for tok in stream_llm("local", s.writer_model, ANALYST_SYSTEM, a_prompt):
            facts += tok
            yield sse_event("token", {"stage": "analyst", "text": tok})
        bytes_local += _b(ANALYST_SYSTEM, a_prompt, facts)
        yield _tool(tool_log, "analyze_sources",
                    f"{len(sources)} sources · {len(facts)} chars of notes · on-device", t0=t_analyst)

        # 4. Writer
        yield sse_event("stage", {"name": "writer"})
        t_writer = time.perf_counter()
        w_prompt = (f"Topic: {topic}\n\nFacts:\n{facts}\n\n"
                    f"The only valid source numbers are {list(by_id)}. Write the report.")
        report = ""
        route = decision.route
        if route == "cloud":
            payload, mapping = (await redact_with_names(w_prompt) if decision.needs_redaction
                                else (w_prompt, {}))
            if decision.needs_redaction:
                yield _tool(tool_log, "redact", f"{len(mapping)} items replaced with placeholders")
            approved = True
            if decision.needs_approval:
                rid, fut = broker.create(session.user_id)
                yield sse_event("approval_required", {
                    "id": rid, "payload": payload, "bytes": _b(payload),
                    "model": s.cloud_model, "redactions": len(mapping)})
                try:
                    approved = await asyncio.wait_for(fut, approval_timeout)
                except asyncio.TimeoutError:
                    approved = False
                finally:
                    broker.discard(rid)
                approval_result = approved
                yield _tool(tool_log, "request_approval",
                            f"{_b(payload)} bytes · {'approved' if approved else 'denied or timed out'}")
                storage.audit(session.user_id, "cloud_approval", route="cloud",
                              bytes_cloud=_b(payload) if approved else 0, approved=approved)
            if approved:
                yield sse_event("route", {"stage": "writer", "where": "cloud",
                                          "model": s.cloud_model, "reason": decision.reason})
                restorer = StreamRestorer(mapping)
                sent = _b(WRITER_SYSTEM, payload)
                try:
                    async for tok in stream_llm("cloud", s.cloud_model, WRITER_SYSTEM, payload,
                                                approved=True):
                        out = restorer.feed(tok)
                        if out:
                            report += out
                            yield sse_event("token", {"stage": "writer", "text": out})
                    tail = restorer.flush()
                    if tail:
                        report += tail
                        yield sse_event("token", {"stage": "writer", "text": tail})
                    bytes_cloud += sent + _b(report)
                except QuillgateError as exc:  # cloud -> local fallback is privacy-safe
                    bytes_cloud += sent
                    yield _warn(exc)
                    yield sse_event("reset", {"stage": "writer"})
                    report, route = "", "local"
            else:
                yield sse_event("warning", {"code": "cloud_denied",
                                            "message": "Cloud was not approved. Using the local model."})
                route = "local"
        if route == "local":
            yield sse_event("route", {"stage": "writer", "where": "local",
                                      "model": s.writer_model, "reason": "on-device"})
            async for tok in stream_llm("local", s.writer_model, WRITER_SYSTEM, w_prompt):
                report += tok
                yield sse_event("token", {"stage": "writer", "text": tok})
            bytes_local += _b(WRITER_SYSTEM, w_prompt, report)
        yield _tool(tool_log, "write_report",
                    f"{route} · {s.cloud_model if route == 'cloud' else s.writer_model} · "
                    f"{len(report)} chars", t0=t_writer)
        if len(sources) == 1:  # only one possible source, so correct the numbers
            fixed = _CITE.sub(f"[{sources[0].id}]", report)
            if fixed != report:
                report = fixed
                yield sse_event("reset", {"stage": "writer"})
                yield sse_event("token", {"stage": "writer", "text": report})
        if HEALTH_WORDS.search(topic + facts) or NOTE_WORDS.search(topic + facts):
            report += HEALTH_NOTE
            yield sse_event("token", {"stage": "writer", "text": HEALTH_NOTE})

        # 5. Fact-checker (always local)
        yield sse_event("stage", {"name": "fact_checker"})
        claims_out, ok, flagged, checker_ok = [], 0, 0, True
        for claim, ids in split_claims(report)[:MAX_CLAIMS]:
            reason = ""
            if any(i not in by_id for i in ids):
                verdict, reason = "unsupported", "cites a source that does not exist"
            elif not checker_ok:
                verdict, reason = "unverified", "checker model unavailable"
            else:
                prompt = (f"Source text:\n{best_excerpt(by_id, ids, claim)}\n\n"
                          f"Claim: {_CITE.sub('', claim).strip()}")
                out = ""
                try:
                    async for tok in stream_llm("local", s.checker_model, CHECK_SYSTEM, prompt,
                                                temperature=0):
                        out += tok
                    bytes_local += _b(CHECK_SYSTEM, prompt, out)
                    verdict = parse_verdict(out)
                    reason = out.split(":", 1)[1].strip()[:120] if ":" in out else ""
                except QuillgateError as exc:
                    checker_ok = False
                    yield _warn(exc)
                    verdict, reason = "unverified", "checker model unavailable"
            ok += verdict == "supported"
            flagged += verdict != "supported"
            item = {"claim": claim, "cites": ids, "verdict": verdict, "reason": reason}
            claims_out.append(item)
            yield _tool(tool_log, "check_claim", f"cites {ids} · {verdict}")
            yield sse_event("claim_check", item)

        # 6. Save + stats
        stats = compute_stats(bytes_local, bytes_cloud, ok, flagged)
        try:
            rid = storage.save_report(session.user_id, session.key, topic[:80], {
                "topic": topic, "markdown": report, "claims": claims_out, "stats": stats,
                "sources": [{**source_to_dict(x),
                             "sha256": hashlib.sha256(x.text.encode()).hexdigest()} for x in sources],
                "route": route, "level": decision.level, "approval": approval_result,
                "records": records,
                "tools": list(tool_log)})
            storage.audit(session.user_id, "research", route=route, bytes_local=bytes_local,
                          bytes_cloud=bytes_cloud, approved=approval_result)
            yield _tool(tool_log, "save_report", "encrypted on this device")
            yield sse_event("saved", {"report_id": rid})
        except QuillgateError as exc:
            yield _warn(exc)
        yield sse_event("stats", stats)
        yield sse_event("done", {})
    except Exception as exc:  # QuillgateError or unexpected: the stream never dies silently
        yield sse_error(exc)


        