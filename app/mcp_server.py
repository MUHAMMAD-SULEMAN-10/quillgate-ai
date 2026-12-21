"""Quillgate AI as an MCP server (Track 02): privacy tools any agent can call.

Run:  python -m app.mcp_server        (stdio transport)
Tools: collect_url, redact_text, route_task
"""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from .collector import collect_url as _collect_url
from .errors import QuillgateError
from .redact import redact, restore
from .router import decide_route

mcp = FastMCP("quillgate")


@mcp.tool()
async def collect_url(url: str, offline: bool = False) -> dict:
    """Safely fetch a public web page (blocks private networks, obeys robots.txt) and
    return its title and text chunks."""
    try:
        src = await _collect_url(1, url, offline=offline)
        return {"ok": True, "title": src.title, "url": src.url, "chunks": src.chunks}
    except QuillgateError as exc:
        return {"ok": False, "error": exc.to_body()}


@mcp.tool()
def redact_text(text: str) -> dict:
    """Replace emails, phone numbers, ID numbers and cards with placeholders. Returns the
    clean text and the mapping needed to restore it locally."""
    clean, mapping = redact(text)
    return {"text": clean, "mapping": mapping, "restored_check": restore(clean, mapping) == text}


@mcp.tool()
def route_task(text: str, source_kind: str = "user_input", offline: bool = False,
               allow_cloud: bool = False, user_opted_in_cloud: bool = False) -> dict:
    """Decide whether a task may use the cloud. source_kind: public_web | upload | user_input."""
    if source_kind not in ("public_web", "upload", "user_input"):
        return {"ok": False, "error": "invalid source_kind"}
    d = decide_route(text, source_kind=source_kind, offline=offline, allow_cloud=allow_cloud,
                     user_opted_in_cloud=user_opted_in_cloud)
    return {"ok": True, **d.__dict__}


if __name__ == "__main__":
    mcp.run()
