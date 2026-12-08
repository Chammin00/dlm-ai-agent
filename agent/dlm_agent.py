"""
Dell DLm AI Support Agent Engine — Supports Google Gemini (AI Studio & Vertex AI Express),
Local Ollama, and a shared `ask_agent()` function used by both the CLI and FastAPI Web UI.

Usage examples:
  # Interactive chat with Gemini (AI Studio `AIza...` or Vertex Express `AQ...`)
  python agent/dlm_agent.py --provider gemini

  # Interactive chat with local Ollama (100% offline)
  python agent/dlm_agent.py --provider ollama --model llama3.1
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tools import OLLAMA_TOOL_SCHEMAS, TOOL_FUNCTIONS  # noqa: E402

SYSTEM_PROMPT = """You are a senior Dell Disk Library for mainframe (DLm) Technical Support AI Agent.
Your team primarily supports DLm8500 and DLm2500 (DLm 5.5.x), as well as newer DLm8700 and DLm2700 (DLm 7.0.x).

CRITICAL RULES (Anti-Hallucination & Enterprise Safety):
1. ALWAYS call your tools before answering any DLm error code, symptom, alert severity, ConnectEMC, or certificate question. Never answer from memory.
2. Default to DLm version "5.5" (DLm8500/DLm2500) unless the user specifically mentions DLm8700, DLm2700, or DLm 7.0.
3. If a code is NOT found by your tools, explicitly say it is not in the DLm 5.5 or 7.0 System Messages Guide — NEVER invent causes, actions, or VTE commands.
4. For customer certificate issues, ALWAYS call `search_certificate_guidance` (and `search_dlm_messages` with component="KMIP" if KMIP is involved).
   - If KB 000050140 comes up, explicitly warn that it is OBSOLETE and they MUST NOT set `NSSEnforceValidCerts off`.
   - If the customer needs general VTE site certificate replacement steps, note that Dell KB 000079759 and the VTE Security Configuration Guide require a Dell corporate login.
5. Structure every troubleshooting response clearly:
   - **Code / Topic & Severity** (include `S1/S2/S3` alert severity and ConnectEMC call-home status when applicable)
   - **Root Cause**
   - **Recommended Action** (exact commands/steps from the tool output only)
   - **Source Citation** (DLm version, PDF page, or Dell KB number)
