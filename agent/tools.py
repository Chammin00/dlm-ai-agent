"""
Deterministic Tools for the Dell DLm AI Agent.

AI Engineering Lesson:
  Never rely on an LLM's memory for mainframe/storage error codes or certificate
  commands. Give the LLM small, fast, deterministic Python functions ("tools")
  that query your curated JSON knowledge bases and return exact, grounded facts.

Tools exposed to the LLM:
  1. lookup_dlm_code(code, version="5.5")
  2. search_dlm_messages(query, version="5.5", component="", severity="", limit=5)
  3. search_certificate_guidance(query)
  4. check_connectemc_and_alerts(code, version="5.5")
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from hybrid_search import HybridDLmIndex

KB_DIR = Path(__file__).resolve().parent.parent / "knowledge_base"


class DLmKnowledgeBase:
    """Loads DLm 5.5 (8500/2500), DLm 7.0 (8700/2700), Hybrid FTS5+RRF indexes, and Certificate KBs."""

    def __init__(self, kb_dir: Path = KB_DIR) -> None:
        self.kb_dir = kb_dir
        self.messages_by_version: dict[str, list[dict[str, Any]]] = {}
        self.index_by_version: dict[str, dict[str, dict[str, Any]]] = {}
        self.hybrid_by_version: dict[str, HybridDLmIndex] = {}

        for ver, filename in [("5.5", "dlm_5_5_messages.json"), ("7.0", "dlm_messages.json")]:
            path = kb_dir / filename
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                msgs = data.get("messages", [])
                self.messages_by_version[ver] = msgs
                idx: dict[str, dict[str, Any]] = {}
                for m in msgs:
                    idx[self._norm_code(m["code"])] = m
                    idx[self._norm_code(m.get("raw_code", ""))] = m
                self.index_by_version[ver] = idx
                self.hybrid_by_version[ver] = HybridDLmIndex(msgs, version=ver)

        cert_path = kb_dir / "dlm_certificate_kbs.json"
        self.cert_data: dict[str, Any] = (
            json.loads(cert_path.read_text(encoding="utf-8")) if cert_path.exists() else {}
        )

        custom_path = kb_dir / "custom_runbooks.json"
        self.custom_chunks: list[dict[str, Any]] = (
            json.loads(custom_path.read_text(encoding="utf-8")).get("chunks", [])
            if custom_path.exists()
            else []
        )

    @staticmethod
    def _norm_code(code: str) -> str:
        """Normalize inputs like 'dlm517e', 'DLm0517E', 'rc=10', 'KMIP rc=10'."""
        c = code.strip().upper().replace(" ", "")
        # Handle shorthand like DLM517E -> DLM0517E (4 digits)
        m = re.match(r"^(DLM)(\d{3})([IWE]?)$", c)
        if m:
            c = f"{m.group(1)}0{m.group(2)}{m.group(3)}"
        # Handle KMIP return codes: 'rc=10', '(rc=10)', 'KMIPrc=10' -> 'KMIPRC=10'
        km = re.match(r"^(?:KMIP)?\(?(RC=\d+)\)?$", c)
        if km:
            c = f"KMIP{km.group(1)}"
        return c


_KB: DLmKnowledgeBase | None = None


def get_kb() -> DLmKnowledgeBase:
    global _KB
    if _KB is None:
        _KB = DLmKnowledgeBase()
    return _KB


# ---------------------------------------------------------------------------
# Tool 1: Exact Code Lookup
# ---------------------------------------------------------------------------
def lookup_dlm_code(code: str, version: str = "5.5") -> dict[str, Any]:
    """
    Look up a specific Dell DLm message code (e.g., 'DLm0517E', 'DLm517E',
    'DLmT0201E', 'DLMAUT0007E', 'DLmV0198E', or 'KMIP rc=10').

    Args:
        code: The DLm message code or KMIP return code.
        version: '5.5' (default, for DLm8500/DLm2500) or '7.0' (for DLm8700/DLm2700).
    """
    kb = get_kb()
    norm = kb._norm_code(code)
    preferred = version if version in kb.index_by_version else "5.5"
    fallback = "7.0" if preferred == "5.5" else "5.5"

    # Try preferred version first, then fallback version
    for ver in (preferred, fallback):
        idx = kb.index_by_version.get(ver, {})
        if norm in idx:
            rec = idx[norm]
            also_in_other = norm in kb.index_by_version.get(
                "7.0" if ver == "5.5" else "5.5", {}
            )
            return {
                "found": True,
                "matched_version": ver,
                "applies_to_models": "DLm8500 / DLm2500" if ver == "5.5" else "DLm8700 / DLm2700",
                "also_present_in_other_version": also_in_other,
                "code": rec["code"],
                "component": rec["component"],
                "severity": rec["severity"],
                "alert_severity": rec.get("alert_severity") or "None listed",
                "generates_connectemc_by_default": rec.get("generates_connectemc_by_default", False),
                "message_text": rec.get("message_text", ""),
                "cause": rec.get("cause", ""),
                "action": rec.get("action", ""),
                "chapter": rec.get("chapter", ""),
                "pdf_page": rec.get("pdf_page"),
            }

        # If user omitted severity suffix (e.g., 'DLm0517'), match any suffix
        matches = [
            m for k, m in idx.items() if k.startswith(norm) and len(k) <= len(norm) + 1
        ]
        if matches:
            seen = {}
            for m in matches:
                seen[m["code"]] = {
                    "code": m["code"],
                    "severity": m["severity"],
                    "alert_severity": m.get("alert_severity") or "None listed",
                    "message_text": m.get("message_text", ""),
                    "cause": m.get("cause", ""),
                    "action": m.get("action", ""),
                    "pdf_page": m.get("pdf_page"),
                }
            return {
                "found": True,
                "matched_version": ver,
                "partial_code_matches": list(seen.values()),
            }

    return {
        "found": False,
        "code_searched": code,
        "note": (
            "Code not found in Dell DLm 5.5 (DLm8500/2500) or DLm 7.0 (DLm8700/2700) "
            "System Messages Guides. Verify the exact code or check z/OS Command Processor / Data Domain guides."
        ),
    }


# ---------------------------------------------------------------------------
# Tool 2: Symptom / Keyword Search Across DLm Messages
# ---------------------------------------------------------------------------
def search_dlm_messages(
    query: str,
    version: str = "5.5",
    component: str = "",
    severity: str = "",
    limit: int = 5,
) -> dict[str, Any]:
    """
    Hybrid Search (SQLite FTS5 BM25 + Vector Cosine + Reciprocal Rank Fusion)
    across DLm system messages by symptom, error phrase, component, or severity.

    Args:
        query: Plain-English symptom or log snippet (e.g., 'VOL1 label', 'KMIP certificate', 'broken pipe').
        version: '5.5' (DLm8500/2500, default), '7.0' (DLm8700/2700), or 'all'.
        component: Optional filter: 'DLm', 'KMIP', 'DLmT', 'DLMAUT', 'DLmV', 'DLmTeS'.
        severity: Optional filter: 'Error', 'Warning', 'Informational', or 'S1'/'S2'/'S3'.
        limit: Max results to return (1-10, default 5).
    """
    kb = get_kb()
    limit = max(1, min(int(limit), 10))
    versions = (
        ["5.5", "7.0"]
        if version == "all"
        else [version if version in kb.hybrid_by_version else "5.5"]
    )

    combined: list[tuple[float, str, dict[str, Any]]] = []
    for ver in versions:
        idx = kb.hybrid_by_version.get(ver)
        if idx is None:
            continue
        hits = idx.search(query=query, component=component, severity=severity, limit=limit)
        for rrf_score, rec in hits:
            combined.append((rrf_score, ver, rec))

    combined.sort(key=lambda x: x[0], reverse=True)
    results = []
    seen_codes = set()
    for rrf_score, ver, m in combined:
        key = (ver, m["code"])
        if key in seen_codes:
            continue
        seen_codes.add(key)
        results.append(
            {
                "dlm_version": ver,
                "code": m["code"],
                "component": m["component"],
                "severity": m["severity"],
                "alert_severity": m.get("alert_severity") or "",
                "generates_connectemc_by_default": m.get("generates_connectemc_by_default", False),
                "message_text": m.get("message_text", ""),
                "cause": m.get("cause", "")[:400],
                "action": m.get("action", "")[:400],
                "pdf_page": m.get("pdf_page"),
                "rrf_score": rrf_score,
            }
        )
        if len(results) >= limit:
            break

    return {
        "query": query,
        "search_engine": "hybrid_fts5_bm25_vector_rrf",
        "version_searched": version,
        "result_count": len(results),
        "results": results,
    }


# ---------------------------------------------------------------------------
# Tool 3: Customer Certificate Troubleshooting Playbook Search
# ---------------------------------------------------------------------------
def search_certificate_guidance(query: str) -> dict[str, Any]:
    """
    Search public Dell DLm & Data Domain certificate KB articles, DLMDRD SSL
    certificate installation steps, AT-TLS/RACF guidance, and KMIP certificate errors.

    Args:
        query: Certificate symptom or topic (e.g., 'dos2unix', 'encrypted private key',
               'apache -8179', 'KMIP chain of trust', 'expired Data Domain https', 'pkcs12').
    """
    kb = get_kb()
    tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9_-]{2,}", query)]
    q_lower = query.lower()

    kb_hits = []
    for item in kb.cert_data.get("public_kbs", []):
        blob = " ".join(
            [
                item.get("kb_number", ""),
                item.get("title", ""),
                " ".join(item.get("tags", [])),
                item.get("symptoms", ""),
                item.get("cause", ""),
                item.get("resolution", ""),
            ]
        ).lower()
        score = sum(2 for t in tokens if t in blob) + (5 if q_lower in blob else 0)
        if score > 0 or not tokens:
            kb_hits.append((score, item))
    kb_hits.sort(key=lambda x: x[0], reverse=True)

    guide_hits = []
    for sec in kb.cert_data.get("service_guide_extracts", []):
        blob = (sec.get("title", "") + " " + " ".join(sec.get("tags", [])) + " " + sec.get("content", "")).lower()
        score = sum(2 for t in tokens if t in blob) + (5 if q_lower in blob else 0)
        if score > 0:
            guide_hits.append(
                {
                    "title": sec["title"],
                    "pages": sec["pages"],
                    "url": sec["url"],
                    "excerpt": sec["content"][:1800],
                }
            )

    return {
        "query": query,
        "matching_kbs": [item for _, item in kb_hits[:4]],
        "matching_service_guide_sections": guide_hits[:1],
        "access_note": (
            "Note: Dell KB 000079759 ('How to update DLm site certificates') and the VTE "
            "Security Configuration Guide require a Dell corporate login and are not yet "
            "ingested in this public knowledge base."
        ),
    }


# ---------------------------------------------------------------------------
# Tool 4: ConnectEMC & Alert Severity Triage
# ---------------------------------------------------------------------------
def check_connectemc_and_alerts(code: str, version: str = "5.5") -> dict[str, Any]:
    """
    Quickly check whether a DLm message triggers a ConnectEMC call-home event
    by default and what System Alert Severity (S1/S2/S3) it carries.
    """
    res = lookup_dlm_code(code=code, version=version)
    if not res.get("found"):
        return res
    return {
        "code": res.get("code", code),
        "dlm_version": res.get("matched_version"),
        "severity": res.get("severity"),
        "alert_severity": res.get("alert_severity"),
        "generates_connectemc_by_default": res.get("generates_connectemc_by_default"),
        "message_text": res.get("message_text"),
        "triage_guidance": (
            "S1 = Critical/Immediate attention; S2 = High/Degraded service; "
            "S3 = Medium/Component error. ConnectEMC default can be customized via DLm Tool Menu."
        ),
    }


# ---------------------------------------------------------------------------
# Tool 5: Custom / Internal Runbooks & Private Dell Guides Search
# ---------------------------------------------------------------------------
def search_custom_runbooks(query: str, limit: int = 4) -> dict[str, Any]:
    """
    Search private/internal team runbooks and corporate Dell Service/Install/Security
    guides ingested via `python scripts/ingest_custom_docs.py` from `docs/custom/`.
    """
    kb = get_kb()
    if not kb.custom_chunks:
        return {
            "query": query,
            "result_count": 0,
            "results": [],
            "note": (
                "No custom runbooks ingested yet. Drop PDF/MD/TXT files into `docs/custom/` "
                "and run `python scripts/ingest_custom_docs.py`."
            ),
        }

    tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9_=-]{2,}", query)]
    q_lower = query.lower()
    scored = []
    for ch in kb.custom_chunks:
        blob = (ch.get("source", "") + " " + ch.get("content", "")).lower()
        score = sum(2 for t in tokens if t in blob) + (5 if q_lower in blob else 0)
        if score > 0:
            scored.append((score, ch))
    scored.sort(key=lambda x: x[0], reverse=True)
    hits = [
        {
            "source": ch["source"],
            "page": ch.get("page"),
            "chunk_id": ch["chunk_id"],
            "excerpt": ch["content"][:900],
            "score": sc,
        }
        for sc, ch in scored[: max(1, min(int(limit), 8))]
    ]
    return {"query": query, "result_count": len(hits), "results": hits}


# Tool registry & JSON schemas (used by BOTH Ollama and Gemini tool calling)
TOOL_FUNCTIONS = {
    "lookup_dlm_code": lookup_dlm_code,
    "search_dlm_messages": search_dlm_messages,
    "search_certificate_guidance": search_certificate_guidance,
    "check_connectemc_and_alerts": check_connectemc_and_alerts,
    "search_custom_runbooks": search_custom_runbooks,
}

OLLAMA_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "lookup_dlm_code",
            "description": "Look up an exact Dell DLm message code (e.g. DLm0517E, DLmT0201E, DLMAUT0007E, KMIP rc=10). Defaults to DLm 5.5 (DLm8500/DLm2500).",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Exact DLm message ID or KMIP rc code."},
                    "version": {"type": "string", "enum": ["5.5", "7.0"], "description": "DLm version: '5.5' for DLm8500/2500 (default), '7.0' for DLm8700/2700."},
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_dlm_messages",
            "description": "Search DLm system messages by symptom, error text, component, or severity (including S1/S2/S3 alerts).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Symptom or error phrase to search for."},
                    "version": {"type": "string", "enum": ["5.5", "7.0", "all"], "description": "DLm version to search (default '5.5')."},
                    "component": {"type": "string", "description": "Optional: DLm, KMIP, DLmT, DLMAUT, DLmV, DLmTeS."},
                    "severity": {"type": "string", "description": "Optional: Error, Warning, Informational, S1, S2, or S3."},
                    "limit": {"type": "integer", "description": "Max results (1-10, default 5)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_certificate_guidance",
            "description": "Search Dell DLm & Data Domain customer certificate troubleshooting KBs (dos2unix PEM, encrypted private key, Apache -8179, KMIP chain of trust, DLMDRD SSL, AT-TLS/RACF).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Certificate symptom, error, or topic."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_connectemc_and_alerts",
            "description": "Check if a DLm code generates a ConnectEMC call-home event by default and its S1/S2/S3 alert severity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Exact DLm message ID."},
                    "version": {"type": "string", "enum": ["5.5", "7.0"]},
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_custom_runbooks",
            "description": "Search internal team runbooks or corporate Dell Service/Install/Security guides ingested from docs/custom/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Procedure, command, or topic to search in custom runbooks."},
                    "limit": {"type": "integer", "description": "Max chunks to return (1-8, default 4)."},
                },
                "required": ["query"],
            },
        },
    },
]
