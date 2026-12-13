# Quillgate AI: Privacy-First Research Agent

Research agents that keep your data on your device unless you say otherwise.

Four agents (Collector, Analyst, Writer, Fact-checker) stream their work live. A privacy router
decides per task: local small models by default; cloud only for public data you allow, or for a
**redacted** copy of sensitive data that you approve after seeing the exact text. Reports are
encrypted on your computer and every claim is checked against its cited source.

**Task:** turn public sources into a fact-checked briefing and prove what stayed on your device. Every tool call is shown live ("Tool activity") and each report has a downloadable JSON proof (tool calls, claim verdicts, bytes sent to the cloud, audit check).

- Team onboarding: **[TEAM_GUIDE.md](TEAM_GUIDE.md)**
- Original plan and demo script: [docs/BUILD_PACK.md](docs/BUILD_PACK.md)

## Run it
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                    # then edit
ollama pull llama3.2:1b && ollama pull qwen2.5:1.5b && ollama pull gemma3:1b
python -m uvicorn app.main:app --reload                 # open http://127.0.0.1:8000
python -m pytest -q                                     # run tests
```
No models on your machine? `python scripts/fake_ollama.py` and set
`LOCAL_BASE_URL=http://127.0.0.1:11435/v1` for UI work (canned text, not real AI).
