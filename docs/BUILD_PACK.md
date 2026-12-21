# Quillgate AI: Privacy-First Research Agent
### Cursor build pack for Agent Stack 48 (Dec 11-13, 2026)

> Research agents that keep your data on your device unless you say otherwise.

---

## 1. What you are building

A local-first web app. The user logs in, gives a topic, URLs, or uploads documents, and four agents work live (streamed token by token). A **privacy router** decides per task: local model or cloud. Nothing sensitive leaves the laptop without a visible, explicit approval. Reports are saved encrypted on the laptop, and every claim links to its source.

**Agents (roles)**

| Role | Job | Model |
|---|---|---|
| Router | Classifies sensitivity, picks local or cloud | regex PII scan + `llama3.2:1b` |
| Collector | Fetches and cleans pages (plain code, no LLM) | none |
| Analyst | Extracts facts and trends from sources | `qwen2.5:1.5b` |
| Writer | Writes the report, cites `[1]`, `[2]` | `qwen2.5:1.5b` (or cloud) |
| Fact-checker | Checks each claim against its cited source | `gemma3:1b` |

**Sensitivity policy**

| Level | Example | Default |
|---|---|---|
| Public | public web pages, public health data | local; cloud allowed if user enables it |
| Sensitive | uploaded documents, names, IDs, health records | **local only** |
| Sensitive + cloud opt-in | user wants cloud quality | redact first (names, emails, phones, IDs become placeholders), show the exact payload in an approval dialog, send only after "Approve", restore the placeholders locally |

---

## 2. Setup (run once)

```bash
# 1) Local models (check exact tags at ollama.com/library; run `ollama list` after)
ollama pull qwen2.5:1.5b
ollama pull gemma3:1b
ollama pull llama3.2:1b
# optional, better quality if your laptop has 16 GB RAM:
# ollama pull qwen2.5:3b

# 2) Python env
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install fastapi "uvicorn[standard]" openai httpx trafilatura argon2-cffi pyjwt cryptography sqlmodel slowapi python-dotenv python-multipart mcp
```

`.env` (add to `.gitignore` first):

```
LOCAL_BASE_URL=http://localhost:11434/v1
# Cloud = any OpenAI-compatible provider. Pick ONE:
# Gemini: https://generativelanguage.googleapis.com/v1beta/openai/
# Groq:   https://api.groq.com/openai/v1
CLOUD_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
CLOUD_API_KEY=your_key_here
CLOUD_MODEL=use-the-current-free-model-from-AI-Studio-or-Groq-console
JWT_SECRET=generate-with: python -c "import secrets;print(secrets.token_urlsafe(48))"
```

---

## 3. Project structure

```
quillgate-ai/
  .cursor/rules/quillgate.mdc     # section 4
  .env  .gitignore  requirements.txt  README.md
  app/
    main.py          # FastAPI app, security headers, routes
    auth.py          # register/login, argon2id, JWT cookie
    llm.py           # local + cloud streaming gateway (section 5)
    router.py        # sensitivity detection + local/cloud decision
    redact.py        # PII redaction and restore
    collector.py     # safe scraper (robots.txt, SSRF guard)
    agents.py        # analyst, writer, fact-checker pipeline
    storage.py       # SQLite + encrypted reports + audit log
    stats.py         # local vs cloud bytes, cost saved
    mcp_server.py    # stretch: expose tools as MCP (Track 02)
  static/
    index.html  app.js  style.css   # no build step
  tests/
```

---

## 4. Cursor rules (save as `.cursor/rules/quillgate.mdc`)

```
You are helping build Quillgate AI, a privacy-first research agent.

Stack: Python 3.10+, FastAPI, SQLModel + SQLite, OpenAI-compatible clients
(Ollama at LOCAL_BASE_URL, optional cloud at CLOUD_BASE_URL), plain HTML/JS frontend.

Hard rules:
- Never send data to the cloud client unless router.py approved it AND the user approved the exact payload in this request.
- Never log prompts, document text, or API keys. Log metadata only (route, byte counts, timings).
- All LLM calls use stream=True and are forwarded to the browser as Server-Sent Events.
- Passwords: argon2id. Sessions: JWT in httpOnly, SameSite=Strict cookie. Never store secrets in the frontend.
- The scraper must block localhost/private IPs (SSRF), respect robots.txt, set a timeout and max size.
- Reports are encrypted at rest with a key derived from the user's password.
- Keep functions small, typed, and covered by at least one test.
- Prefer working and simple over clever. Do not add features that are not in the build pack.
```

---

## 5. The streaming gateway (same idea as your notebook, now async and streaming)

```python
# app/llm.py
import os
from functools import lru_cache
from openai import AsyncOpenAI

@lru_cache
def _client(where: str) -> AsyncOpenAI:
    if where == "local":
        return AsyncOpenAI(base_url=os.getenv("LOCAL_BASE_URL", "http://localhost:11434/v1"),
                           api_key="ollama")
    return AsyncOpenAI(base_url=os.environ["CLOUD_BASE_URL"],
                       api_key=os.environ["CLOUD_API_KEY"])

async def stream_llm(where: str, model: str, system: str, prompt: str, temperature: float = 0.3):
    """Yields text tokens as they arrive. `where` is 'local' or 'cloud'."""
    stream = await _client(where).chat.completions.create(
        model=model, temperature=temperature, stream=True,
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": prompt}],
    )
    async for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            yield chunk.choices[0].delta.content
```

**SSE event types** sent to the browser (one JSON per event):
`route` (local/cloud + reason), `stage` (which agent is working), `token` (live text), `source` (collected page), `claim_check` (supported / unsupported), `stats` (local vs cloud bytes, cost saved), `approval_required`, `done`, `error`.

