"""Authentication: argon2id passwords, JWT in an httpOnly SameSite=Strict cookie.

Sessions live in memory (key for decrypting reports is derived from the password and
never written to disk). Restarting the server logs everyone out. That is intentional.
"""
from __future__ import annotations

import logging
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Request, Response
from fastapi.responses import JSONResponse

from . import storage
from .config import get_settings
from .errors import AuthError, InvalidCredentials, QuillgateError, TooManyRequests

log = logging.getLogger("quillgate.auth")

COOKIE = "qg_session"
SESSION_TTL = 8 * 3600
_ph = PasswordHasher()
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
_ephemeral_secret = secrets.token_urlsafe(48)
_warned = False


@dataclass
class Session:
    user_id: str
    email: str
    key: bytes
    expires: float


_SESSIONS: dict[str, Session] = {}
_ATTEMPTS: dict[str, deque] = defaultdict(deque)


class WeakInput(QuillgateError):
    code, status = "invalid_input", 422
    message = "Enter a valid email and a password of at least 10 characters."


def _secret() -> str:
    global _warned
    s = get_settings().jwt_secret
    if s:
        return s
    if not _warned:
        log.warning("JWT_SECRET is empty: using a temporary secret (logins reset on restart).")
        _warned = True
    return _ephemeral_secret


def rate_limit(request: Request, bucket: str, limit: int = 5, window: int = 60) -> None:
    ip = request.client.host if request.client else "unknown"
    q = _ATTEMPTS[f"{bucket}:{ip}"]
    now = time.time()
    while q and q[0] < now - window:
        q.popleft()
    if len(q) >= limit:
        raise TooManyRequests()
    q.append(now)


def reset_rate_limits() -> None:  # used by tests
    _ATTEMPTS.clear()


def _validate(email: str, password: str) -> str:
    email = email.strip().lower()
    if not _EMAIL.match(email) or len(password) < 10 or len(password) > 200:
        raise WeakInput()
    return email


def _start_session(response: Response, user_id: str, email: str, key: bytes) -> None:
    sid = uuid.uuid4().hex
    _SESSIONS[sid] = Session(user_id, email, key, time.time() + SESSION_TTL)
    token = jwt.encode({"sub": user_id, "sid": sid, "exp": int(time.time()) + SESSION_TTL},
                       _secret(), algorithm="HS256")
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict",
                        secure=get_settings().cookie_secure, max_age=SESSION_TTL, path="/")


def register(request: Request, email: str, password: str) -> JSONResponse:
    rate_limit(request, "register", limit=5)
    email = _validate(email, password)
    if storage.get_user_by_email(email):
        # Same message as bad input: do not reveal which emails exist
        raise WeakInput("Could not create that account. Try a different email.")
    salt = storage.new_salt()
    uid = storage.create_user(email, _ph.hash(password), salt)
    storage.audit(uid, "register")
    resp = JSONResponse({"email": email})
    _start_session(resp, uid, email, storage.derive_key(password, salt))
    return resp


def login(request: Request, email: str, password: str) -> JSONResponse:
    rate_limit(request, "login", limit=5)
    email = email.strip().lower()
    user = storage.get_user_by_email(email)
    try:
        if not user:
            _ph.verify(_DUMMY_HASH, password)  # equalize timing, always fails
            raise InvalidCredentials()
        _ph.verify(user.pw_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        storage.audit(user.id if user else None, "login_failed")
        raise InvalidCredentials() from None
    if _ph.check_needs_rehash(user.pw_hash):
        storage.update_pw_hash(user.id, _ph.hash(password))
    storage.audit(user.id, "login")
    resp = JSONResponse({"email": email})
    _start_session(resp, user.id, email, storage.derive_key(password, user.key_salt))
    return resp


_DUMMY_HASH = _ph.hash("not-a-real-password")


def logout(request: Request) -> JSONResponse:
    token = request.cookies.get(COOKIE)
    if token:
        try:
            sid = jwt.decode(token, _secret(), algorithms=["HS256"]).get("sid")
            _SESSIONS.pop(sid, None)
        except jwt.PyJWTError:
            pass
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


async def require_user(request: Request) -> Session:
    """Dependency for protected routes."""
    if get_settings().dev_no_auth:
        return _dev_session()
    token = request.cookies.get(COOKIE)
    if not token:
        raise AuthError()
    try:
        claims = jwt.decode(token, _secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        raise AuthError() from None
    sess = _SESSIONS.get(claims.get("sid", ""))
    if not sess or sess.expires < time.time() or sess.user_id != claims.get("sub"):
        raise AuthError()
    return sess


_DEV: Session | None = None


def _dev_session() -> Session:
    global _DEV
    if _DEV is None:
        from cryptography.fernet import Fernet
        _DEV = Session("dev-user", "dev@local", Fernet.generate_key(), float("inf"))
    return _DEV
