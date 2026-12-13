# """Safe source collection.

# - check_url_safe(): SSRF guard, called before EVERY request and after EVERY redirect
# - robots.txt is respected; size, time and redirect limits apply
# - Public pages are cached on disk so offline mode still works
# - Uploaded documents become sources too (never cached, never sent anywhere by this module)

# Known limit: DNS is resolved once for the check and again by the HTTP client. A hostile DNS
# server could change its answer in between (DNS rebinding). Acceptable for a local app.
# """
# from __future__ import annotations

# import asyncio
# import hashlib
# import ipaddress
# import json
# import re
# import socket
# from dataclasses import asdict, dataclass, field
# from pathlib import Path
# from urllib.parse import urljoin, urlparse
# from urllib.robotparser import RobotFileParser

# import httpx
# import trafilatura

# from .config import get_settings
# from .errors import InvalidUrl, RobotsDisallowed, SourceFetchError, UnsafeUrl

# USER_AGENT = "Quillgate AI/1.0 (+local research agent; respects robots.txt)"
# MAX_BYTES = 2 * 1024 * 1024
# MAX_REDIRECTS = 3
# TIMEOUT = 10.0
# CHUNK_CHARS = 800


# @dataclass
# class Source:
#     id: int
#     title: str
#     url: str  # "upload:<name>" for uploaded documents
#     chunks: list[str] = field(default_factory=list)

#     @property
#     def text(self) -> str:
#         return "\n\n".join(self.chunks)


# def check_url_safe(url: str) -> str:
#     """Return the URL if it is http(s) and resolves only to public IPs."""
#     try:
#         parts = urlparse(url.strip())
#         host, _ = parts.hostname, parts.port  # .port raises ValueError if invalid
#     except ValueError as exc:
#         raise InvalidUrl() from exc
#     if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
#         raise InvalidUrl()
#     try:
#         infos = socket.getaddrinfo(host, None)
#     except socket.gaierror as exc:
#         raise InvalidUrl("That address could not be found.") from exc
#     for info in infos:
#         ip = ipaddress.ip_address(info[4][0])
#         if getattr(ip, "ipv4_mapped", None):
#             ip = ip.ipv4_mapped
#         if not ip.is_global:
#             raise UnsafeUrl()
#     return url.strip()


# def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
#     paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
#     chunks, cur = [], ""
#     for p in paras:
#         while len(p) > size:  # split very long paragraphs
#             cut = p.rfind(" ", 0, size) or size
#             cut = cut if cut > 0 else size
#             if cur:
#                 chunks.append(cur)
#                 cur = ""
#             chunks.append(p[:cut].strip())
#             p = p[cut:].strip()
#         if cur and len(cur) + len(p) + 2 > size:
#             chunks.append(cur)
#             cur = p
#         else:
#             cur = f"{cur}\n\n{p}" if cur else p
#     if cur:
#         chunks.append(cur)
#     return chunks


# def source_from_text(source_id: int, name: str, text: str) -> Source:
#     chunks = chunk_text(text)
#     if not chunks:
#         raise SourceFetchError("That document is empty.")
#     return Source(source_id, name, f"upload:{name}", chunks)


# # ---------- cache (public pages only) ----------
# def _cache_path(url: str) -> Path:
#     return Path(get_settings().cache_dir) / (hashlib.sha256(url.encode()).hexdigest() + ".json")


# def _cache_write(url: str, title: str, chunks: list[str]) -> None:
#     try:
#         p = _cache_path(url)
#         p.parent.mkdir(parents=True, exist_ok=True)
#         p.write_text(json.dumps({"url": url, "title": title, "chunks": chunks}))
#     except OSError:
#         pass  # cache is best effort


# def _cache_read(url: str) -> tuple[str, list[str]] | None:
#     try:
#         d = json.loads(_cache_path(url).read_text())
#         return d["title"], d["chunks"]
#     except (OSError, ValueError, KeyError):
#         return None


