# Quillgate AI: Developer Guide

Privacy-first research agent. Small local models by default. Cloud only after you approve.

## What it does

Turns public sources and your own documents into a fact-checked, cited briefing, and shows what stayed on your device.

- **Router** decides per task whether the cloud may be used, and says why.
- **Collector** fetches public pages safely and loads your `.txt` / `.md` files.
- **Analyst** extracts facts. Always local.
- **Writer** drafts the report. Local, or cloud after redaction and your approval.
- **Fact-checker** checks each cited claim against its source. Always local.
- **Proof**: every tool call is logged, and each report has a JSON proof file (tool calls, claim verdicts, bytes sent to the cloud, audit check).

## Requirements

| Tool | Check |
|---|---|
| Git | `git --version` |
| Python 3.10 to 3.12 | `python --version` |
| [Ollama](https://ollama.com) | `ollama --version` |

8 GB RAM works with the small models. No GPU needed.

## Setup

```bash
git clone https://github.com/MUHAMMAD-SULEMAN-10/quillgate-ai.git
cd quillgate-ai
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env               # Windows: copy .env.example .env
ollama pull llama3.2:1b && ollama pull qwen2.5:1.5b && ollama pull gemma3:1b
python -m pytest -q                # tests need no models and no internet
python -m uvicorn app.main:app --reload     # open http://127.0.0.1:8000
```

Edit `.env` before starting:

| Setting | Purpose |
|---|---|
| `JWT_SECRET` | Login secret. Generate: `python -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `DEV_NO_AUTH` | `1` skips login (development only). Use `0` for real use. |
| `CLOUD_PROVIDER`, `GROQ_API_KEY` or `GEMINI_API_KEY`, `CLOUD_MODEL` | Optional cloud writer |
| `GROQ_API_KEY` | Also enables automatic research (optional) |

No models installed? Run `python scripts/fake_ollama.py` and set `LOCAL_BASE_URL=http://127.0.0.1:11435/v1` for UI work. It returns canned text, not real AI.

Restart the server after changing `.env`. Never commit `.env`.

## Project structure

```
app/
  main.py        API routes, CSRF and security headers, health
  config.py      reads .env once
  errors.py      error types and safe JSON shape
  sse.py         live streaming helpers
  llm.py         the only place that calls models
  auth.py        argon2id login, JWT cookie, rate limit
  storage.py     SQLite, encrypted reports, hash-chained audit log
  router.py      privacy router
  redact.py      removes emails, phones, IDs, names; restores later
  collector.py   safe fetch (robots.txt, private-address block), offline cache
  search.py      optional automatic research
  agents.py      pipeline
  stats.py       % kept local, estimated cost saved
  mcp_server.py  tools for other agents (collect_url, redact_text, route_task)
static/          index.html, app.js, style.css
scripts/         fake_ollama.py
tests/
```

## Data flow

```
User -> /api/research (live stream)
  Router     local or cloud, with reason
  Collector  safe fetch + uploaded files -> numbered sources
  Analyst    local: facts with [n] source numbers
  Writer     local, or cloud after redaction and approval
  Checker    local: SUPPORTED / UNSUPPORTED per claim
  Save       encrypted report, audit log (metadata only), stats
```

Raw documents never leave the device. Only extracted facts can go to the cloud, and only as a redacted copy that you approve after seeing the exact text.

## Privacy and security

- Uploaded documents and personal data are treated as sensitive and stay local by default.
- Cloud calls go through one function and require approval. Cloud to local fallback is allowed. Local to cloud is never automatic.
- Reports are encrypted on disk. The key comes from your password and is never stored.
- The audit log holds metadata only and is hash-chained, so changes are detectable.
- Private and local network addresses are blocked as sources.
- Offline mode uses saved pages and your documents only.
- "Delete all my data" removes reports and the account.
- Health reports carry a note: this tool does not diagnose or prescribe.

## Limits

- Small local models can miss or invent facts. Verdicts are a guide, not proof. A person must review reports.
- Redaction is partial. Names are found by a small model and may be missed.
- Not for real patient data without privacy, security and legal review.

## Errors

Raise a `QuillgateError` subclass from `app/errors.py`. Messages are safe to show and never contain prompts, document text or keys.

| Code | Fix |
|---|---|
| `local_model_unavailable` | Run `ollama serve` |
| `model_not_found` | `ollama pull <model>` |
| `cloud_not_configured` | Set cloud variables in `.env`, or stay local |
| `cloud_auth_failed` | Check the API key |
| `auth_required` | Log in |
| `unsafe_url` / `invalid_url` | Use a public https address |
| `source_fetch_failed` / `robots_disallowed` | Try another source |

## Contributing

```bash
git checkout -b feat/<name>-<topic>
python -m pytest -q
git add -A && git commit -m "short clear message"
git push -u origin feat/<name>-<topic>
```

Open a pull request. Use made-up data only in tests and demos.
