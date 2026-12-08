"""
FastAPI Backend for the Dell DLm AI Support Agent Console.

Run:
  uvicorn web.server:app --reload --port 8000
Then open http://127.0.0.1:8000 in your browser.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "agent"))

from dlm_agent import list_ollama_models, run_gemini_turn, run_ollama_turn  # noqa: E402
from tools import (  # noqa: E402
    check_connectemc_and_alerts,
    get_kb,
    lookup_dlm_code,
    search_certificate_guidance,
    search_dlm_messages,
)

app = FastAPI(title="Dell DLm AI Support Agent", version="1.0.0")

# In-memory session histories keyed by session_id
SESSIONS: dict[str, list[dict[str, Any]]] = {}


class ChatRequest(BaseModel):
    message: str
    provider: str = "ollama"  # "ollama" | "gemini" | "offline"
    model: str = ""
    version: str = "5.5"
    session_id: str = "default"
    api_key: str = ""


def _run_offline_deterministic(message: str, version: str) -> tuple[str, list[dict[str, Any]]]:
    """
    Deterministic fallback mode (works 100% offline with zero LLM).
    Routes exact DLm codes, certificate queries, and symptom searches directly
    to our tools and formats a grounded operator report.
    """
    trace: list[dict[str, Any]] = []
    lower = message.lower()

    # 1. Check for explicit DLm / KMIP codes in the prompt
    code_match = re.search(
        r"\b(?:DLm(?:TeS|AUT|T|V)?\d{3,5}[IWE]?|rc=\d+)\b", message, re.IGNORECASE
    )
    if code_match:
        code = code_match.group(0)
        res = lookup_dlm_code(code=code, version=version)
        trace.append({"tool": "lookup_dlm_code", "args": {"code": code, "version": version}, "result": res})
        if res.get("found") and "code" in res:
            lines = [
                f"### {res['code']} — {res['severity']} (DLm {res['matched_version']} / {res['applies_to_models']})",
                f"- **Alert Severity:** `{res['alert_severity']}` | **ConnectEMC Call-Home (Default):** `{'Yes' if res['generates_connectemc_by_default'] else 'No'}`",
                f"- **Message Text:** `{res['message_text']}`",
                f"- **Cause:** {res['cause'] or 'Not specified.'}",
                f"- **Recommended Action:** {res['action'] or 'Not specified.'}",
                f"- **Source:** {res['chapter']}, PDF p. {res['pdf_page']}",
            ]
            return ("\n".join(lines), trace)
        return (f"Code `{code}` was not found in the DLm 5.5 or 7.0 System Messages Guide.", trace)

    # 2. Check for certificate-related questions
    cert_keywords = ("cert", "ssl", "tls", "pem", "pfx", "pkcs", "kmip", "apache", "dos2unix", "8179", "key", "expired", "racf", "attls", "at-tls")
    if any(k in lower for k in cert_keywords):
        res = search_certificate_guidance(message)
        trace.append({"tool": "search_certificate_guidance", "args": {"query": message}, "result": res})
        kbs = res.get("matching_kbs", [])
        if kbs:
            top = kbs[0]
            lines = [
                f"### KB {top['kb_number']} — {top['title']}",
                f"- **Status:** `{top['status']}` | **Applies To:** {', '.join(top['applies_to'])}",
                f"- **Symptoms:** {top['symptoms']}",
                f"- **Cause:** {top['cause']}",
                f"- **Resolution:**\n{top['resolution']}",
                f"- **Reference:** {top['url']}",
            ]
            if len(kbs) > 1:
                others = ", ".join(f"KB {k['kb_number']} ({k['title']})" for k in kbs[1:3])
                lines.append(f"\n**Other related KBs:** {others}")
            return ("\n".join(lines), trace)

    # 3. General symptom search
    res = search_dlm_messages(query=message, version=version, limit=4)
    trace.append({"tool": "search_dlm_messages", "args": {"query": message, "version": version, "limit": 4}, "result": res})
    hits = res.get("results", [])
    if not hits:
        return ("No matching DLm messages found for that symptom. Try a specific code (e.g., `DLm0517E`) or shorter keywords.", trace)

    lines = [f"### Top DLm {version} Message Matches for `{message}`"]
    for h in hits:
        alert = f" | Alert: `{h['alert_severity']}`" if h.get("alert_severity") else ""
        emc = " | ConnectEMC: `Yes`" if h.get("generates_connectemc_by_default") else ""
        lines.append(
            f"\n**{h['code']}** ({h['severity']}{alert}{emc}) — p. {h['pdf_page']}\n"
            f"- `{h['message_text']}`\n"
            f"- **Action:** {h['action'] or 'See cause details.'}"
        )
    return ("\n".join(lines), trace)


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(ROOT_DIR / "web" / "index.html")


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    kb = get_kb()
    ollama_models = list_ollama_models()
    key = os.environ.get("GEMINI_API_KEY", "")
    key_mode = "vertex_express" if key.startswith("AQ.") else ("ai_studio" if key else "not_set")
    return {
        "kb": {
            "dlm_5_5_count": len(kb.messages_by_version.get("5.5", [])),
            "dlm_7_0_count": len(kb.messages_by_version.get("7.0", [])),
            "cert_kb_count": len(kb.cert_data.get("public_kbs", [])),
        },
        "ollama": {
            "running": len(ollama_models) > 0,
            "models": ollama_models,
        },
        "gemini": {
            "configured": bool(key),
            "key_mode": key_mode,
        },
    }


@app.get("/api/lookup")
def api_lookup(code: str, version: str = "5.5") -> dict[str, Any]:
    return lookup_dlm_code(code=code, version=version)


@app.get("/api/search")
def api_search(
    q: str,
    version: str = "5.5",
    component: str = "",
    severity: str = "",
    limit: int = 8,
) -> dict[str, Any]:
    return search_dlm_messages(
        query=q, version=version, component=component, severity=severity, limit=limit
    )


@app.get("/api/certificates")
def api_certificates(q: str = "") -> dict[str, Any]:
    return search_certificate_guidance(query=q)


@app.get("/api/triage")
def api_triage(code: str, version: str = "5.5") -> dict[str, Any]:
    return check_connectemc_and_alerts(code=code, version=version)


@app.post("/api/chat")
def api_chat(req: ChatRequest) -> dict[str, Any]:
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    session_key = f"{req.provider}:{req.session_id}"
    history = SESSIONS.setdefault(session_key, [])

    try:
        if req.provider == "offline":
            answer, trace = _run_offline_deterministic(req.message, version=req.version)
            return {"answer": answer, "tool_trace": trace, "provider": "offline"}

        if req.provider == "gemini":
            model = req.model or "gemini-2.5-flash"
            answer, trace = run_gemini_turn(
                history=history,
                user_text=req.message,
                model=model,
                api_key=req.api_key or None,
                verbose=False,
            )
            return {"answer": answer, "tool_trace": trace, "provider": "gemini", "model": model}

        if req.provider == "ollama":
            model = req.model or "llama3.1"
            answer, trace = run_ollama_turn(
                history=history,
                user_text=req.message,
                model=model,
                verbose=False,
            )
            return {"answer": answer, "tool_trace": trace, "provider": "ollama", "model": model}

        raise HTTPException(status_code=400, detail=f"Unsupported provider: {req.provider}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/reset")
def api_reset(session_id: str = "default") -> dict[str, str]:
    for key in list(SESSIONS.keys()):
        if key.endswith(f":{session_id}"):
            del SESSIONS[key]
    return {"status": "reset"}
