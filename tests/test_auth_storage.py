import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.config import get_settings
from app.errors import DecryptionFailed
from app.main import app

H = {"X-Quillgate": "1"}
PW = "correct-horse-battery"


@pytest.fixture
def real_auth(monkeypatch):
    monkeypatch.setenv("DEV_NO_AUTH", "0")
    get_settings.cache_clear()


def client():
    return TestClient(app, headers=H)


def test_register_login_logout_flow(real_auth):
    c = client()
    assert c.get("/api/auth/me").status_code == 401
    r = c.post("/api/auth/register", json={"email": "Ali@Example.com", "password": PW})
    assert r.status_code == 200 and "qg_session" in r.cookies
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=strict" in set_cookie
    assert c.get("/api/auth/me").json()["email"] == "ali@example.com"
    c.post("/api/auth/logout")
    assert c.get("/api/auth/me").status_code == 401


def test_wrong_password_and_unknown_user_look_identical(real_auth):
    c = client()
    c.post("/api/auth/register", json={"email": "a@example.com", "password": PW})
    c2 = client()
    bad = c2.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong-password-1"})
    unknown = c2.post("/api/auth/login", json={"email": "nobody@example.com", "password": PW})
    assert bad.status_code == unknown.status_code == 401
    assert bad.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_login_rate_limited(real_auth):
    c = client()
    codes = [c.post("/api/auth/login", json={"email": "x@example.com", "password": "nope-nope-nope"}
                    ).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_weak_input_and_duplicates_rejected(real_auth):
    c = client()
    assert c.post("/api/auth/register", json={"email": "bad", "password": PW}).status_code == 422
    assert c.post("/api/auth/register", json={"email": "a@example.com", "password": "short"}).status_code == 422
    assert c.post("/api/auth/register", json={"email": "a@example.com", "password": PW}).status_code == 200
    dup = client().post("/api/auth/register", json={"email": "a@example.com", "password": PW})
    assert dup.status_code == 422


def test_tampered_cookie_rejected(real_auth):
    c = client()
    c.post("/api/auth/register", json={"email": "a@example.com", "password": PW})
    c.cookies.clear()
    c.cookies.set("qg_session", "x.y.z")
    assert c.get("/api/auth/me").status_code == 401


def test_users_cannot_read_each_others_reports(real_auth):
    a, b = client(), client()
    a.post("/api/auth/register", json={"email": "a@example.com", "password": PW})
    b.post("/api/auth/register", json={"email": "b@example.com", "password": PW})
    from app import auth
    sess_a = next(s for s in auth._SESSIONS.values() if s.email == "a@example.com")
    rid = storage.save_report(sess_a.user_id, sess_a.key, "A's report",
                              {"markdown": "x", "sources": [], "claims": []})
    assert a.get(f"/api/reports/{rid}").status_code == 200
    assert b.get(f"/api/reports/{rid}").status_code == 404
    assert b.get("/api/reports").json()["reports"] == []


def test_reports_encrypted_at_rest():
    key = storage.derive_key(PW, storage.new_salt())
    rid = storage.save_report("u1", key, "Secret Title", {"markdown": "very private text"})
    raw = sqlite3.connect(get_settings().db_path).execute(
        "SELECT title_enc, body_enc FROM reports WHERE id=?", (rid,)).fetchone()
    assert b"Secret Title" not in raw[0] and b"very private text" not in raw[1]
    assert storage.get_report("u1", key, rid)["markdown"] == "very private text"
    assert storage.get_report("u2", key, rid) is None
    with pytest.raises(DecryptionFailed):
        storage.get_report("u1", storage.derive_key("other-password", storage.new_salt()), rid)


def test_audit_chain_detects_tampering_and_delete_reseals():
    storage.audit("u1", "research", route="local", bytes_local=10)
    storage.audit("u2", "research", route="cloud", bytes_cloud=5, approved=True)
    storage.audit("u1", "research", route="local", bytes_local=7)
    assert storage.verify_audit_chain()
    storage.delete_all_user_data("u1")
    assert storage.verify_audit_chain()  # still valid after legitimate deletion
    con = sqlite3.connect(get_settings().db_path)
    con.execute("UPDATE audit SET bytes_cloud=999")
    con.commit()
    assert not storage.verify_audit_chain()


def test_delete_all_user_data():
    key = storage.derive_key(PW, storage.new_salt())
    uid = storage.create_user("z@example.com", "hash", storage.new_salt())
    storage.save_report(uid, key, "t", {"markdown": "m"})
    storage.audit(uid, "research")
    storage.delete_all_user_data(uid)
    assert storage.list_reports(uid, key) == []
    assert storage.get_user_by_email("z@example.com") is None


def test_json_proof_export(real_auth):
    from app import auth
    c = client()
    c.post("/api/auth/register", json={"email": "p@example.com", "password": PW})
    sess = next(iter(auth._SESSIONS.values()))
    rid = storage.save_report(sess.user_id, sess.key, "Proof", {
        "topic": "t", "markdown": "Claim [1].", "route": "local", "level": "sensitive", "approval": None,
        "sources": [{"id": 1, "title": "n", "url": "upload:n", "chunks": 1, "sha256": "a" * 64}],
        "claims": [{"claim": "Claim [1].", "cites": [1], "verdict": "supported", "reason": ""}],
        "stats": {"bytes_local": 10, "bytes_cloud": 0, "local_pct": 100.0},
        "tools": [{"name": "route_task", "detail": "local", "status": "ok", "ms": 0}]})
    r = c.get(f"/api/reports/{rid}/export.json")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    d = r.json()
    assert d["schema"] == "quillgate.report/1" and d["privacy"]["bytes_cloud"] == 0
    assert d["tool_calls"][0]["name"] == "route_task" and d["claims"][0]["verdict"] == "supported"
    assert d["audit_chain_valid"] is True
    assert client().get(f"/api/reports/{rid}/export.json").status_code == 401
