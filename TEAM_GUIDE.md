# Quillgate AI: Team Guide (Agent Stack 48)

Read this once, then follow section 2. Everything runs on your own laptop.

**What we are building:** a research agent that runs on small local models by default. A privacy router decides per task whether anything may use the cloud. Sensitive data stays local, or goes to the cloud only as a redacted copy that the user approves after seeing the exact text. Output streams live, reports are encrypted on disk, and every claim is checked against its cited source.

**The task we automate (say this in the video and README):** turn public sources into a fact-checked briefing, for people who cannot send sensitive data to the cloud (clinics, NGOs, schools). The agent **reasons** (router decides local or cloud), **uses tools** (safe fetch, redact, analyze, write, check claims), **acts** (saves an encrypted report and an audit log) and **proves** it (a JSON proof file listing every tool call, claim verdict, and how many bytes left the device).

**Deadline:** Dec 13, 2026, **15:00 UTC = 20:00 Pakistan time** (from the event's "About" text). The schedule section of the page says 17:00 CET, which would be 16:00 UTC. Use the earlier time to be safe. Questions: LabLab Discord.

---

## 1. What you need installed

| Tool | Why | Check |
|---|---|---|
| Git | share code | `git --version` |
| Python 3.10 to 3.12 | backend | `python --version` |
| [Ollama](https://ollama.com) | runs local models | `ollama --version` |
| [Cursor](https://cursor.com) | editor with AI | open it once |

RAM: 8 GB works with the 1B to 1.5B models, 16 GB is comfortable. Disk: about 5 GB for models.
No GPU is needed. If your laptop is too slow, use the fake model server (section 2, step 7) for UI work.

---

## 2. Setup (about 15 minutes)

```bash
# 1. get the code
git clone <REPO_URL> quillgate-ai && cd quillgate-ai

# 2. virtual environment
python -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1

# 3. install
pip install -r requirements-dev.txt

# 4. your private settings
cp .env.example .env                 # Windows: copy .env.example .env
#    Open .env and fill in:
#      JWT_SECRET   -> python -c "import secrets;print(secrets.token_urlsafe(48))"
#      DEV_NO_AUTH  -> 1 while you work on non-login features, 0 to test real login
#      Cloud (optional): CLOUD_PROVIDER=gemini or groq, the matching API key, and CLOUD_MODEL

# 5. local models (one time, ~3 GB)
ollama pull llama3.2:1b
ollama pull qwen2.5:1.5b
ollama pull gemma3:1b

# 6. run tests (they need no models and no internet)
python -m pytest -q

# 7. start the app
python -m uvicorn app.main:app --reload      # open http://127.0.0.1:8000
```

If model tags change on ollama.com, run `ollama list`, then update `ROUTER_MODEL`, `WRITER_MODEL`, `CHECKER_MODEL` in `.env`.

**No models yet?** In a second terminal run `python scripts/fake_ollama.py` and set `LOCAL_BASE_URL=http://127.0.0.1:11435/v1` in `.env`. You get canned text, good enough to build the UI.

The page shows a yellow banner if Ollama is down or a model is missing. Follow what it says.

**Never commit `.env`.** It is in `.gitignore`. Never paste keys into chat, issues or screenshots.

---

## 3. Cursor + Jupyter notebook

1. **File > Open Folder** and choose the `quillgate` folder.
2. Install the extensions Cursor suggests: **Python** and **Jupyter**.
3. Press `Ctrl/Cmd+Shift+P`, run **Python: Select Interpreter**, choose `.venv`.
4. Open `notebooks/00_setup_check.ipynb`. Click **Select Kernel**, then **Python Environments**, then `.venv`. If `.venv` is missing, run `python -m ipykernel install --user --name quillgate` and reload.
5. Run the cells top to bottom. They load your `.env`, check Ollama, stream a model live, show friendly errors, demo redaction and routing, and run the whole pipeline. Cell 7 tests your cloud key.
6. Use the notebook to **try ideas fast** (a new prompt, a different model) and then move the winning code into `app/`.

Notebook rules: never save outputs that contain private text (Clear All Outputs before committing), and never print API keys.

---

## 4. Using Claude (or any AI) inside Cursor

- Open the Chat/Composer and pick a Claude model in the model selector.
- The rules file `.cursor/rules/quillgate.mdc` is loaded automatically. It tells the AI our security rules.
- Give small, specific tasks and attach the files: `@app/errors.py @app/llm.py Add a retry for ...`
- Ask it to write the test too, then run `python -m pytest -q`. Do not accept code that you have not run.
- Good prompt: "Add X in `app/collector.py`. Raise errors from `app/errors.py`. Add a test. Do not change other files."
- **Privacy:** Cursor sends the code you share to AI servers. In Cursor Settings, turn on **Privacy Mode**. Never put real patient, student or personal data in prompts or tests. Use made-up data. `.cursorignore` already hides `.env` and `data/`.

---

## 5. Project structure

```
quillgate-ai/
  TEAM_GUIDE.md  README.md  .env.example  pytest.ini
  requirements.txt  requirements-dev.txt
  .cursor/rules/quillgate.mdc     AI rules (security + error handling)
  .cursorignore  .gitignore
  app/
    main.py        API routes, CSRF + security headers, health
    config.py      reads .env once (never prints secrets)
    errors.py      ALL error types + safe JSON shape + handlers
    sse.py         live-stream (SSE) helpers
    llm.py         the ONLY place that calls models (local or cloud, always streaming)
    auth.py        register/login (argon2id), JWT cookie, rate limit, sessions
    storage.py     SQLite, encrypted reports, hash-chained audit log
    router.py      privacy router: local or cloud, and why
    redact.py      remove emails/phones/IDs/names, restore later
    collector.py   safe web fetch (robots.txt, SSRF guard), chunks, offline cache
    agents.py      pipeline: Router > Collector > Analyst > Writer > Fact-checker
    stats.py       % kept local, cost saved
    (agents.py also logs every tool call; GET /api/reports/<id>/export.json is the proof file)
    mcp_server.py  tools for other agents (Track 02)
  static/          index.html, app.js, style.css (no build step)
  notebooks/00_setup_check.ipynb
  scripts/fake_ollama.py           fake model server for UI work
  tests/                           run: python -m pytest -q
  docs/BUILD_PACK.md               original plan and demo script
```

### Data flow
```
User -> /api/research (SSE stream)
  Router     decides local/cloud  (offline > sensitive > public rules)
  Collector  URLs (safe fetch) + uploaded files -> numbered sources
  Analyst    ALWAYS local: extracts facts with [n] source ids
  Writer     local, or cloud only after redaction + user approval of the exact text
  Checker    ALWAYS local: SUPPORTED / UNSUPPORTED per cited claim
  Save       encrypted report + audit log (metadata only) + stats
```
Raw documents never leave the device. Only the Analyst's redacted facts can go to the cloud.

---

## 6. Who does what

The backend, frontend and tests already work (verified with a fake model server). Real small models have **not** been tuned yet. That is the main job now. Everyone starts with step 1.

**Everyone, first:** finish setup, run the notebook with real models, note what looks wrong.

| Role | Owns | Tasks |
|---|---|---|
| **A: Security** | `auth.py`, `storage.py`, `main.py` headers | Review the checklist in section 9. Try to break login, CSRF, SSRF. Test `COOKIE_SECURE=1` behind HTTPS if time allows. |
| **B: Privacy** | `router.py`, `redact.py` | Test redaction on realistic fake data (names, Urdu/English mixes, CNIC, phone formats). Improve `find_names` prompt. Add cases to `tests/test_redact_router.py`. |
| **C: Agents** | `agents.py`, `collector.py`, prompts | Tune Analyst/Writer/Checker prompts for the real models. Try 3 real health URLs and fix extraction problems. Measure how many claims get flagged. |
| **D: Product** | `static/`, README, demo | Polish the UI, record the 2-minute demo, cover image, architecture diagram, submission text. Stretch: `mcp_server.py` demo (Track 02). |

Fewer than four people: merge A+B and C+D.

---

## 7. Git workflow

```bash
git checkout -b feat/<yourname>-<topic>
# work, then:
python -m pytest -q                 # must pass
git add -A && git commit -m "short clear message"
git pull --rebase origin main && git push -u origin feat/<yourname>-<topic>
```
Open a pull request, ask one teammate to review, merge to `main`. Small changes, often. Do not edit the same file as someone else at the same time: say in the group chat which file you are touching.

---

## 8. Error handling (read before writing code)

**Rules**
1. Raise a subclass of `QuillgateError` from `app/errors.py`. Never `raise Exception("...")` for expected problems.
2. `message` is shown to the user. `hint` tells them how to fix it. Never put prompts, document text, passwords or keys in either.
3. Inside any streaming function, wrap the work like this so the stream never dies silently:
   ```python
   try:
       ...
       yield sse_event("done", {})
   except Exception as exc:
       yield sse_error(exc)
   ```
4. One bad source must not kill a run: catch `QuillgateError` per source and `yield` a `warning` event.
5. Cloud calls only through `stream_llm("cloud", ..., approved=True)`. Fallback cloud to local is allowed. **Local to cloud is never automatic.**
6. Log metadata only (error code, route, byte counts). No content.
7. Every new function that can fail gets a test.

**Error codes**

| Code | HTTP | Meaning | User fix |
|---|---|---|---|
| `local_model_unavailable` | 503 | Ollama not reachable | run `ollama serve` |
| `model_not_found` | 503 | model not installed | `ollama pull <model>` |
| `cloud_not_configured` | 503 | no cloud settings | set cloud vars or stay local |
| `cloud_unavailable` / `cloud_auth_failed` | 503 / 502 | network or bad key | check internet / `CLOUD_API_KEY` |
| `cloud_blocked` | 403 | cloud call without approval | approve in the dialog |
| `llm_timeout` / `llm_rate_limited` / `llm_error` | 504 / 429 / 502 | provider trouble | retry, smaller input, or local |
| `auth_required` / `invalid_credentials` | 401 | not logged in / wrong login | log in |
| `too_many_requests` | 429 | rate limit | wait a minute |
| `invalid_url` / `unsafe_url` | 400 | bad or private address | use a public https URL |
| `robots_disallowed` / `source_fetch_failed` | 403 / 502 | site refused or failed | try another source |
| `csrf_blocked` | 403 | missing `X-Quillgate` header | frontend bug |
| `invalid_input` | 422 | bad fields (names only, never values) | fix the form |
| `internal_error` | 500 | unexpected | share the `request_id` with the team |

**Common problems**

| Symptom | Fix |
|---|---|
| Yellow banner: Ollama not running | open a terminal, run `ollama serve` |
| `model_not_found` | `ollama pull qwen2.5:1.5b` (or whatever the hint says) |
| 401 on every call | `DEV_NO_AUTH=1` in `.env`, or log in |
| Cloud always "not configured" | need `CLOUD_MODEL` and a key. Restart the server after editing `.env` |
| Port 8000 busy | `python -m uvicorn app.main:app --reload --port 8001` |
| Kernel not found in Cursor | `python -m ipykernel install --user --name quillgate`, reload window |
| Very slow answers | use a smaller model or fewer sources; first call loads the model |
| Changed `.env` but nothing changed | stop and restart uvicorn / restart the notebook kernel |

---

## 9. Security checklist (Role A owns it, everyone obeys it)

- [ ] `.env` is not in git (`git ls-files | grep .env` shows only `.env.example`)
- [ ] `DEV_NO_AUTH=0` in the demo and in the submitted README
- [ ] `JWT_SECRET` is set (otherwise logins reset on restart)
- [ ] Login rate limit works (6th wrong try returns 429)
- [ ] Passwords are never logged; wrong email and wrong password give the same message
- [ ] `http://localhost`, `127.0.0.1`, `169.254.169.254` are blocked as sources
- [ ] Cloud is called from exactly one place and only with `approved=True`
- [ ] The approval dialog shows the redacted text, not the original
- [ ] Offline mode: no cloud, no internet, still works on saved pages and uploads
- [ ] "Delete all my data" really removes reports and the account
- [ ] Health reports carry the "not medical advice" note
- [ ] README says plainly what stays local and what can leave

## 10. Timeline

| When | Goal |
|---|---|
| Dec 11 evening | Everyone: setup done, notebook run with real models |
| Dec 12 morning | Tune prompts and redaction with real models (B, C); security pass (A) |
| Dec 12 afternoon | UI polish, real-URL tests, fix what the real models break |
| Dec 12 night | Feature freeze. Only bug fixes after this |
| Dec 13 morning | Full run-through of the demo, record video, cover image, README |
| Dec 13 by 12:00 UTC (17:00 Pakistan time) | Submit (3 hours of safety margin before 15:00 UTC) |

## 11. Demo script (2 minutes)

1. "What if your AI research agent never sent your data anywhere unless you said yes?"
2. Log in. Topic + two public URLs. Show the agents streaming live.
3. Upload a sensitive file: the router says **local only**, with the reason.
4. Tick "cloud quality for sensitive data": the approval dialog shows the **redacted** text. Approve.
5. Report with source links, flagged claims, and the stats panel (% kept on device). Point at the **Tool activity** panel (each tool call and its result), then download the **JSON proof** and show `privacy.bytes_cloud` and `audit_chain_valid: true`.
6. Turn Wi-Fi off, tick Offline mode, run again on saved pages. It still works.
7. (Track 02, 20 seconds) Run `python -m app.mcp_server` and show another agent or MCP client calling `redact_text` and `route_task`.
