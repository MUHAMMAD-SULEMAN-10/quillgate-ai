# Quillgate AI: Privacy-First Research Agent

**Research agents that keep your data on your device unless you say otherwise.**

Quillgate AI turns public sources and your own documents into a fact-checked, cited briefing, and shows exactly what stayed on your device.

## Hackathon

Built for **Agent Stack 48**, the AI Agents & Tools Hackathon.
A 48-hour online hackathon, December 11 to 13, 2026.

## Why this project

AI research tools usually send everything to the cloud. That is a problem for clinics, NGOs, schools and anyone who handles personal or health information. Many of these users cannot share documents with an online service, so they either go without AI help or take a risk with their data.

Quillgate AI fixes this by keeping work on the device by default, asking before anything leaves, and showing a record of what happened.

## What it does

- **Keeps data local by default.** Small AI models run on your own computer through Ollama.
- **Asks before using the cloud.** Cloud is used only for public data you allow, or for a redacted copy of sensitive data that you approve after seeing the exact text.
- **Fact-checks every claim.** Each claim in a report is checked against the source it cites, and weak ones are flagged.
- **Researches automatically.** Give it a topic and it can find pages from trusted health sites (WHO, MedlinePlus, CDC, NHS, NIH) after you approve the search.
- **Remembers patient history.** Records you label as a patient are stored encrypted on your computer and can be recalled later, including offline.
- **Works offline.** Saved pages and your own documents still work with no internet.
- **Proves what happened.** Every tool call is shown live, and each report has a downloadable JSON record of tool calls, claim verdicts and the bytes sent to the cloud.
- **Encrypts reports.** Reports are encrypted on your computer and only you can unlock them.

## How it works

Four agents stream their work live:

| Agent | Role | Where it runs |
|---|---|---|
| **Router** | Decides per task whether the cloud may be used, and explains why | Local |
| **Collector** | Fetches public pages safely and loads your documents | Local |
| **Analyst** | Extracts the key facts with source numbers | Local |
| **Writer** | Drafts the report | Local, or cloud after redaction and approval |
| **Fact-checker** | Checks each cited claim against its source | Local |

## Who it helps

| User | Example |
|---|---|
| **Clinics and doctors** | Summarize a visit note on the clinic computer, with nothing sent online |
| **Patients** | Get a record explained in plain language, then discuss it with a doctor |
| **NGOs and schools** | Build cited briefings from public sources without exposing private files |
| **Researchers and students** | Combine several public pages into one short, sourced summary |

## Privacy and safety

- Uploaded documents and personal data are treated as sensitive and stay on the device by default.
- Cloud use always needs your approval, and you see the exact text first.
- Emails, phone numbers, ID numbers and names are replaced with placeholders before anything is sent.
- Private and local network addresses are blocked as sources, and website rules (robots.txt) are respected.
- The audit log stores metadata only and is hash-chained, so changes are detectable.
- "Delete all my data" removes your reports and your account.
- **This tool does not diagnose or prescribe.** Health reports carry a note saying so.

## Limits

- Small local models can miss or invent facts. Fact-check verdicts are a guide, not proof.
- Redaction is partial. Names are found by a small model and may be missed.
- It is a prototype. Real patient data needs privacy, security and legal review first.
- A person should always review a report before using it.

## Tools for other agents

Quillgate AI also runs as an MCP server, so other agents can call its privacy tools: safe page collection, redaction and task routing.

## Technology

Python, FastAPI, Ollama (Llama 3.2, Qwen 2.5, Gemma 3), Groq (optional cloud), MCP, SQLite and Server-Sent Events.

## Team

| Name | Role |
|---|---|
| **Muhammad Suleman** | Team Lead |
| **Muhammad Awais** | Front-End UI |
| **Ayna Khan** | Backend Developer |
| **Abu Bakar** | Testing |

## Get started

Setup steps, project structure and settings are in **[TEAM_GUIDE.md](TEAM_GUIDE.md)**.
