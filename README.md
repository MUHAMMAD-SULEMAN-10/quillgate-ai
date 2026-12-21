# Quillgate AI

**A privacy-first multi-agent research assistant. Your data stays on your device unless you explicitly say otherwise.**

---

## The Problem

Researchers, analysts, journalists, and small teams increasingly rely on cloud AI tools to summarize sources and write briefings. Doing so usually means sending sensitive notes, client data, or internal documents to a third-party server, with no way to verify what was actually shared. AI-generated reports also tend to contain claims that are not backed by their cited sources.

Two real problems follow:

1. **Privacy risk:** sensitive data leaves your device without clear control or proof.
2. **Trust gap:** AI-written claims are hard to verify.

## The Solution

Quillgate AI turns public sources into a **fact-checked briefing** and **proves what stayed on your device**.

- **Privacy router:** decides per task. Local small models are the default. The cloud is used only for public data you allow, or for a **redacted** copy of sensitive data that you approve after seeing the exact text.
- **Four cooperating agents:** Collector, Analyst, Writer, and Fact-checker, with their work streamed live.
- **Claim verification:** every claim is checked against its cited source.
- **Encrypted reports:** reports are encrypted on your computer.
- **Transparent tool activity:** every tool call is shown live.
- **Downloadable JSON proof:** tool calls, claim verdicts, bytes sent to the cloud, and an audit check for each report.

## Key Features

| Feature | Benefit |
|---|---|
| Local-first models | Sensitive data never leaves your machine by default |
| Redaction with approval | You see exactly what would be sent before anything goes to the cloud |
| Live agent streaming | Full visibility into what each agent is doing |
| Claim-level fact-checking | Reduces unsupported or hallucinated statements |
| Encrypted reports and audit proof | Verifiable privacy for compliance and trust |

## Team

| Name | Role |
|---|---|
| **Muhammad Suleman** | Team Lead / Developer |
| **[Teammate Name 1]** | [Role] |
| **[Teammate Name 2]** | [Role] |
| **[Teammate Name 3]** | [Role] |

## Quick Start

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                    # then edit
ollama pull llama3.2:1b && ollama pull qwen2.5:1.5b && ollama pull gemma3:1b
python -m uvicorn app.main:app --reload                 # open http://127.0.0.1:8000
```

Run the tests:

```bash
python -m pytest -q
```

**No models on your machine?** For UI work, run `python scripts/fake_ollama.py` and set `LOCAL_BASE_URL=http://127.0.0.1:11435/v1`. It returns canned text, not real AI.

## Documentation

- Team onboarding: [TEAM_GUIDE.md](TEAM_GUIDE.md)
- Original plan and demo script: [docs/BUILD_PACK.md](docs/BUILD_PACK.md)

## Repository

[github.com/MUHAMMAD-SULEMAN-10/quillgate-ai](https://github.com/MUHAMMAD-SULEMAN-10/quillgate-ai)
