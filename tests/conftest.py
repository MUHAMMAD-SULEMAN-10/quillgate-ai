import pytest

from app import auth, llm
from app.config import get_settings

CLOUD_VARS = ["CLOUD_PROVIDER", "CLOUD_BASE_URL", "CLOUD_API_KEY", "CLOUD_MODEL",
              "GEMINI_API_KEY", "GROQ_API_KEY"]


def _clear_clients():
    getattr(llm._client, "cache_clear", lambda: None)()  # may be monkeypatched in a test


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    for v in CLOUD_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("DEV_NO_AUTH", "1")
    monkeypatch.setenv("JWT_SECRET", "test-secret-test-secret-test-secret-1234")
    get_settings.cache_clear()
    _clear_clients()
    auth.reset_rate_limits()
    auth._SESSIONS.clear()
    yield
    get_settings.cache_clear()
    _clear_clients()


@pytest.fixture
def enable_cloud(monkeypatch):
    monkeypatch.setenv("CLOUD_BASE_URL", "https://cloud.example/v1")
    monkeypatch.setenv("CLOUD_API_KEY", "test-key")
    monkeypatch.setenv("CLOUD_MODEL", "cloud-model")
    get_settings.cache_clear()
