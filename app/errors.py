"""One error system for the whole app.

Rules
- Raise a QuillgateError subclass. Never raise bare Exception for expected failures.
- `message` is safe to show to the user. `hint` tells them how to fix it.
- Never put prompts, document text, passwords, tokens or keys in a message.
- Inside SSE streams, use app/sse.py sse_error(exc) so the browser gets the same shape.
"""
from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import get_settings

log = logging.getLogger("quillgate")

GENERIC_MESSAGE = "Something went wrong on our side."


class QuillgateError(Exception):
    code = "internal_error"
    status = 500
    message = GENERIC_MESSAGE
    hint: str | None = None

    def __init__(self, message: str | None = None, *, hint: str | None = None):
        self.message = message or self.message
        if hint is not None:
            self.hint = hint
        super().__init__(self.message)

    def to_body(self, request_id: str | None = None) -> dict:
        body: dict = {"code": self.code, "message": self.message}
        if self.hint:
            body["hint"] = self.hint
        if request_id:
            body["request_id"] = request_id
        return body


# ---- auth ----
class AuthError(QuillgateError):
    code, status = "auth_required", 401
    message = "Please log in to continue."


class InvalidCredentials(QuillgateError):
    code, status = "invalid_credentials", 401
    message = "Wrong email or password."  # same text for both on purpose


class TooManyRequests(QuillgateError):
    code, status = "too_many_requests", 429
    message = "Too many attempts. Please wait a minute and try again."


# ---- models ----
class LocalModelUnavailable(QuillgateError):
    code, status = "local_model_unavailable", 503
    message = "The local model server is not reachable."
    hint = "Start Ollama (run `ollama serve`) and check LOCAL_BASE_URL in .env."


class ModelNotFound(QuillgateError):
    code, status = "model_not_found", 503

    def __init__(self, model: str, where: str = "local"):
        if where == "local":
            super().__init__(f"The local model '{model}' is not installed.",
                             hint=f"Run `ollama pull {model}`.")
        else:
            super().__init__(f"The cloud model '{model}' was not found.",
                             hint="Check CLOUD_MODEL in .env.")


class CloudNotConfigured(QuillgateError):
    code, status = "cloud_not_configured", 503
    message = "The cloud option is not set up."
    hint = "Set CLOUD_BASE_URL, CLOUD_API_KEY and CLOUD_MODEL in .env, or stay in local mode."


class CloudUnavailable(QuillgateError):
    code, status = "cloud_unavailable", 503
    message = "The cloud service could not be reached."
    hint = "Check your internet connection, or switch to local mode."


class CloudAuthFailed(QuillgateError):
    code, status = "cloud_auth_failed", 502
    message = "The cloud provider rejected our API key."
    hint = "Check CLOUD_API_KEY in .env."


class CloudBlocked(QuillgateError):
    code, status = "cloud_blocked", 403
    message = "This task cannot be sent to the cloud without your approval."


class ApprovalRequired(QuillgateError):
    code, status = "approval_required", 409
    message = "Please review and approve what will be sent to the cloud."


class LLMTimeout(QuillgateError):
    code, status = "llm_timeout", 504
    message = "The model took too long to respond."
    hint = "Try a shorter input or a smaller model."


class LLMRateLimited(QuillgateError):
    code, status = "llm_rate_limited", 429
    message = "The model provider is rate limiting us."
    hint = "Wait a moment and try again, or use local mode."


class LLMError(QuillgateError):
    code, status = "llm_error", 502
    message = "The model returned an error."


# ---- sources ----
class InvalidUrl(QuillgateError):
    code, status = "invalid_url", 400
    message = "That URL is not valid. Use a full http:// or https:// address."


class UnsafeUrl(QuillgateError):
    code, status = "unsafe_url", 400
    message = "That address points to a private or local network and was blocked."


class RobotsDisallowed(QuillgateError):
    code, status = "robots_disallowed", 403
    message = "This site does not allow automated collection."


class SourceFetchError(QuillgateError):
    code, status = "source_fetch_failed", 502
    message = "Could not fetch that source."


# ---- storage ----
class StorageError(QuillgateError):
    code, status = "storage_error", 500
    message = "Could not read or save your data."


class DecryptionFailed(QuillgateError):
    code, status = "decryption_failed", 401
    message = "Could not unlock this report. Please log in again."


# ---- plumbing ----
def error_body(exc: BaseException, request_id: str | None = None) -> dict:
    """Turn any exception into a safe body. Unknown errors are logged, not shown."""
    if isinstance(exc, QuillgateError):
        return exc.to_body(request_id)
    log.error("unhandled %s request_id=%s", type(exc).__name__, request_id,
              exc_info=get_settings().debug)
    return QuillgateError().to_body(request_id)


def register_error_handlers(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:12]  # always generated by us
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    def _rid(request: Request) -> str | None:
        return getattr(request.state, "request_id", None)

    @app.exception_handler(QuillgateError)
    async def _app_error(request: Request, exc: QuillgateError):
        if exc.status >= 500:
            log.error("%s request_id=%s", exc.code, _rid(request))
        return JSONResponse({"error": exc.to_body(_rid(request))}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        # Field names only. Never echo the submitted values back.
        fields = sorted({".".join(str(p) for p in e.get("loc", ()) if p != "body")
                         for e in exc.errors()})
        body = {"code": "invalid_input", "message": "Some fields are missing or invalid.",
                "fields": fields, "request_id": _rid(request)}
        return JSONResponse({"error": body}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        body = {"code": "http_error", "message": str(exc.detail), "request_id": _rid(request)}
        return JSONResponse({"error": body}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        return JSONResponse({"error": error_body(exc, _rid(request))}, status_code=500)