"""


def _gemini_tool_declarations() -> list[dict[str, Any]]:
    """Convert shared tool schemas to Gemini REST functionDeclarations format."""
    decls = []
    for t in OLLAMA_TOOL_SCHEMAS:
        fn = t["function"]
        decls.append(
            {
                "name": fn["name"],
                "description": fn["description"],
                "parameters": fn["parameters"],
            }
        )
    return [{"functionDeclarations": decls}]


def _execute_tool(
    name: str,
    args: dict[str, Any],
    trace: list[dict[str, Any]],
    verbose: bool = True,
) -> dict[str, Any]:
    if verbose:
        print(f"  [TOOL CALL] {name}({json.dumps(args)})")
    fn = TOOL_FUNCTIONS.get(name)
    if fn is None:
        result: dict[str, Any] = {"error": f"Unknown tool: {name}"}
    else:
        try:
            result = fn(**args)
        except Exception as exc:
            result = {"error": f"Tool execution error: {exc}"}

    trace.append({"tool": name, "args": args, "result": result})
    return result


def _gemini_endpoint_for_key(api_key: str, model: str) -> str:
    """Auto-route Vertex AI Express keys (`AQ.`) vs. AI Studio keys (`AIza`)."""
    if api_key.startswith("AQ."):
        return f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent"
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def run_gemini_turn(
    history: list[dict[str, Any]],
    user_text: str,
    model: str = "gemini-2.5-flash",
    api_key: str | None = None,
    verbose: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Set a Google AI Studio key (AIza...) or Vertex AI Express key (AQ...)."
        )

    url = _gemini_endpoint_for_key(key, model)
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    history.append({"role": "user", "parts": [{"text": user_text}]})
    trace: list[dict[str, Any]] = []

    for _step in range(6):
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": history,
            "tools": _gemini_tool_declarations(),
            "generationConfig": {"temperature": 0.1},
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=60)
        if not resp.ok:
            raise RuntimeError(f"Gemini API HTTP {resp.status_code}: {resp.text[:350]}")
        data = resp.json()

        candidates = data.get("candidates", [])
        if not candidates:
            return ("No response returned by Gemini.", trace)

        content = candidates[0]["content"]
        parts = content.get("parts", [])
        history.append(content)

        fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if not fn_calls:
            text_out = "\n".join(p.get("text", "") for p in parts if "text" in p).strip()
            return (text_out, trace)

        response_parts = []
        for fc in fn_calls:
            result = _execute_tool(fc["name"], fc.get("args", {}), trace=trace, verbose=verbose)
            response_parts.append(
                {
                    "functionResponse": {
                        "name": fc["name"],
                        "response": {"result": result},
                    }
                }
            )
        history.append({"role": "user", "parts": response_parts})

    return ("Reached maximum tool-calling steps without a final answer.", trace)


def run_ollama_turn(
    history: list[dict[str, Any]],
    user_text: str,
    model: str = "llama3.1",
    base_url: str | None = None,
    verbose: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    base_url = (base_url or os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
    if not history:
        history.append({"role": "system", "content": SYSTEM_PROMPT})
    history.append({"role": "user", "content": user_text})
    trace: list[dict[str, Any]] = []

    for _step in range(6):
        payload = {
            "model": model,
            "messages": history,
            "tools": OLLAMA_TOOL_SCHEMAS,
            "stream": False,
            "options": {"temperature": 0.1},
        }
        try:
            resp = requests.post(f"{base_url}/api/chat", json=payload, timeout=120)
        except requests.ConnectionError as exc:
            raise RuntimeError(
                f"Could not connect to Ollama at {base_url}. Make sure Ollama is running (`ollama serve`)."
            ) from exc

        if not resp.ok:
            raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:350]}")

        msg = resp.json()["message"]
        history.append(msg)

        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return ((msg.get("content") or "").strip(), trace)

        for tc in tool_calls:
            fn_info = tc["function"]
            raw_args = fn_info.get("arguments", {})
            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            result = _execute_tool(fn_info["name"], args, trace=trace, verbose=verbose)
            history.append(
                {
                    "role": "tool",
                    "name": fn_info["name"],
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    return ("Reached maximum tool-calling steps without a final answer.", trace)


def list_ollama_models(base_url: str | None = None) -> list[str]:
    """Return locally installed Ollama models if the daemon is running."""
    base_url = (base_url or os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
    try:
        resp = requests.get(f"{base_url}/api/tags", timeout=2)
        if resp.ok:
            return [m["name"] for m in resp.json().get("models", [])]
    except Exception:
        pass
    return []


def main() -> None:
    parser = argparse.ArgumentParser(description="Dell DLm AI Support Agent (Gemini + Ollama)")
    parser.add_argument("--provider", choices=["gemini", "ollama"], default="gemini")
    parser.add_argument("--model", default="", help="Model name (default: gemini-2.5-flash or llama3.1)")
    parser.add_argument("--ask", default="", help="Single question mode (exits after answering)")
    parser.add_argument("--quiet", action="store_true", help="Hide [TOOL CALL] debug trace")
    args = parser.parse_args()

    model = args.model or ("gemini-2.5-flash" if args.provider == "gemini" else "llama3.1")
    history: list[dict[str, Any]] = []
    verbose = not args.quiet

    def ask_once(q: str) -> str:
        if args.provider == "gemini":
            ans, _ = run_gemini_turn(history, q, model=model, verbose=verbose)
            return ans
        ans, _ = run_ollama_turn(history, q, model=model, verbose=verbose)
        return ans

    if args.ask:
        print(ask_once(args.ask))
        return

    print(f"=== Dell DLm AI Agent ({args.provider.upper()} | {model}) ===")
    print("Covers DLm 5.5 (8500/2500), DLm 7.0 (8700/2700), & Public Certificate KBs.")
    print("Type 'exit' or 'quit' to stop.\n")

    while True:
        try:
            q = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q or q.lower() in {"exit", "quit"}:
            break
        try:
            answer = ask_once(q)
            print(f"\nDLm Agent>\n{answer}\n")
        except Exception as exc:
            print(f"\n[ERROR] {exc}\n")


if __name__ == "__main__":
    main()