---

## 6. Paste these into Cursor, one at a time

**Prompt 1: skeleton + auth**
> Using the rules, create the FastAPI project structure above. Implement `auth.py`: register and login with argon2id, JWT in an httpOnly SameSite=Strict cookie, a `get_current_user` dependency, login rate limiting (5 attempts/minute per IP with slowapi), and security headers (CSP, X-Content-Type-Options, X-Frame-Options, Referrer-Policy). Add a simple login/register page in `static/`. Add tests for wrong password, rate limit, and protected route.

**Prompt 2: streaming gateway**
> Add `app/llm.py` exactly as in section 5. Add a `/api/chat-test` SSE endpoint (auth required) that streams a local model reply token by token, and make `app.js` render tokens live. Show a "Local" badge while streaming.

**Prompt 3: privacy router + redaction**
> Implement `redact.py` (regex for emails, phones, ID-like numbers, plus a local-model pass with `llama3.2:1b` to find person names; return the text with placeholders and a reversible map kept in memory only). Implement `router.py`: input is task text, sources, and user settings (offline mode, allow cloud); output is `{route, level, reason}` following the sensitivity policy table. Public = local by default, Sensitive = local only, Sensitive + opt-in = redact then emit an `approval_required` event with the exact payload and wait for the user's approve/deny. Unit-test all branches.

**Prompt 4: collector**
> Implement `collector.py`: fetch URLs with httpx, check robots.txt, block private/loopback/link-local IPs including after redirects, 10s timeout, 2 MB max, extract main text with trafilatura, split into numbered chunks with source URL and title. Also support uploaded .txt/.md/.pdf text and a cached-sources folder so the app works with no internet.

**Prompt 5: agent pipeline**
> Implement `agents.py` as an async generator that yields SSE events: Router, Collector, Analyst (key facts per source), Writer (report with `[n]` citations, streamed live), Fact-checker (for every sentence with a citation, ask `gemma3:1b` "is this supported by chunk n? answer SUPPORTED or UNSUPPORTED plus a one-line reason", emit `claim_check`). Unsupported claims are flagged in the UI. Keep prompts short and force the Writer to use only the provided sources.

**Prompt 6: storage + dashboard**
> Implement `storage.py`: SQLite on the local disk; encrypt each report with Fernet using a key derived from the user's password (scrypt) held only in the session; hash-chained audit log (time, user, route, bytes sent to cloud, approval yes/no, never content). Implement `stats.py` and a dashboard panel: % of data kept local, bytes sent to cloud, estimated API cost saved, claims verified vs flagged. Add report history, Markdown export, and a "Delete all my data" button.

**Prompt 7 (stretch): MCP server**
> Add `mcp_server.py` using the MCP Python SDK exposing three tools: `collect_url(url)`, `redact_text(text)`, `route_task(text, settings)`. Add a README section showing how an agent calls them. This lets you also enter Track 02.

---

## 7. Security checklist (verify before submitting)

- [ ] Passwords hashed with argon2id, never logged
- [ ] JWT secret and API keys only in `.env`, `.env` is gitignored, no keys in the repo history
- [ ] Cookie flags: httpOnly, SameSite=Strict (and Secure when served over HTTPS)
- [ ] Login and register rate-limited
- [ ] Every API route except login/register requires auth, and users can only read their own reports
- [ ] SSRF guard tested with `http://localhost`, `http://127.0.0.1`, `http://169.254.169.254`
- [ ] Cloud client is called from exactly one place, behind the approval check
- [ ] Offline mode: cloud disabled, internet-dependent collector disabled, cached/uploaded sources still work
- [ ] Reports encrypted at rest; "Delete all my data" really deletes
- [ ] Health output carries a "not medical advice, review by a human" note
- [ ] README states clearly what stays local and what can leave, and only when approved

---

## 8. 48-hour plan

| Time | Goal |
|---|---|
| Dec 11 evening | Setup, prompts 1-2 (login + live streaming working) |
| Dec 12 morning | Prompts 3-4 (router, redaction, collector) |
| Dec 12 afternoon | Prompt 5 (full pipeline with fact-check) |
| Dec 12 night | Prompt 6 (storage, dashboard, stats) |
| Dec 13 morning | Test, fix, security checklist, README, architecture diagram |
| Dec 13 midday | Record 2-minute demo, cover image, submit by 12:00 UTC (17:00 Pakistan time); the deadline is 15:00 UTC = 20:00 Pakistan time |
| Only if time remains | Prompt 7 (MCP) |

Cut scope in this order if you fall behind: MCP, PDF upload, history/export, dashboard polish. **Never cut:** login, streaming, router, source-cited report.

---

## 9. Demo script (2 minutes)

1. "What if your AI research agent never sent your data anywhere unless you said yes?"
2. Log in. Enter a public health topic and two URLs. Watch the agents stream live.
3. Upload a sensitive document. Router says **Local only** and shows why.
4. Click "Use cloud quality". The approval dialog shows the redacted payload. Approve.
5. Show the report: every claim links to a source, flagged ones are marked.
6. Dashboard: "94% of data stayed on device, $0.xx API cost saved."
7. Turn off Wi-Fi. Run again on cached sources. It still works.

---

## 10. Honest limits (say them in the README, judges like it)

- Small local models are weaker than cloud models; the fact-checker reduces errors but does not remove them.
- Offline mode works on cached or uploaded sources, because live scraping needs internet.
- Respect each site's robots.txt and terms; prefer public data and APIs.
- Not medical advice. A human reviews health output.
