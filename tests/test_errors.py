import asyncio

import httpx
import openai
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import llm
from app.config import get_settings
from app.errors import (CloudBlocked, CloudNotConfigured, LLMTimeout, LocalModelUnavailable,
                        ModelNotFound, register_error_handlers)
from app.main import app

H = {"X-Quillgate": "1"}


class _FailingClient:
    def __init__(self, exc):
        self.chat = self
        self.completions = self
        self._exc = exc

    async def create(self, **kwargs):
        raise self._exc


def _request():
    return httpx.Request("POST", "http://localhost:11434/v1/chat/completions")


def _collect(gen):
    async def run():
        return [t async for t in gen]
    return asyncio.run(run())


def test_health_never_crashes(monkeypatch):
    async def down():
        raise LocalModelUnavailable()
    monkeypatch.setattr("app.main.list_local_models", down)
    r = TestClient(app).get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "degraded"


def test_app_error_has_safe_shape():
    mini = FastAPI()
    register_error_handlers(mini)

    @mini.get("/boom")
    def boom():
        raise ModelNotFound("qwen2.5:1.5b")

    r = TestClient(mini).get("/boom")
    body = r.json()["error"]
    assert r.status_code == 503 and body["code"] == "model_not_found"
    assert "ollama pull qwen2.5:1.5b" in body["hint"] and body["request_id"]


def test_unknown_error_does_not_leak():
    mini = FastAPI()
    register_error_handlers(mini)

    @mini.get("/boom")
    def boom():
        raise RuntimeError("secret patient name John Doe")

    r = TestClient(mini, raise_server_exceptions=False).get("/boom")
    assert r.status_code == 500 and "John Doe" not in r.text
    assert r.json()["error"]["code"] == "internal_error"


def test_validation_error_does_not_echo_input():
    mini = FastAPI()
    register_error_handlers(mini)

    @mini.get("/n")
    def n(x: int):
        return x

    r = TestClient(mini).get("/n?x=my-secret-text")
    assert r.status_code == 422 and "my-secret-text" not in r.text
    assert r.json()["error"]["fields"] == ["query.x"]


def test_cloud_requires_approval():
    with pytest.raises(CloudBlocked):
        _collect(llm.stream_llm("cloud", "m", "s", "p"))


def test_cloud_not_configured():
    with pytest.raises(CloudNotConfigured):
        _collect(llm.stream_llm("cloud", "m", "s", "p", approved=True))


@pytest.mark.parametrize("exc, expected", [
    (openai.APIConnectionError(request=_request()), LocalModelUnavailable),
    (openai.APITimeoutError(request=_request()), LLMTimeout),
    (openai.NotFoundError("x", response=httpx.Response(404, request=_request()), body=None),
     ModelNotFound),
])
def test_local_errors_are_mapped(monkeypatch, exc, expected):
    monkeypatch.setattr(llm, "_client", lambda where: _FailingClient(exc))
    with pytest.raises(expected):
        _collect(llm.stream_llm("local", "qwen2.5:1.5b", "s", "p"))


def test_research_stream_reports_model_down_as_event(monkeypatch):
    exc = openai.APIConnectionError(request=_request())
    monkeypatch.setattr(llm, "_client", lambda where: _FailingClient(exc))
    r = TestClient(app, headers=H).post("/api/research", json={
        "topic": "solar panels", "documents": [{"name": "a.txt", "text": "Solar panels work."}]})
    assert r.status_code == 200
    assert "event: error" in r.text and "local_model_unavailable" in r.text


def test_state_changing_calls_need_csrf_header():
    r = TestClient(app).post("/api/research", json={"topic": "abc"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_blocked"


def test_research_input_limits():
    c = TestClient(app, headers=H)
    assert c.post("/api/research", json={"topic": "x"}).status_code == 422
    assert c.post("/api/research", json={"topic": "valid topic",
                                         "urls": ["http://a.com"] * 6}).status_code == 422
