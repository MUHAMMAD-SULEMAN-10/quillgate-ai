"""Local storage on the user's own machine (SQLite).

- Passwords are NEVER stored here; only argon2id hashes (see auth.py).
- Reports are encrypted with Fernet. The key is derived (scrypt) from the user's password
  + a per-user salt, and lives only in the in-memory session, never on disk.
- The audit log stores metadata only and is hash-chained so tampering is detectable.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings
from .errors import DecryptionFailed, StorageError

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
  key_salt BLOB NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reports (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, created REAL NOT NULL,
  title_enc BLOB NOT NULL, body_enc BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, user_id TEXT,
  event TEXT NOT NULL, route TEXT, bytes_local INTEGER DEFAULT 0,
  bytes_cloud INTEGER DEFAULT 0, approved INTEGER,
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_reports_user ON reports(user_id, created);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit(user_id);
"""


@dataclass
class UserRow:
    id: str
    email: str
    pw_hash: str
    key_salt: bytes


@contextmanager
def _db():
    path = Path(get_settings().db_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
    except (OSError, sqlite3.Error) as exc:
        raise StorageError() from exc
    try:
        yield conn
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise
    except sqlite3.Error as exc:
        conn.rollback()
        raise StorageError() from exc
    finally:
        conn.close()


# ---------- keys ----------
def new_salt() -> bytes:
    return uuid.uuid4().bytes + uuid.uuid4().bytes


def derive_key(password: str, salt: bytes) -> bytes:
    raw = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return base64.urlsafe_b64encode(raw)


def _enc(key: bytes, text: str) -> bytes:
    return Fernet(key).encrypt(text.encode())


def _dec(key: bytes, blob: bytes) -> str:
    try:
        return Fernet(key).decrypt(blob).decode()
    except InvalidToken as exc:
        raise DecryptionFailed() from exc


# ---------- users ----------
def create_user(email: str, pw_hash: str, key_salt: bytes) -> str:
    uid = uuid.uuid4().hex
    with _db() as db:
        db.execute("INSERT INTO users VALUES (?,?,?,?,?)",
                   (uid, email, pw_hash, key_salt, time.time()))
    return uid


def get_user_by_email(email: str) -> UserRow | None:
    with _db() as db:
        r = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    return UserRow(r["id"], r["email"], r["pw_hash"], r["key_salt"]) if r else None


def update_pw_hash(user_id: str, pw_hash: str) -> None:
    with _db() as db:
        db.execute("UPDATE users SET pw_hash=? WHERE id=?", (pw_hash, user_id))


# ---------- reports ----------
def save_report(user_id: str, key: bytes, title: str, body: dict) -> str:
    rid = uuid.uuid4().hex
    with _db() as db:
        db.execute("INSERT INTO reports VALUES (?,?,?,?,?)",
                   (rid, user_id, time.time(), _enc(key, title), _enc(key, json.dumps(body))))
    return rid


def list_reports(user_id: str, key: bytes) -> list[dict]:
    with _db() as db:
        rows = db.execute("SELECT id, created, title_enc FROM reports WHERE user_id=? "
                          "ORDER BY created DESC", (user_id,)).fetchall()
    return [{"id": r["id"], "created": r["created"], "title": _dec(key, r["title_enc"])}
            for r in rows]


def get_report(user_id: str, key: bytes, report_id: str) -> dict | None:
    with _db() as db:  # user_id in the WHERE clause = users only ever see their own data
        r = db.execute("SELECT * FROM reports WHERE id=? AND user_id=?",
                       (report_id, user_id)).fetchone()
    if not r:
        return None
    return {"id": r["id"], "created": r["created"], "title": _dec(key, r["title_enc"]),
            **json.loads(_dec(key, r["body_enc"]))}


def delete_report(user_id: str, report_id: str) -> bool:
    with _db() as db:
        cur = db.execute("DELETE FROM reports WHERE id=? AND user_id=?", (report_id, user_id))
    return cur.rowcount > 0


def delete_all_user_data(user_id: str) -> None:
    """Deletes reports, audit rows and the account. Audit chain is re-sealed afterwards."""
    with _db() as db:
        db.execute("DELETE FROM reports WHERE user_id=?", (user_id,))
        db.execute("DELETE FROM audit WHERE user_id=?", (user_id,))
        db.execute("DELETE FROM users WHERE id=?", (user_id,))
        _reseal(db)


# ---------- audit (metadata only) ----------
def _hash(prev: str, row: tuple) -> str:
    return hashlib.sha256((prev + json.dumps(row)).encode()).hexdigest()


def _row_tuple(r) -> tuple:
    return (r["ts"], r["user_id"], r["event"], r["route"], r["bytes_local"],
            r["bytes_cloud"], r["approved"])


def audit(user_id: str | None, event: str, *, route: str | None = None,
          bytes_local: int = 0, bytes_cloud: int = 0, approved: bool | None = None) -> None:
    with _db() as db:
        last = db.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        prev = last["hash"] if last else "genesis"
        row = (time.time(), user_id, event, route, bytes_local, bytes_cloud,
               None if approved is None else int(approved))
        db.execute("INSERT INTO audit (ts,user_id,event,route,bytes_local,bytes_cloud,approved,"
                   "prev_hash,hash) VALUES (?,?,?,?,?,?,?,?,?)",
                   (*row, prev, _hash(prev, row)))


def _reseal(db: sqlite3.Connection) -> None:
    prev = "genesis"
    for r in db.execute("SELECT * FROM audit ORDER BY id").fetchall():
        h = _hash(prev, _row_tuple(r))
        db.execute("UPDATE audit SET prev_hash=?, hash=? WHERE id=?", (prev, h, r["id"]))
        prev = h


def verify_audit_chain() -> bool:
    prev = "genesis"
    with _db() as db:
        for r in db.execute("SELECT * FROM audit ORDER BY id").fetchall():
            if r["prev_hash"] != prev or r["hash"] != _hash(prev, _row_tuple(r)):
                return False
            prev = r["hash"]
    return True


def usage_totals(user_id: str) -> dict:
    with _db() as db:
        r = db.execute("SELECT COALESCE(SUM(bytes_local),0) l, COALESCE(SUM(bytes_cloud),0) c, "
                       "COUNT(*) n FROM audit WHERE user_id=? AND event='research'",
                       (user_id,)).fetchone()
    return {"bytes_local": r["l"], "bytes_cloud": r["c"], "runs": r["n"]}
