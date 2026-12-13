"""Quillgate AI API. Run: uvicorn app.main:app --reload"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, storage
from .agents import BROKER, Upload, run_research
from .auth import Session, require_user
from .config import get_settings
from .errors import InvalidUrl, QuillgateError, register_error_handlers
from .llm import list_local_models
from .stats import compute_stats

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("quillgate")

app = FastAPI(title="Quillgate AI", docs_url=None, redoc_url=None)
register_error_handlers(app)

if get_settings().dev_no_auth:
    log.warning("DEV_NO_AUTH is ON. Login is skipped. Never use this outside development.")


# ---------- middleware ----------
@app.middleware("http")
async def csrf_and_headers(request: Request, call_next):
    # State-changing API calls must carry our custom header (browsers block cross-site
    # pages from adding it). Together with SameSite=Strict cookies this stops CSRF.
    if (request.url.path.startswith("/api/")
            and request.method not in ("GET", "HEAD", "OPTIONS")
            and request.headers.get("x-quillgate") != "1"):
        return JSONResponse({"error": {"code": "csrf_blocked",
                                       "message": "Request blocked for your safety."}},
                            status_code=403)
    response = await call_next(request)
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# ---------- models ----------
class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class DocumentIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    text: str = Field(max_length=200_000)


class ResearchIn(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    urls: list[str] = Field(default_factory=list, max_length=5)
    documents: list[DocumentIn] = Field(default_factory=list, max_length=5)
    offline: bool = False
    allow_cloud: bool = False
    opt_in_cloud: bool = False


class ApprovalIn(BaseModel):
    id: str = Field(max_length=64)
    approved: bool


# ---------- health ----------
def _has_model(installed: list[str], wanted: str) -> bool:
    return wanted in installed or f"{wanted}:latest" in installed


@app.get("/api/health")
async def health() -> dict:
    """Never raises. Tells teammates what is missing on their machine."""
    s = get_settings()
    try:
        installed, reachable = await list_local_models(), True
    except QuillgateError:
        installed, reachable = [], False
    wanted = {s.router_model, s.writer_model, s.checker_model}
    return {"status": "ok" if reachable else "degraded", "local_reachable": reachable,
            "missing_models": sorted(m for m in wanted if not _has_model(installed, m)),
            "cloud_configured": s.cloud_configured, "dev_no_auth": s.dev_no_auth}


# ---------- auth ----------
@app.post("/api/auth/register")
async def register(body: Credentials, request: Request):
    return auth.register(request, body.email, body.password)


@app.post("/api/auth/login")
async def login(body: Credentials, request: Request):
    return auth.login(request, body.email, body.password)


@app.post("/api/auth/logout")
async def logout(request: Request):
    return auth.logout(request)


@app.get("/api/auth/me")
async def me(sess: Session = Depends(require_user)):
    return {"email": sess.email, "dev": get_settings().dev_no_auth}


# ---------- research ----------
@app.post("/api/research")
async def research(body: ResearchIn, sess: Session = Depends(require_user)):
    if any(len(u) > 2000 for u in body.urls):
        raise InvalidUrl()
    events = run_research(
        session=sess, topic=body.topic.strip(), urls=body.urls,
        documents=[Upload(d.name, d.text) for d in body.documents], offline=body.offline,
        allow_cloud=body.allow_cloud, opt_in_cloud=body.opt_in_cloud)
    return StreamingResponse(events, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/approve")
async def approve(body: ApprovalIn, sess: Session = Depends(require_user)):
    return {"ok": BROKER.resolve(body.id, sess.user_id, body.approved)}


# ---------- reports ----------
def _report_markdown(r: dict) -> str:
    lines = [f"# {r['title']}", "", r["markdown"], "", "## Sources"]
    lines += [f"{s['id']}. {s['title']} ({s['url']})" for s in r["sources"]]
    lines += ["", "## Fact-check"]
    lines += [f"- {c['verdict'].upper()}: {c['claim']}" for c in r["claims"]]
    return "\n".join(lines) + "\n"


@app.get("/api/reports")
async def reports(sess: Session = Depends(require_user)):
    return {"reports": storage.list_reports(sess.user_id, sess.key)}


@app.get("/api/reports/{report_id}")
async def report(report_id: str, sess: Session = Depends(require_user)):
    r = storage.get_report(sess.user_id, sess.key, report_id)
    if not r:
        return JSONResponse({"error": {"code": "not_found", "message": "Report not found."}},
                            status_code=404)
    return r


@app.get("/api/reports/{report_id}/export")
async def export(report_id: str, sess: Session = Depends(require_user)):
    r = storage.get_report(sess.user_id, sess.key, report_id)
    if not r:
        return JSONResponse({"error": {"code": "not_found", "message": "Report not found."}},
                            status_code=404)
    return PlainTextResponse(_report_markdown(r), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="quillgate-report.md"'})


@app.get("/api/reports/{report_id}/export.json")
async def export_json(report_id: str, sess: Session = Depends(require_user)):
    """Verifiable record: what ran, which tools, what left the device, and the verdicts."""
    r = storage.get_report(sess.user_id, sess.key, report_id)
    if not r:
        return JSONResponse({"error": {"code": "not_found", "message": "Report not found."}},
                            status_code=404)
    st = r["stats"]
    doc = {
        "schema": "quillgate.report/1", "title": r["title"], "topic": r["topic"],
        "created": r["created"], "route": r["route"], "data_level": r["level"],
        "cloud_approval": r.get("approval"),
        "privacy": {"bytes_local": st["bytes_local"], "bytes_cloud": st["bytes_cloud"],
                    "local_pct": st["local_pct"]},
        "report_markdown": r["markdown"], "sources": r["sources"], "claims": r["claims"],
        "tool_calls": r.get("tools", []), "audit_chain_valid": storage.verify_audit_chain(),
    }
    return JSONResponse(doc, headers={
        "Content-Disposition": 'attachment; filename="quillgate-report.json"'})


@app.delete("/api/reports/{report_id}")
async def delete_report(report_id: str, sess: Session = Depends(require_user)):
    return {"deleted": storage.delete_report(sess.user_id, report_id)}


@app.delete("/api/me/data")
async def delete_everything(request: Request, sess: Session = Depends(require_user)):
    storage.delete_all_user_data(sess.user_id)
    return auth.logout(request)


@app.get("/api/stats")
async def stats(sess: Session = Depends(require_user)):
    t = storage.usage_totals(sess.user_id)
    return {**compute_stats(t["bytes_local"], t["bytes_cloud"], 0, 0), "runs": t["runs"]}


static_dir = Path(__file__).resolve().parent.parent / "static"
app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
