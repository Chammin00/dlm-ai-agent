"""
Extract all customer-facing Dell Disk Library for mainframe (DLm) system messages,
error codes, causes, recommended actions, ConnectEMC rules, and System Alert severities
from the official Dell DLm System Messages Guide PDF (v7.0.0.0).

Outputs:
  - knowledge_base/dlm_messages.json
  - knowledge_base/dlm_errors_and_warnings.json
  - knowledge_base/dlm_messages.csv
  - knowledge_base/dlm_connectemc_and_alerts.json
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path
from pypdf import PdfReader

PDF_PATH = Path("docs/dlm-system-messages-guide-v7.0.pdf")
OUT_DIR = Path("knowledge_base")

# Regex for message headers across Chapters 1-6:
#   - Chapter 1: DLm0000I, Dlm0010I, DLm0517E, etc.
#   - Chapter 2: (rc=1), (rc=10), etc.
#   - Chapter 3: DLmT0201E, etc.
#   - Chapter 4: DLMAUT0000E, DLmAUT..., etc.
#   - Chapter 5: DLmTeS0001E, etc.
#   - Chapter 6: DLmV0001E, etc.
MSG_HEADER_RE = re.compile(
    r"^(?:"
    r"(?:DLm|Dlm|DLM)(?:TeS|AUT|T|V)?\d{3,5}[IWE]?"
    r"(?:\s*\|\s*(?:DLm|Dlm|DLM)(?:TeS|AUT|T|V)?\d{3,5}[IWE]?)*"
    r"|\(rc=\d+\)"
    r")$"
)

CHAPTER_HEADER_RE = re.compile(r"^Chapter\s+([1-8])\d*$")
FOOTER_RE = re.compile(r"^DLm\s+7\.0\.0\s+Message\s+Guide$")
PAGE_NUM_RE = re.compile(r"^\d{1,3}$")


def clean_text(text: str) -> str:
    """Normalize whitespace and non-breaking spaces while preserving readable paragraphs."""
    text = text.replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    return " ".join(lines).strip()


def classify_component(code: str, chapter_num: int) -> str:
    if code.startswith("(rc="):
        return "KMIP"
    upper = code.upper()
    if upper.startswith("DLMTES"):
        return "DLmTeS"
    if upper.startswith("DLMAUT"):
        return "DLMAUT"
    if upper.startswith("DLMT"):
        return "DLmT"
    if upper.startswith("DLMV"):
        return "DLmV"
    if upper.startswith("DLM"):
        return "DLm"
    return f"Chapter{chapter_num}"


def classify_severity(code: str) -> tuple[str, str]:
    if code.startswith("(rc="):
        return ("", "KMIP Return Code")
    # Handle compound IDs like "DLm1234W | DLm1234E" by inspecting suffixes
    parts = [p.strip() for p in code.split("|")]
    suffixes = {p[-1].upper() for p in parts if p and p[-1].upper() in {"E", "W", "I"}}
    if "E" in suffixes and "W" in suffixes:
        return ("W/E", "Warning/Error")
    if "E" in suffixes:
        return ("E", "Error")
    if "W" in suffixes:
        return ("W", "Warning")
    if "I" in suffixes:
        return ("I", "Informational")
    return ("", "Unknown")


def parse_connectemc_ignore(reader: PdfReader, start_idx: int, end_idx: int) -> dict:
    """Parse Chapter 7 (ConnectEMC Events) ignore list."""
    raw_lines = []
    for idx in range(start_idx, end_idx):
        txt = reader.pages[idx].extract_text(extraction_mode="layout")
        raw_lines.append(txt)
    combined = "\n".join(raw_lines)
    ignored_codes = sorted(set(re.findall(r"\bDLm\d{4}[IWE]\b", combined)))
    return {
        "rule": (
            "ConnectEMC events generate automatically for all error ('E') messages "
            "except DLmAUT*, DLmDRD*, and the default ignored list below. "
            "ConnectEMC events are not generated for non-error ('I'/'W') messages."
        ),
        "ignored_prefixes": ["DLMAUT", "DLMDRD"],
        "ignored_codes": ignored_codes,
    }


def parse_system_alerts(reader: PdfReader, start_idx: int, end_idx: int) -> dict[str, dict]:
    """Parse Chapter 8 (DLm System Alerts) severity mapping table."""
    alerts: dict[str, dict] = {}
    current_id = None
    for idx in range(start_idx, end_idx):
        txt = reader.pages[idx].extract_text(extraction_mode="layout")
        for raw_line in txt.splitlines():
            line = raw_line.replace("\u00a0", " ").strip()
            if not line or FOOTER_RE.match(line) or PAGE_NUM_RE.match(line):
                continue
            if line.startswith("Chapter ") or line in {"DLm System Alerts", "System alerts", "Cause", "Action", "None."}:
                continue
            if line.startswith("Message ID"):
                continue
            m = re.match(r"^((?:DLm|Dlm|DLM)(?:TeS|AUT|T|V)?\d{3,5}[IWE]?)\s+(S\d)\s+(.*)$", line)
            if m:
                msg_id, sev, msg_text = m.group(1), m.group(2), m.group(3).strip()
                # Normalize leading Dlm -> DLm
                if msg_id.startswith("Dlm"):
                    msg_id = "DLm" + msg_id[3:]
                alerts[msg_id.upper()] = {
                    "code": msg_id,
                    "alert_severity": sev,
                    "alert_text": msg_text,
                    "pdf_page": idx + 1,
                }
                current_id = msg_id.upper()
            elif current_id and not line.startswith("System messages are") and not line.startswith("Dell Technologies."):
                # Continuation line of previous alert message text
                alerts[current_id]["alert_text"] = (
                    alerts[current_id]["alert_text"] + " " + line
                ).strip()
    return alerts


def parse_chapters_1_to_6(reader: PdfReader, start_idx: int, end_idx: int) -> list[dict]:
    """Parse Chapters 1-6 message definitions in layout mode."""
    chapter_names = {
        1: "DLm system messages",
        2: "DLm KMIP system messages",
        3: "DLm Healthcheck messages",
        4: "DLMAUT system messages",
        5: "DLm TeS system messages",
        6: "DLm vutil system messages",
    }

    messages: list[dict] = []
    current_chapter = 1
    current_msg: dict | None = None
    field = None  # "message" | "cause" | "action"

    def flush_current():
        nonlocal current_msg
        if current_msg is not None:
            current_msg["message_text"] = clean_text("\n".join(current_msg["_msg_lines"]))
            current_msg["cause"] = clean_text("\n".join(current_msg["_cause_lines"]))
            current_msg["action"] = clean_text("\n".join(current_msg["_action_lines"]))
            del current_msg["_msg_lines"]
            del current_msg["_cause_lines"]
            del current_msg["_action_lines"]
            messages.append(current_msg)
            current_msg = None

    for page_idx in range(start_idx, end_idx):
        pdf_page_num = page_idx + 1
        txt = reader.pages[page_idx].extract_text(extraction_mode="layout")
        for raw_line in txt.splitlines():
            line = raw_line.replace("\u00a0", " ").strip()
            if not line:
                continue
            if FOOTER_RE.match(line) or PAGE_NUM_RE.match(line):
                continue

            ch_match = CHAPTER_HEADER_RE.match(line)
            if ch_match:
                ch_num = int(ch_match.group(1))
                if ch_num in chapter_names:
                    flush_current()
                    current_chapter = ch_num
                    field = None
                continue

            if line in chapter_names.values():
                continue

            # Check for a new message header
            if MSG_HEADER_RE.match(line):
                flush_current()
                code = line
                if code.startswith("Dlm"):
                    code = "DLm" + code[3:]
                if code.startswith("(rc="):
                    display_code = f"KMIP {code.strip('()')}"
                else:
                    display_code = code
                sev_code, sev_label = classify_severity(code)
                current_msg = {
                    "code": display_code,
                    "raw_code": code,
                    "chapter_number": current_chapter,
                    "chapter": chapter_names[current_chapter],
                    "component": classify_component(code, current_chapter),
                    "severity_code": sev_code,
                    "severity": sev_label,
                    "pdf_page": pdf_page_num,
                    "_msg_lines": [],
                    "_cause_lines": [],
                    "_action_lines": [],
                }
                field = "message"
                continue

            if current_msg is None:
                continue

            if line == "Cause":
                field = "cause"
                continue
            if line == "Action":
                field = "action"
                continue

            if field == "message":
                current_msg["_msg_lines"].append(line)
            elif field == "cause":
                current_msg["_cause_lines"].append(line)
            elif field == "action":
                current_msg["_action_lines"].append(line)

    flush_current()
    return messages


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    reader = PdfReader(str(PDF_PATH))
    total_pages = len(reader.pages)

    # Locate exact chapter 7 & 8 start pages
    ch7_idx = None
    ch8_idx = None
    for i in range(440, total_pages):
        t = reader.pages[i].extract_text(extraction_mode="layout")
        if "ConnectEMC Events" in t and ch7_idx is None:
            ch7_idx = i
        if "DLm System Alerts" in t and ch8_idx is None:
            ch8_idx = i

    print(f"Total PDF pages: {total_pages} | Ch7 start: {ch7_idx + 1} | Ch8 start: {ch8_idx + 1}")

    messages = parse_chapters_1_to_6(reader, start_idx=53, end_idx=ch7_idx)
    connectemc = parse_connectemc_ignore(reader, start_idx=ch7_idx, end_idx=ch8_idx)
    alerts = parse_system_alerts(reader, start_idx=ch8_idx, end_idx=total_pages)

    ignored_set = {c.upper() for c in connectemc["ignored_codes"]}

    # Enrich messages with ConnectEMC default behavior + System Alert severity
    for m in messages:
        key = m["raw_code"].upper()
        alert_info = alerts.get(key)
        m["alert_severity"] = alert_info["alert_severity"] if alert_info else ""
        if m["severity_code"] in {"E", "W/E"}:
            if m["component"].upper() in {"DLMAUT", "DLMDRD"} or key in ignored_set:
                m["generates_connectemc_by_default"] = False
            elif m["component"] == "DLm":
                m["generates_connectemc_by_default"] = True
            else:
                m["generates_connectemc_by_default"] = False
        else:
            m["generates_connectemc_by_default"] = False

    # Build full JSON payload
    payload = {
        "source_document": {
            "title": "Disk Library for mainframe System Messages Guide for DLm2700 and DLm8700",
            "version": "7.0.0.0",
            "published": "November 2024",
            "url": "https://dl.dell.com/content/manual17758464-disk-library-for-mainframe-system-messages-guide-for-dlm2700-and-dlm8700.pdf?language=en-us",
            "total_pages": total_pages,
        },
        "stats": {
            "total_messages": len(messages),
            "by_component": dict(Counter(m["component"] for m in messages)),
            "by_severity": dict(Counter(m["severity"] for m in messages)),
            "system_alerts_mapped": sum(1 for m in messages if m["alert_severity"]),
            "connectemc_default_enabled": sum(
                1 for m in messages if m["generates_connectemc_by_default"]
            ),
        },
        "messages": messages,
    }

    (OUT_DIR / "dlm_messages.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    errors_and_warnings = [
        m for m in messages if m["severity_code"] in {"E", "W", "W/E"} or m["component"] == "KMIP"
    ]
    (OUT_DIR / "dlm_errors_and_warnings.json").write_text(
        json.dumps(
            {
                "source_document": payload["source_document"],
                "total_entries": len(errors_and_warnings),
                "messages": errors_and_warnings,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    (OUT_DIR / "dlm_connectemc_and_alerts.json").write_text(
        json.dumps(
            {
                "connectemc": connectemc,
                "system_alerts_count": len(alerts),
                "system_alerts": list(alerts.values()),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    csv_fields = [
        "code",
        "component",
        "severity",
        "alert_severity",
        "generates_connectemc_by_default",
        "message_text",
        "cause",
        "action",
        "chapter",
        "pdf_page",
    ]
    with (OUT_DIR / "dlm_messages.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(messages)

    print("\n=== EXTRACTION SUMMARY ===")
    print(json.dumps(payload["stats"], indent=2))
    print(f"ConnectEMC ignored codes parsed: {len(connectemc['ignored_codes'])}")
    print(f"Chapter 8 System Alerts parsed: {len(alerts)}")
    missing_text = [m["code"] for m in messages if not m["message_text"]]
    missing_cause = [m["code"] for m in messages if not m["cause"]]
    print(f"Missing message_text: {len(missing_text)} | Missing cause: {len(missing_cause)}")
    if missing_text[:10]:
        print("Sample missing_text:", missing_text[:10])


if __name__ == "__main__":
    main()
