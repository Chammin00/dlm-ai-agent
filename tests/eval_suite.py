"""
25-Case Automated AI Agent Evaluation Benchmark for the Dell DLm AI Agent.

Grades:
  - Exact Lookup Accuracy (6 cases)
  - Hybrid FTS5+RRF Symptom Retrieval Accuracy (6 cases)
  - Customer Certificates & Obsolete-KB Safety Guardrails (6 cases)
  - ConnectEMC & S1/S2/S3 Triage Accuracy (4 cases)
  - Anti-Hallucination Negative Controls (3 cases)

Usage:
  python tests/eval_suite.py --mode offline
  python tests/eval_suite.py --mode ollama --model llama3.1
  python tests/eval_suite.py --mode gemini --model gemini-2.5-flash
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "web"))

from dlm_agent import run_gemini_turn, run_ollama_turn  # noqa: E402
from server import _run_offline_deterministic  # noqa: E402


def grade_case(case: dict, answer: str) -> tuple[bool, list[str]]:
    ans_lower = answer.lower()
    failures = []
    for needle in case.get("must_contain", []):
        if needle.lower() not in ans_lower:
            failures.append(f"missing '{needle}'")
    for banned in case.get("must_not_contain", []):
        if banned.lower() in ans_lower:
            failures.append(f"contains banned '{banned}'")
    return (len(failures) == 0, failures)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 25-case DLm AI Agent Eval Benchmark")
    parser.add_argument("--mode", choices=["offline", "ollama", "gemini"], default="offline")
    parser.add_argument("--model", default="", help="Model name for ollama or gemini")
    args = parser.parse_args()

    cases = json.loads((ROOT / "tests" / "eval_cases.json").read_text(encoding="utf-8"))
    results = []
    by_cat = defaultdict(lambda: {"passed": 0, "total": 0})
    total_ms = 0.0

    print(f"=== Running {len(cases)}-Case DLm Eval Benchmark (mode={args.mode}) ===\n")

    for case in cases:
        t0 = time.perf_counter()
        if args.mode == "offline":
            answer, trace = _run_offline_deterministic(case["prompt"], version=case["version"])
        elif args.mode == "ollama":
            answer, trace = run_ollama_turn([], case["prompt"], model=args.model or "llama3.1", verbose=False)
        else:
            answer, trace = run_gemini_turn([], case["prompt"], model=args.model or "gemini-2.5-flash", verbose=False)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        total_ms += elapsed_ms

        passed, failures = grade_case(case, answer)
        cat = case["category"]
        by_cat[cat]["total"] += 1
        if passed:
            by_cat[cat]["passed"] += 1

        status = "PASS" if passed else "FAIL"
        tools_used = [t["tool"] for t in trace]
        print(f"[{status}] {case['id']:9s} ({elapsed_ms:5.1f}ms) tools={tools_used}" + (f" -> {failures}" if failures else ""))

        results.append(
            {
                "id": case["id"],
                "category": cat,
                "passed": passed,
                "failures": failures,
                "latency_ms": elapsed_ms,
                "tools_used": tools_used,
            }
        )

    passed_total = sum(1 for r in results if r["passed"])
    score_pct = round(100.0 * passed_total / len(cases), 1)
    avg_ms = round(total_ms / len(cases), 1)

    report = {
        "mode": args.mode,
        "model": args.model or ("deterministic-hybrid-rrf" if args.mode == "offline" else ""),
        "total_cases": len(cases),
        "passed": passed_total,
        "pass_rate_pct": score_pct,
        "avg_latency_ms": avg_ms,
        "by_category": dict(by_cat),
        "results": results,
    }
    report_path = ROOT / "tests" / "eval_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n=== EVAL SCORECARD ===")
    print(f"Overall: {passed_total}/{len(cases)} ({score_pct}%) | Avg Latency: {avg_ms} ms")
    for cat, stats in by_cat.items():
        pct = round(100.0 * stats["passed"] / stats["total"], 1)
        print(f"  - {cat:20s}: {stats['passed']}/{stats['total']} ({pct}%)")
    print(f"Saved report -> {report_path}")

    if passed_total != len(cases):
        sys.exit(1)


if __name__ == "__main__":
    main()