# # ---------- fetching ----------
# async def _safe_get(client: httpx.AsyncClient, url: str) -> tuple[str, str]:
#     """GET with manual redirects so every hop is checked. Returns (decoded_text, content_type)."""
#     for _ in range(MAX_REDIRECTS + 1):
#         await asyncio.to_thread(check_url_safe, url)
#         async with client.stream("GET", url, headers={"User-Agent": USER_AGENT}) as resp:
#             if resp.is_redirect:
#                 loc = resp.headers.get("location")
#                 if not loc:
#                     raise SourceFetchError()
#                 url = urljoin(url, loc)
#                 continue
#             ctype = resp.headers.get("content-type", "")
#             if resp.status_code != 200:
#                 raise SourceFetchError(f"The site answered with status {resp.status_code}.")
#             if not any(t in ctype for t in ("text/html", "text/plain", "application/xhtml")):
#                 raise SourceFetchError("Only web pages and plain text are supported.")
#             body = b""
#             async for part in resp.aiter_bytes():
#                 body += part
#                 if len(body) > MAX_BYTES:
#                     raise SourceFetchError("That page is too large.")
#             m = re.search(r"charset=([\w-]+)", ctype)
#             try:
#                 return body.decode(m.group(1) if m else "utf-8", errors="replace"), ctype
#             except LookupError:
#                 return body.decode("utf-8", errors="replace"), ctype
#     raise SourceFetchError("Too many redirects.")


# async def _robots_allows(client: httpx.AsyncClient, url: str) -> bool:
#     p = urlparse(url)
#     robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
#     try:
#         r = await client.get(robots_url, headers={"User-Agent": USER_AGENT})
#     except httpx.HTTPError:
#         return True  # robots.txt unreachable: proceed politely
#     if r.status_code in (401, 403):
#         return False
#     if r.status_code != 200:
#         return True
#     rp = RobotFileParser()
#     rp.parse(r.text.splitlines())
#     return rp.can_fetch(USER_AGENT, url)


# async def collect_url(source_id: int, url: str, *, offline: bool = False,
#                       transport: httpx.AsyncBaseTransport | None = None) -> Source:
#     """Fetch one public page. In offline mode only the local cache is used."""
#     url = await asyncio.to_thread(check_url_safe, url)
#     if offline:
#         cached = _cache_read(url)
#         if not cached:
#             raise SourceFetchError("Offline mode: this page was not saved earlier.")
#         return Source(source_id, cached[0], url, cached[1])
#     try:
#         async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
#                                      transport=transport) as client:
#             if not await _robots_allows(client, url):
#                 raise RobotsDisallowed()
#             html, ctype = await _safe_get(client, url)
#     except httpx.TimeoutException as exc:
#         raise SourceFetchError("The site took too long to answer.") from exc
#     except httpx.HTTPError as exc:
#         raise SourceFetchError() from exc
#     text = await asyncio.to_thread(trafilatura.extract, html) or ""
#     if "text/plain" in ctype:
#         text = html
#     chunks = chunk_text(text)
#     if not chunks:
#         raise SourceFetchError("No readable text found on that page.")
#     meta = await asyncio.to_thread(trafilatura.extract_metadata, html)
#     title = (getattr(meta, "title", None) or urlparse(url).netloc)[:120]
#     _cache_write(url, title, chunks)
#     return Source(source_id, title, url, chunks)


# def source_to_dict(s: Source) -> dict:
#     d = asdict(s)
#     d["chunks"] = len(s.chunks)
#     return d


