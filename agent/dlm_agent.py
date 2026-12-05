"""
Dell DLm AI Support Agent — Supports BOTH Google Gemini AND Local Ollama.

Zero extra pip installs required (uses standard `requests` library).
Defaults to DLm 5.5 (DLm8500 / DLm2500) since most field cases are on 8500/2500,
and seamlessly checks DLm 7.0 (DLm8700 / DLm2700) as well.

Usage examples:
  # Interactive chat with Gemini (uses your GEMINI_API_KEY env var)
  python agent/dlm_agent.py --provider gemini

  # Single question with Gemini
  python agent/dlm_agent.py --provider gemini --ask "Customer gets Failed to find a key related to the certificate in DSM"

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

# Ensure `agent/` imports work whether run from project root or inside `agent/`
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
    """Convert our shared tool schemas to Gemini REST functionDeclarations format."""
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


def _execute_tool(name: str, args: dict[str, Any], verbose: bool = True) -> dict[str, Any]:
    if verbose:
        print(f"  [TOOL CALL] {name}({json.dumps(args)})")
    fn = TOOL_FUNCTIONS.get(name)
    if fn is None:
        return {"error": f"Unknown tool: {name}"}
    try:
        return fn(**args)
    except Exception as exc:
        return {"error": f"Tool execution error: {exc}"}


# ---------------------------------------------------------------------------
# Provider 1: Google Gemini REST Agent Loop
# ---------------------------------------------------------------------------
def run_gemini_turn(
    history: list[dict[str, Any]],
    user_text: str,
    model: str = "gemini-2.5-flash",
    verbose: bool = True,
) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set.")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    history.append({"role": "user", "parts": [{"text": user_text}]})

    for _step in range(6):  # Max 6 tool-calling rounds per user turn
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": history,
            "tools": _gemini_tool_declarations(),
            "generationConfig": {"temperature": 0.1},
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=60)
        if not resp.ok:
            raise RuntimeError(f"Gemini API HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()

        candidates = data.get("candidates", [])
        if not candidates:
            return "No response returned by Gemini."

        content = candidates[0]["content"]
        parts = content.get("parts", [])
        history.append(content)

        fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if not fn_calls:
            text_out = "\n".join(p.get("text", "") for p in parts if "text" in p).strip()
            return text_out

        # Execute each tool call and send results back to Gemini
        response_parts = []
        for fc in fn_calls:
            result = _execute_tool(fc["name"], fc.get("args", {}), verbose=verbose)
            response_parts.append(
                {
                    "functionResponse": {
                        "name": fc["name"],
                        "response": {"result": result},
                    }
                }
            )
        history.append({"role": "user", "parts": response_parts})

    return "Reached maximum tool-calling steps without a final answer."


# ---------------------------------------------------------------------------
# Provider 2: Local Ollama Agent Loop (100% Offline)
# ---------------------------------------------------------------------------
def run_ollama_turn(
    history: list[dict[str, Any]],
    user_text: str,
    model: str = "llama3.1",
    base_url: str = "http://localhost:11434",
    verbose: bool = True,
) -> str:
    if not history:
        history.append({"role": "system", "content": SYSTEM_PROMPT})
    history.append({"role": "user", "content": user_text})

    for _step in range(6):
        payload = {
            "model": model,
            "messages": history,
            "tools": OLLAMA_TOOL_SCHEMAS,
            "stream": False,
            "options": {"temperature": 0.1},
        }
        resp = requests.post(f"{base_url}/api/chat", json=payload, timeout=120)
        resp.raise_for_status()
        msg = resp.json()["message"]
        history.append(msg)

        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return (msg.get("content") or "").strip()

        for tc in tool_calls:
            fn_info = tc["function"]
            raw_args = fn_info.get("arguments", {})
            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            result = _execute_tool(fn_info["name"], args, verbose=verbose)
            history.append(
                {
                    "role": "tool",
                    "name": fn_info["name"],
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    return "Reached maximum tool-calling steps without a final answer."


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
            return run_gemini_turn(history, q, model=model, verbose=verbose)
        return run_ollama_turn(history, q, model=model, verbose=verbose)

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
