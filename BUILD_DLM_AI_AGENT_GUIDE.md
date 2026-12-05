# Building a DLm AI Agent: Step-by-Step Guide & AI Career Roadmap

This guide teaches you how to build a real, production-grade **Dell Disk Library for mainframe (DLm) AI Agent** using the official customer-facing knowledge base we just extracted into `knowledge_base/dlm_messages.json` — while teaching you the exact engineering concepts hiring managers look for when transitioning into an AI Engineer role.

---

## 1. What an AI Agent Actually Is (The Core Mental Model)

A regular chatbot just predicts text from memory. An **AI Agent** is a software loop with four building blocks:

```mermaid
flowchart LR
    User["DLm Engineer / Operator"] --> Agent["LLM Brain (System Prompt + Reasoning)"]
    Agent -->|"1. Picks a tool"| Tools["Tools (Python Functions)"]
    Tools -->|"Exact lookup / Search"| KB["DLm Knowledge Base (1,764 messages)"]
    KB -->|"Structured JSON result"| Tools
    Tools -->|"2. Returns grounded facts"| Agent
    Agent -->|"3. Grounded response + next steps"| User
```

1. **Brain (LLM):** Understands the user's question, decides which tool to call, and writes the final troubleshooting response.
2. **System Prompt (Role & Rules):** Tells the model who it is (*DLm Support Assistant*), how to format answers, and what it must NEVER do (e.g., never invent `SET` commands or guess error codes).
3. **Tools (Functions):** Deterministic code the LLM can invoke — like `lookup_dlm_code("DLm0517E")` or `search_dlm_symptoms("VOL1 label scratch failed")`.
4. **Knowledge Base & Memory:** Your structured data (`knowledge_base/dlm_messages.json`), plus conversation history so the user can ask follow-up questions.

> **Key Career Insight:** Almost all real-world enterprise AI agents are **80% software engineering & data hygiene** and **20% LLM prompting**. Cleaning the 467-page Dell PDF into structured JSON with severity and ConnectEMC flags is already real AI Engineering work.

---

## 2. Step-by-Step: How to Build Your DLm AI Agent

### Step 1: Curate & Structure Your Knowledge Base *(Completed)*
Raw PDFs are terrible for LLMs because page headers, tables, and broken lines confuse retrieval. We already converted the official 467-page *Dell DLm System Messages Guide (v7.0.0.0)* into clean datasets:

- `knowledge_base/dlm_messages.json` — All **1,764** messages (`DLm`, `DLmT`, `DLMAUT`, `KMIP`, `DLmV`, `DLmTeS`) with `message_text`, `cause`, `action`, `severity`, `alert_severity` (`S1`/`S2`/`S3`), and `generates_connectemc_by_default`.
- `knowledge_base/dlm_errors_and_warnings.json` — Filtered to the **1,305** errors, warnings, and KMIP return codes.
- `knowledge_base/dlm_messages.csv` — Open directly in Excel to share with your DLm team.

**Why this matters:** When your agent looks up `DLm0014E`, it doesn't just see a paragraph of text — it immediately knows:
- Severity: `Error` (`S2` System Alert)
- ConnectEMC Call-Home: `True`
- Exact Cause & Recommended Action

---

### Step 2: Build Deterministic Tools First (Before Touching an LLM)
A common beginner mistake is throwing everything into a vector database (RAG) and hoping for the best. Vector search is **bad at exact codes** like `DLm0517E` vs. `DLm0516E`.

Instead, build **two complementary Python tools**:

1. **`lookup_message_code(code: str)` (Exact Match Tool)**
   - Normalizes input (`dlm517e` or `DLm0517E`) and returns the exact JSON record in <1 ms.
2. **`search_messages(query: str, component: str | None, severity: str | None)` (Hybrid / Keyword + Semantic Search Tool)**
   - Used when a teammate pastes a symptom instead of a code (e.g., *"tape scratch fails with invalid VOL1"* or *"broken pipe signal 13"*).
   - Start with simple BM25 / keyword scoring (like `rank_bm25` or SQLite FTS5), then optionally add embeddings (e.g., `sentence-transformers` or Gemini/OpenAI embeddings) for semantic similarity.
3. **`check_connectemc_and_alert(code: str)` (Triage Tool)**
   - Answers: *"Will this trigger a ConnectEMC call-home alert? What severity (S1/S2/S3) is it?"*

---

### Step 3: Wire Up the Agent Loop (Tool Calling)
Pick ONE LLM SDK to start (Python is the industry standard for AI engineering):
- **Google Gemini SDK (`google-genai`)** — generous free tier on a personal laptop, native function calling.
- **OpenAI SDK (`openai`)** or **Anthropic SDK (`anthropic`)** — widely used in enterprise.
- **Ollama (Local)** — runs models like `llama3.1` or `qwen2.5` 100% offline on your laptop for zero API cost.

The agent loop works like this in plain Python:
1. Send the user's question + your **System Prompt** + your **Tool Definitions** (JSON schemas) to the LLM.
2. Check if the LLM responded with a **tool call** (e.g., `lookup_message_code(code="DLm0517E")`).
3. Execute that Python function locally and send the JSON result back to the LLM.
4. Repeat until the LLM has enough facts and returns a final human-readable answer.