"""Safe source collection.

- check_url_safe(): SSRF guard, called before EVERY request and after EVERY redirect
- robots.txt is respected; size, time and redirect limits apply
- Public pages are cached on disk so offline mode still works
- Uploaded documents become sources too (never cached, never sent anywhere by this module)

Known limit: DNS is resolved once for the check and again by the HTTP client. A hostile DNS
server could change its answer in between (DNS rebinding). Acceptable for a local app.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura

from .config import get_settings
from .errors import InvalidUrl, RobotsDisallowed, SourceFetchError, UnsafeUrl

USER_AGENT = "Quillgate AI/1.0 (+local research agent; respects robots.txt)"
MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3
TIMEOUT = 10.0
CHUNK_CHARS = 800


@dataclass
class Source:
    id: int
    title: str
    url: str  # "upload:<name>" for uploaded documents
    chunks: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(self.chunks)


def check_url_safe(url: str) -> str:
    """Return the URL if it is http(s) and resolves only to public IPs."""
    try:
        parts = urlparse(url.strip())
        host, _ = parts.hostname, parts.port  # .port raises ValueError if invalid
    except ValueError as exc:
        raise InvalidUrl() from exc
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        raise InvalidUrl()
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise InvalidUrl("That address could not be found.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise UnsafeUrl()
    return url.strip()


def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:  # split very long paragraphs
            cut = p.rfind(" ", 0, size) or size
            cut = cut if cut > 0 else size
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:cut].strip())
            p = p[cut:].strip()
        if cur and len(cur) + len(p) + 2 > size:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def source_from_text(source_id: int, name: str, text: str) -> Source:
    chunks = chunk_text(text)
    if not chunks:
        raise SourceFetchError("That document is empty.")
    return Source(source_id, name, f"upload:{name}", chunks)


# ---------- cache (public pages only) ----------
def _cache_path(url: str) -> Path:
    return Path(get_settings().cache_dir) / (hashlib.sha256(url.encode()).hexdigest() + ".json")


def _cache_write(url: str, title: str, chunks: list[str]) -> None:
    try:
        p = _cache_path(url)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"url": url, "title": title, "chunks": chunks}))
    except OSError:
        pass  # cache is best effort


def _cache_read(url: str) -> tuple[str, list[str]] | None:
    try:
        d = json.loads(_cache_path(url).read_text())
        return d["title"], d["chunks"]
    except (OSError, ValueError, KeyError):
        return None


# ---------- fetching ----------
async def _safe_get(client: httpx.AsyncClient, url: str) -> tuple[str, str]:
    """GET with manual redirects so every hop is checked. Returns (decoded_text, content_type)."""
    for _ in range(MAX_REDIRECTS + 1):
        await asyncio.to_thread(check_url_safe, url)
        async with client.stream("GET", url, headers={"User-Agent": USER_AGENT}) as resp:
            if resp.is_redirect:
                loc = resp.headers.get("location")
                if not loc:
                    raise SourceFetchError()
                url = urljoin(url, loc)
                continue
            ctype = resp.headers.get("content-type", "")
            if resp.status_code != 200:
                raise SourceFetchError(f"The site answered with status {resp.status_code}.")
            if not any(t in ctype for t in ("text/html", "text/plain", "application/xhtml")):
                raise SourceFetchError("Only web pages and plain text are supported.")
            body = b""
            async for part in resp.aiter_bytes():
                body += part
                if len(body) > MAX_BYTES:
                    raise SourceFetchError("That page is too large.")
            m = re.search(r"charset=([\w-]+)", ctype)
            try:
                return body.decode(m.group(1) if m else "utf-8", errors="replace"), ctype
            except LookupError:
                return body.decode("utf-8", errors="replace"), ctype
    raise SourceFetchError("Too many redirects.")


async def _robots_allows(client: httpx.AsyncClient, url: str) -> bool:
    p = urlparse(url)
    robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
    try:
        r = await client.get(robots_url, headers={"User-Agent": USER_AGENT})
    except httpx.HTTPError:
        return True  # robots.txt unreachable: proceed politely
    if r.status_code in (401, 403):
        return False
    if r.status_code != 200:
        return True
    rp = RobotFileParser()
    rp.parse(r.text.splitlines())
    return rp.can_fetch(USER_AGENT, url)


async def collect_url(source_id: int, url: str, *, offline: bool = False,
                      transport: httpx.AsyncBaseTransport | None = None) -> Source:
    """Fetch one public page. In offline mode only the local cache is used."""
    url = url.strip()
    if offline:  # cache only: no DNS lookup, no network
        cached = _cache_read(url)
        if not cached:
            raise SourceFetchError("Offline mode: this page was not saved earlier.")
        return Source(source_id, cached[0], url, cached[1])
    url = await asyncio.to_thread(check_url_safe, url)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                     transport=transport) as client:
            if not await _robots_allows(client, url):
                raise RobotsDisallowed()
            html, ctype = await _safe_get(client, url)
    except httpx.TimeoutException as exc:
        raise SourceFetchError("The site took too long to answer.") from exc
    except httpx.HTTPError as exc:
        raise SourceFetchError() from exc
    text = await asyncio.to_thread(trafilatura.extract, html) or ""
    if "text/plain" in ctype:
        text = html
    chunks = chunk_text(text)
    if not chunks:
        raise SourceFetchError("No readable text found on that page.")
    meta = await asyncio.to_thread(trafilatura.extract_metadata, html)
    title = (getattr(meta, "title", None) or urlparse(url).netloc)[:120]
    _cache_write(url, title, chunks)
    return Source(source_id, title, url, chunks)


def source_to_dict(s: Source) -> dict:
    d = asdict(s)
    d["chunks"] = len(s.chunks)
    return d
    