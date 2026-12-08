# Dell DLm AI Support Agent

A grounded, tool-calling AI support agent and FastAPI web console built for **Dell Disk Library for mainframe (DLm)** engineering teams — covering **DLm8500 / DLm2500 (v5.5)**, **DLm8700 / DLm2700 (v7.0)**, ConnectEMC call-home triage, `S1`/`S2`/`S3` alert severities, and customer SSL/TLS/KMIP certificate troubleshooting.

Built exclusively from **publicly available Dell documentation and Knowledge Base articles** (zero proprietary company data).

---

## Architecture

```mermaid
flowchart LR
    UI["FastAPI Web Console / CLI"] --> Engine["Agent Loop (Gemini | Ollama | Offline)"]
    Engine -->|"Tool Calls"| T1["lookup_dlm_code (Exact Match)"]
    Engine -->|"Tool Calls"| T2["search_dlm_messages (FTS5 BM25 + Vector RRF)"]
    Engine -->|"Tool Calls"| T3["search_certificate_guidance (Cert KBs + DLMDRD)"]
    Engine -->|"Tool Calls"| T4["check_connectemc_and_alerts (S1/S2/S3 + Call-Home)"]
    T1 & T2 & T4 --> KB["Curated JSON KBs (3,526 DLm 5.5 + 7.0 Messages)"]
    T3 --> CertKB["Customer Certificates Playbook (7 KBs + SSL/AT-TLS)"]
```

### Key Engineering Decisions
- **Deterministic Exact Lookup + Hybrid RRF Search:** Pure vector search struggles with exact mainframe error codes (`DLm0517E` vs. `DLm0516E`). Exact lookups normalize shorthand (`DLm517E` → `DLm0517E`, `rc=10` → `KMIP rc=10`), while symptom searches run **SQLite FTS5 BM25 (Porter stemming)** fused with **NumPy TF-IDF cosine similarity** via **Reciprocal Rank Fusion ($k=60$)**.
- **Strict Grounding & Safety Guardrails:** The agent is constrained to cite tool outputs only, returns explicit `not found` on unknown codes (verified by negative eval cases), and flags obsolete KB workarounds (e.g., warning operators **not** to set `NSSEnforceValidCerts off` from obsolete KB `000050140`).
- **Multi-Provider Runtime:** Runs with **Local Ollama** (100% offline), **Google Gemini** (auto-routes both AI Studio `AIza…` and Vertex AI Express `AQ.…` keys), or **Offline Direct KB Mode** (deterministic zero-LLM routing).
- **Live Tool Trace Inspector:** The web console displays every tool call and JSON payload returned before the agent synthesizes its answer.

---

## Knowledge Base Coverage

| Dataset | Scope | Records |
| :--- | :--- | ---: |
| `knowledge_base/dlm_5_5_messages.json` | DLm8500 & DLm2500 (DLm 5.5 System Messages Guide) | 1,762 |
| `knowledge_base/dlm_messages.json` | DLm8700 & DLm2700 (DLm 7.0 System Messages Guide) | 1,764 |
| `knowledge_base/dlm_certificate_kbs.json` | Public Dell DLm/DD Certificate KBs + DLMDRD SSL & AT-TLS/RACF | 7 KBs + 2 Guide Chapters |

Message prefixes indexed: `DLm`, `DLmT` (Healthcheck), `DLMAUT` (GDDR Automation), `KMIP` (`rc=`), `DLmV` (vutil), and `DLmTeS`, enriched with Chapter-level **System Alert Severity (`S1`/`S2`/`S3`)** and **ConnectEMC default call-home** flags.

---

## Quick Start