---

### Step 4: Add Enterprise Guardrails & Grounding
In mainframe/storage operations, a hallucinated command can cause an outage. Enforce these rules in your system prompt and code:

- **Strict Grounding:** *"Only state causes, actions, and commands returned by your tools. If a code is not found in the DLm 7.0 Message Guide, say so explicitly."*
- **Structured Output Format:** Force every troubleshooting response into a consistent operator-friendly template:
  1. **Message & Severity** (Code, `I/W/E`, `S1/S2/S3` Alert, ConnectEMC Call-Home Yes/No)
  2. **What Happened (Cause)**
  3. **Recommended Action**
  4. **Escalation / Next Steps** (e.g., logs to gather before opening a Dell SR)
- **Log Redaction (When Used at Work):** Never paste customer hostnames, IPs, or serial numbers into external consumer LLM APIs. When you deploy for your team at work, route calls through your company's approved private LLM endpoint (Azure OpenAI, AWS Bedrock, Vertex AI, or on-prem vLLM/Ollama).

---

### Step 5: Build an Evaluation Suite ("Evals")
This is the #1 skill that separates hobbyists from hired AI Engineers.

Create a `tests/eval_cases.json` file with **25–30 real-world DLm questions**:
- Direct code lookup: *"What is DLm0517E and does it call home?"*
- Symptom search: *"We're seeing VTE unexpected restart without clean shutdown — what message is that?"*
- Triage question: *"Which DLm errors are S1 severity?"*
- Edge case / negative test: *"What is DLm9999E?"* (Agent MUST say "not found", not hallucinate!)

Run your agent against all 25 cases automatically whenever you change your prompt, search algorithm, or model, and track:
- **Tool Accuracy:** Did it call the right tool?
- **Groundedness:** Did every claim match the JSON source?
- **Latency & Cost:** How fast and cheap is each query?

---

### Step 6: Build a Simple UI & Iterate
Once your CLI agent passes your evals:
1. Wrap it in a clean web UI using **Streamlit** (fastest in Python, ~50 lines) or **FastAPI + React/Next.js** (stronger full-stack portfolio piece).
2. Add **source citations** (e.g., *"Source: Dell DLm 7.0 System Messages Guide, p. 151"*).
3. Add a **thumbs up / thumbs down** feedback button so your DLm team can flag answers to improve.
4. **Later (on your work laptop):** Plug in internal team runbooks, past incident tickets, and Dell SolVe/Service Guides into the exact same tool architecture.

---

## 3. Career Transition Roadmap: Infrastructure/Storage → AI Engineer

Your background on a **DLm / Mainframe storage team** is a huge advantage — most junior AI applicants only build generic toy chatbots and don't understand production operations, SLAs, alert severities, or enterprise security.

### The 5 Skills Hiring Managers Actually Test For
1. **Python & APIs:** Clean Python, `pydantic` data validation, `FastAPI`, async calls, JSON parsing.
2. **RAG & Hybrid Search:** Chunking, metadata filtering, BM25 + vector search, reranking.
3. **Agent Design & Tool Calling:** Designing reliable tools, structured outputs, error handling, and multi-step workflows (e.g., MCP — Model Context Protocol).
4. **Evals & Observability:** Writing automated eval suites, measuring hallucination rates, tracing tool calls.
5. **Security & Enterprise Deployment:** PII/data privacy, RBAC, prompt injection defense, cost control, Docker deployment.

### 4-Week Learning Plan Using This Exact Project
- **Week 1:** Build the Python CLI agent with `lookup_message_code` + `search_messages` tools against `knowledge_base/dlm_messages.json`.
- **Week 2:** Add hybrid search (SQLite FTS5 or BM25 + embeddings) and a 25-case automated eval script.
- **Week 3:** Wrap it in a Streamlit or FastAPI web UI with severity badges (`S1`/`S2`/`S3`) and ConnectEMC indicators, plus a Docker container.
- **Week 4:** Polish the GitHub repo (using **only** public Dell documentation — zero company proprietary data!), write a clear architecture README with eval results, and demo it to your DLm team.

---

## 4. Public Dell Reference Links Collected
- **DLm 7.0 System Messages Guide (PDF, 467 pages):** `https://dl.dell.com/content/manual17758464-disk-library-for-mainframe-system-messages-guide-for-dlm2700-and-dlm8700.pdf?language=en-us`
- **DLm8700 Public Manuals & Docs:** `https://www.dell.com/support/home/en-us/product-support/product/disk-library-for-mainframe-dlm8700/docs`
- **DLm Command Processors & Utilities for z/OS Guide:** `https://www.dell.com/support/manuals/en-us/disk-library-for-mainframe-dlm8700/dlm_p_cmd_processors_and_utilities_for_z_os_guide/Overview?guid=guid-d4079f99-2f50-4185-9924-1f61ea78fa2a&lang=en-us`
- **DLm Documentation Hub KB (`000250844`):** `https://www.dell.com/support/kbdoc/en-us/000250844/disk-library-for-mainframe-documentation?lang=en`
- **DLm Public KB Articles (33+ articles):** `https://www.dell.com/support/product-details/en-us/product/disk-library-for-mainframe-dlm8700/resources/articles`
