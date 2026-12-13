import asyncio

import httpx
import pytest

from app import collector
from app.errors import RobotsDisallowed, SourceFetchError, UnsafeUrl

BASE = "http://93.184.216.34"  # public IP literal: no DNS needed in tests
HTML = "<html><head><title>Solar Facts</title></head><body><article><p>" + (
    "Solar panels convert sunlight into electricity using photovoltaic cells. " * 12) + \
    "</p></article></body></html>"


def make_transport(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        r = routes.get(request.url.path)
        return r() if callable(r) else httpx.Response(404)
    return httpx.MockTransport(handler)


def html_ok():
    return httpx.Response(200, text=HTML, headers={"content-type": "text/html; charset=utf-8"})


def run(coro):
    return asyncio.run(coro)


def test_collect_and_cache_then_offline():
    t = make_transport({"/robots.txt": lambda: httpx.Response(404), "/p": html_ok})
    src = run(collector.collect_url(1, f"{BASE}/p", transport=t))
    assert src.title and src.chunks and "photovoltaic" in src.text
    again = run(collector.collect_url(2, f"{BASE}/p", offline=True))
    assert again.chunks == src.chunks
    with pytest.raises(SourceFetchError):
        run(collector.collect_url(3, f"{BASE}/never-saved", offline=True))


def test_robots_disallow():
    t = make_transport({"/robots.txt": lambda: httpx.Response(200, text="User-agent: *\nDisallow: /p"),
                        "/p": html_ok})
    with pytest.raises(RobotsDisallowed):
        run(collector.collect_url(1, f"{BASE}/p", transport=t))


def test_redirect_into_private_network_blocked():
    t = make_transport({"/robots.txt": lambda: httpx.Response(404),
                        "/p": lambda: httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})})
    with pytest.raises(UnsafeUrl):
        run(collector.collect_url(1, f"{BASE}/p", transport=t))


def test_size_cap_and_content_type_and_status():
    big = lambda: httpx.Response(200, content=b"x" * (collector.MAX_BYTES + 10),
                                 headers={"content-type": "text/html"})
    pdf = lambda: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})
    err = lambda: httpx.Response(500)
    for path, fn in [("/big", big), ("/pdf", pdf), ("/err", err)]:
        t = make_transport({"/robots.txt": lambda: httpx.Response(404), path: fn})
        with pytest.raises(SourceFetchError):
            run(collector.collect_url(1, f"{BASE}{path}", transport=t))


def test_chunking():
    chunks = collector.chunk_text("para one\n\n" + "word " * 400 + "\n\nlast")
    assert all(len(c) <= collector.CHUNK_CHARS + 20 for c in chunks) and len(chunks) >= 3
    assert collector.chunk_text("   ") == []


def test_empty_upload_rejected():
    with pytest.raises(SourceFetchError):
        collector.source_from_text(1, "empty.txt", "   ")