### Prerequisites
- Python 3.10+ (`pypdf`, `requests`, `numpy`, `fastapi`, `uvicorn`)
- Optional: [Ollama](https://ollama.com/) (`llama3.1` or `qwen2.5`) or a [Google AI Studio Gemini API key](https://aistudio.google.com/apikey)

### 1. Launch the Web Console
```powershell
Set-Location "g:\My Drive\Antigravity\Projects\DLm AI Agent"
.\start_web_ui.ps1
```
Open **`http://127.0.0.1:8000`** in your browser.

### 2. Run the CLI Agent
```powershell
# Local Ollama (100% offline)
python agent\dlm_agent.py --provider ollama --model llama3.1

# Google Gemini (uses GEMINI_API_KEY env var)
python agent\dlm_agent.py --provider gemini --model gemini-2.5-flash

# Single-question mode
python agent\dlm_agent.py --provider gemini --ask "What is DLm0517E on a DLm8500 and does it trigger ConnectEMC?"
```

---

## Automated Evaluation Benchmark

Run the 25-case benchmark across exact lookups, hybrid symptom retrieval, certificate troubleshooting, ConnectEMC triage, and anti-hallucination controls:

```powershell
python tests\test_tools_and_evals.py
python tests\eval_suite.py --mode offline
python tests\eval_suite.py --mode ollama --model llama3.1
python tests\eval_suite.py --mode gemini --model gemini-2.5-flash
```

**Verified Baseline Scorecard (`tests/eval_report.json` — Hybrid FTS5 + RRF):**

| Category | Result |
| :--- | :---: |
| Exact Code Lookup | 6 / 6 (100%) |
| Hybrid Symptom Search | 6 / 6 (100%) |
| Customer Certificates & Guardrails | 6 / 6 (100%) |
| ConnectEMC & `S1`/`S2`/`S3` Triage | 4 / 4 (100%) |
| Anti-Hallucination Negative Controls | 3 / 3 (100%) |
| **Overall** | **25 / 25 (100.0%) · 6.9 ms avg latency** |

---

## Project Structure

```text
DLm AI Agent/
├── agent/
│   ├── dlm_agent.py              # Tool-calling agent loop (Gemini + Ollama)
│   ├── hybrid_search.py          # SQLite FTS5 BM25 + NumPy TF-IDF + RRF search
│   └── tools.py                  # Deterministic lookup, search, cert & triage tools
├── web/
│   ├── server.py                 # FastAPI backend (/api/chat, /api/lookup, /api/search, /api/certificates)
│   └── index.html                # Enterprise support console with live tool trace panel
├── scripts/
│   ├── extract_dlm_messages.py   # Parser for Dell DLm 7.0 System Messages Guide PDF
│   └── extract_dlm_5_5_and_certs.py # Parser for Dell DLm 5.5 PDF + DLMDRD SSL/AT-TLS & Cert KBs
├── knowledge_base/
│   ├── dlm_5_5_messages.json     # 1,762 DLm8500/2500 messages (also exported as CSV)
│   ├── dlm_messages.json         # 1,764 DLm8700/2700 messages (also exported as CSV)
│   └── dlm_certificate_kbs.json  # Customer certificate KBs & DLMDRD SSL procedures
├── tests/
│   ├── test_tools_and_evals.py   # Unit & guardrail verification tests
│   ├── eval_cases.json           # 25-case golden evaluation dataset
│   ├── eval_suite.py             # Automated eval runner (offline / ollama / gemini)
│   └── eval_report.json          # Latest benchmark scorecard
├── docs/                         # Official public Dell source PDFs
├── start_web_ui.ps1              # One-click PowerShell launcher
└── BUILD_DLM_AI_AGENT_GUIDE.md   # Step-by-step AI Engineering learning & career guide
```

---

## Public Dell Documentation Sources
- [Dell DLm 5.5 System Messages Guide (DLm8500 & DLm2500)](https://dl.dell.com/content/manual54360263-dell-technologies-disk-library-for-mainframe-5-5-system-messages-guide.pdf?language=en-us)
- [Dell DLm 7.0 System Messages Guide (DLm2700 & DLm8700)](https://dl.dell.com/content/manual17758464-disk-library-for-mainframe-system-messages-guide-for-dlm2700-and-dlm8700.pdf?language=en-us)
- [DLMDRD Software for DLm8500 with PowerMax Service Guide](https://dl.dell.com/content/manual27238981-dlmdrd-software-for-dlm8500-with-powermax-service-guide.pdf?language=en-us)
- Public Dell Knowledge Base Articles: `000210189`, `000186921`, `000081911`, `000050140`, `000198864`, `000211676`, `000184479`
