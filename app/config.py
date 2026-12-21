"""Central settings. Read the environment once; never print secrets."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    local_base_url: str
    cloud_base_url: str
    cloud_api_key: str
    cloud_model: str
    router_model: str
    writer_model: str
    checker_model: str
    jwt_secret: str
    llm_timeout: float
    llm_max_retries: int
    dev_no_auth: bool
    debug: bool
    db_path: str
    cache_dir: str
    cookie_secure: bool

    @property
    def cloud_configured(self) -> bool:
        return bool(self.cloud_base_url and self.cloud_api_key and self.cloud_model)

    @property
    def ollama_root(self) -> str:
        return self.local_base_url.rstrip("/").removesuffix("/v1")


# Convenience: CLOUD_PROVIDER=gemini|groq fills the base URL and reads the matching key
_PROVIDERS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
}


@lru_cache
def get_settings() -> Settings:
    provider = os.getenv("CLOUD_PROVIDER", "").strip().lower()
    prov_url, prov_key_env = _PROVIDERS.get(provider, ("", ""))
    return Settings(
        local_base_url=os.getenv("LOCAL_BASE_URL", "http://localhost:11434/v1"),
        cloud_base_url=os.getenv("CLOUD_BASE_URL") or prov_url,
        cloud_api_key=os.getenv("CLOUD_API_KEY") or (os.getenv(prov_key_env, "") if prov_key_env else ""),
        cloud_model=os.getenv("CLOUD_MODEL", ""),
        router_model=os.getenv("ROUTER_MODEL", "llama3.2:1b"),
        writer_model=os.getenv("WRITER_MODEL", "qwen2.5:1.5b"),
        checker_model=os.getenv("CHECKER_MODEL", "gemma3:1b"),
        jwt_secret=os.getenv("JWT_SECRET", ""),
        llm_timeout=float(os.getenv("LLM_TIMEOUT_SECONDS", "60")),
        llm_max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        dev_no_auth=_bool("DEV_NO_AUTH"),
        debug=_bool("DEBUG"),
        db_path=os.getenv("DB_PATH", "data/quillgate.db"),
        cache_dir=os.getenv("CACHE_DIR", "data/cache"),
        cookie_secure=_bool("COOKIE_SECURE"),
    )
