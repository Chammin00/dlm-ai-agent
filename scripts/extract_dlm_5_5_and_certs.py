"""
Extract:
1. All messages from Dell DLm 5.5 System Messages Guide (DLm8500 & DLm2500):
   - knowledge_base/dlm_5_5_messages.json
   - knowledge_base/dlm_5_5_messages.csv
2. DLMDRD SSL Certificates (Ch 6) & AT-TLS/RACF Certificates (Ch 8) from the
   public DLMDRD Software for DLm8500 with PowerMax Service Guide + 7 public
   Dell DLm Certificate KBs:
   - knowledge_base/dlm_certificate_kbs.json
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path
from pypdf import PdfReader

PDF_55 = Path("docs/dlm-5.5-system-messages-guide.pdf")
PDF_DLMDRD = Path("docs/dlmdrd-dlm8500-service-guide.pdf")
OUT_DIR = Path("knowledge_base")

MSG_HEADER_55_RE = re.compile(
    r"^(?:"
    r"(?:DLm|Dlm|DLM)(?:TeS|AUT|T|V)?\d{3,5}[IWE]?:?"
    r"(?:\s*\|\s*(?:DLm|Dlm|DLM)(?:TeS|AUT|T|V)?\d{3,5}[IWE]?)*"
    r"|\(rc=\d+\)"
    r")$"
)

FOOTER_55_RE = re.compile(r"^\d*\s*Disk Library for mainframe 5\.5.*$|^Disk Library for mainframe 5\.5.*$")
PAGE_NUM_RE = re.compile(r"^\d{1,3}$")


def clean_text(text: str) -> str:
    text = text.replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    return " ".join(lines).strip()


def classify_component(code: str) -> str:
    if code.startswith("(rc="):
        return "KMIP"
    u = code.upper()
    if u.startswith("DLMTES"):
        return "DLmTeS"
    if u.startswith("DLMAUT"):
        return "DLMAUT"
    if u.startswith("DLMT"):
        return "DLmT"
    if u.startswith("DLMV"):
        return "DLmV"
    return "DLm"


def classify_severity(code: str) -> tuple[str, str]:
    if code.startswith("(rc="):
        return ("", "KMIP Return Code")
    parts = [p.strip().rstrip(":") for p in code.split("|")]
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


def parse_55_connectemc(reader: PdfReader, start_idx: int, end_idx: int) -> dict:
    raw = "\n".join(reader.pages[i].extract_text(extraction_mode="layout") for i in range(start_idx, end_idx))
    ignored = sorted(set(re.findall(r"\bDLm\d{4}[IWE]\b", raw)))
    return {
        "rule": (
            "ConnectEMC events generate automatically for all error ('E') messages "
            "except DLmAUT*, DLmDRD*, and the default ignored list."
        ),
        "ignored_prefixes": ["DLMAUT", "DLMDRD"],
        "ignored_codes": ignored,
    }


def parse_55_alerts(reader: PdfReader, start_idx: int, end_idx: int) -> dict[str, dict]:
    alerts: dict[str, dict] = {}
    current_id = None
    for idx in range(start_idx, end_idx):
        txt = reader.pages[idx].extract_text(extraction_mode="layout")
        for raw_line in txt.splitlines():
            line = raw_line.replace("\u00a0", " ").strip()
            if not line or FOOTER_55_RE.match(line) or PAGE_NUM_RE.match(line):
                continue
            m = re.match(r"^((?:DLm|Dlm|DLM)(?:TeS|AUT|T|V)?\d{3,5}[IWE]?)\s+(S\d)\s+(.*)$", line)
            if m:
                code, sev, text = m.group(1), m.group(2), m.group(3).strip()
                if code.startswith("Dlm"):
                    code = "DLm" + code[3:]
                alerts[code.upper()] = {
                    "code": code,
                    "alert_severity": sev,
                    "alert_text": text,
                    "pdf_page": idx + 1,
                }
                current_id = code.upper()
            elif current_id and not line.startswith(("CHAPTER ", "DLm System Alert", "System alerts", "Table ", "Message ID", "SR", "System messages")):
                alerts[current_id]["alert_text"] = (alerts[current_id]["alert_text"] + " " + line).strip()
    return alerts


def parse_dlm_5_5() -> None:
    reader = PdfReader(str(PDF_55))
    total_pages = len(reader.pages)

    chapter_names = {
        1: "DLm System Messages",
        2: "DLm KMIP System Messages",
        3: "z/OS System Messages",
        4: "DLm Healthcheck Messages",
        5: "DLMAUT System Messages",
        6: "DLm TeS System Messages",
        7: "DLm vutil System Messages",
    }

    # Find Chapter 8 (ConnectEMC) and Chapter 9 (System Alerts)
    ch8_idx = None
    ch9_idx = None
    for i in range(250, total_pages):
        t = reader.pages[i].extract_text()
        if "CHAPTER 8" in t and ch8_idx is None:
            ch8_idx = i
        if "CHAPTER 9" in t and ch9_idx is None:
            ch9_idx = i

    messages: list[dict] = []
    current_chapter = 1
    current_msg: dict | None = None
    field = None  # "message" | "description" | "system_action" | "user_action"

    def flush():
        nonlocal current_msg
        if current_msg is not None:
            current_msg["message_text"] = clean_text("\n".join(current_msg["_msg"]))
            desc = clean_text("\n".join(current_msg["_desc"]))
            sys_act = clean_text("\n".join(current_msg["_sys_act"]))
            usr_act = clean_text("\n".join(current_msg["_usr_act"]))
            current_msg["description"] = desc
            current_msg["system_action"] = sys_act
            current_msg["user_action"] = usr_act
            # Also provide unified cause/action fields matching 7.0 schema
            current_msg["cause"] = (f"{desc} {sys_act}".strip() if sys_act and sys_act != "None." else desc)
            current_msg["action"] = usr_act
            for k in ("_msg", "_desc", "_sys_act", "_usr_act"):
                del current_msg[k]
            messages.append(current_msg)
            current_msg = None

    for page_idx in range(5, ch8_idx):
        pdf_page_num = page_idx + 1
        txt = reader.pages[page_idx].extract_text(extraction_mode="layout")
        for raw_line in txt.splitlines():
            line = raw_line.replace("\u00a0", " ").strip()
            if not line or FOOTER_55_RE.match(line) or PAGE_NUM_RE.match(line):
                continue

            ch_m = re.match(r"^CHAPTER\s+([1-7])$", line)
            if ch_m:
                flush()
                current_chapter = int(ch_m.group(1))
                field = None
                continue

            if line in chapter_names.values():
                continue

            if MSG_HEADER_55_RE.match(line):
                flush()
                code = line.rstrip(":")
                if code.startswith("Dlm"):
                    code = "DLm" + code[3:]
                display_code = f"KMIP {code.strip('()')}" if code.startswith("(rc=") else code
                sev_code, sev_label = classify_severity(code)
                current_msg = {
                    "code": display_code,
                    "raw_code": code,
                    "dlm_version": "5.5",
                    "models": ["DLm8500", "DLm2500"],
                    "chapter_number": current_chapter,
                    "chapter": chapter_names[current_chapter],
                    "component": classify_component(code),
                    "severity_code": sev_code,
                    "severity": sev_label,
                    "pdf_page": pdf_page_num,
                    "_msg": [],
                    "_desc": [],
                    "_sys_act": [],
                    "_usr_act": [],
                }
                field = "message"
                continue

            if current_msg is None:
                continue

            # Strip leading bullet characters used in DLm 5.5 guide
            stripped = re.sub(r"^[•\-\*]\s*", "", line)
            if stripped.startswith("Description:"):
                field = "description"
                rest = stripped[len("Description:"):].strip()
                if rest:
                    current_msg["_desc"].append(rest)
                continue
            if stripped.startswith("System Action:"):
                field = "system_action"
                rest = stripped[len("System Action:"):].strip()
                if rest:
                    current_msg["_sys_act"].append(rest)
                continue
            if stripped.startswith("User Action:"):
                field = "user_action"
                rest = stripped[len("User Action:"):].strip()
                if rest:
                    current_msg["_usr_act"].append(rest)
                continue

            if field == "message":
                current_msg["_msg"].append(line)
            elif field == "description":
                current_msg["_desc"].append(line)
            elif field == "system_action":
                current_msg["_sys_act"].append(line)
            elif field == "user_action":
                current_msg["_usr_act"].append(line)

    flush()

    connectemc = parse_55_connectemc(reader, ch8_idx, ch9_idx)
    alerts = parse_55_alerts(reader, ch9_idx, total_pages)
    ignored_set = {c.upper() for c in connectemc["ignored_codes"]}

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

    payload = {
        "source_document": {
            "title": "Dell Technologies Disk Library for mainframe 5.5 System Messages Guide (DLm8500 & DLm2500)",
            "version": "5.5.0.0",
            "models": ["DLm8500", "DLm2500"],
            "url": "https://dl.dell.com/content/manual54360263-dell-technologies-disk-library-for-mainframe-5-5-system-messages-guide.pdf?language=en-us",
            "total_pages": total_pages,
        },
        "stats": {
            "total_messages": len(messages),
            "by_component": dict(Counter(m["component"] for m in messages)),
            "by_severity": dict(Counter(m["severity"] for m in messages)),
            "system_alerts_mapped": sum(1 for m in messages if m["alert_severity"]),
            "connectemc_default_enabled": sum(1 for m in messages if m["generates_connectemc_by_default"]),
        },
        "messages": messages,
    }

    (OUT_DIR / "dlm_5_5_messages.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    csv_fields = [
        "code",
        "dlm_version",
        "component",
        "severity",
        "alert_severity",
        "generates_connectemc_by_default",
        "message_text",
        "description",
        "system_action",
        "user_action",
        "chapter",
        "pdf_page",
    ]
    with (OUT_DIR / "dlm_5_5_messages.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(messages)

    print("=== DLm 5.5 (8500/2500) EXTRACTION ===")
    print(json.dumps(payload["stats"], indent=2))
    print(f"ConnectEMC ignored: {len(connectemc['ignored_codes'])} | Alerts: {len(alerts)}")


def build_certificate_playbook() -> None:
    """Extract DLMDRD SSL + AT-TLS/RACF sections and combine with 7 public Dell Certificate KBs."""
    reader = PdfReader(str(PDF_DLMDRD))
    ch6_ssl_text = "\n\n".join(
        f"[Page {p+1}]\n{reader.pages[p].extract_text()}" for p in range(27, 34)
    )
    ch8_attls_text = "\n\n".join(
        f"[Page {p+1}]\n{reader.pages[p].extract_text()}" for p in range(35, 42)
    )

    cert_kb_data = {
        "topic": "DLm Customer Certificates Troubleshooting & Procedures (Public Dell Sources)",
        "note": (
            "Includes 7 public Dell KB articles on DLm / Data Domain certificates plus "
            "Chapter 6 (DLMDRD SSL Certificates) and Chapter 8 (AT-TLS / RACF Certificates) "
            "from the public DLMDRD Software for DLm8500 with PowerMax Service Guide. "
            "Note: KB 000079759 ('How to update DLm site certificates') and the full VTE "
            "Security Configuration / Service Guides require a Dell corporate login."
        ),
        "public_kbs": [
            {
                "kb_number": "000210189",
                "title": "DLm: Failed to find a key related to the certificate",
                "status": "Active",
                "applies_to": ["DLm8500", "DLm2500", "DLm System Manager (DSM)"],
                "url": "https://www.dell.com/support/kbdoc/en-us/000210189/dlm-error-failed-to-find-a-key-related-to-the-certificate-presented-when-uploading-server-certificate-pem-file?lang=en",
                "tags": ["certificate", "pem", "dos2unix", "dsm", "upload", "key", "line endings"],
                "symptoms": (
                    "Uploading server certificate and key concatenated file via DLm System Manager (DSM) "
                    "fails with: 'Certificate upload failed', 'Successfully added new certificate', "
                    "'Deleted certificate nicknamed _test_cert', 'Failed to find a key related to the certificate'."
                ),
                "cause": "DLm System Manager requires the concatenated certificate/key PEM file to use UNIX (LF) line endings, not Windows (CRLF).",
                "resolution": (
                    "1. Verify the PEM file concatenates both the server certificate(s) and the unencrypted private key.\n"
                    "2. Convert line endings to UNIX format: `dos2unix filename.pem` (e.g., `dos2unix new_certificate.pem`).\n"
                    "3. Re-upload the PEM file in DLm System Manager.\n"
                    "4. If still failing, open a Dell SR referencing KB 000210189."
                ),
            },
            {
                "kb_number": "000186921",
                "title": "Unable to start DLm System Manager after upgrading to version 5.3.0.x with a signed certificate, or after uploading a signed certificate when at version 5.3.0.x",
                "status": "Active",
                "applies_to": ["DLm8500", "DLm2500", "DLm 5.3.0.x", "DLm System Manager (DSM)"],
                "url": "https://www.dell.com/support/kbdoc/en-us/000186921/unable-to-start-dlm-system-manager-after-upgrading-to-version-5-3-0-x-with-a-signed-certificate-or-after-uploading-a-signed-certificate-when-at-version-5-3-0-x?lang=en",
                "tags": ["certificate", "signed certificate", "dsm", "5.3.0.x", "certmanager", "upgrade", "reboot", "failover"],
                "symptoms": (
                    "Opening the DLm System Manager home page returns blank/nothing after upgrading to 5.3.0.x "
                    "with an existing signed certificate, or after reboot/failover following a signed certificate upload at 5.3.0.x."
                ),
                "cause": "Code defect in the `certmanager` script preventing DLm System Manager from loading when customer-signed certificates are installed.",
                "resolution": "Open a Service Request on Dell Support referencing KB 000186921.",
            },
            {
                "kb_number": "000081911",
                "title": "DLm: ENCRYPTED Certificates Cannot Be Loaded When Using DLMDR",
                "status": "Active",
                "applies_to": ["DLm8500", "DLMDR", "DLMDRD", "PowerMax"],
                "url": "https://www.dell.com/support/kbdoc/en-us/000081911/dlm-encrypted-certificates-cannot-be-loaded-when-using-dlmdr?lang=en",
                "tags": ["certificate", "encrypted private key", "passphrase", "openssl", "dlmdr", "dlmdrd", "ssl"],
                "symptoms": (
                    "With SSL enabled on the DLm Console DR tab, config load logs: "
                    "'WARNING skip DLm DR service configuration update, SSL settings are not valid / "
                    "REASON: private key file /opt/dlm_drd/certs/dlmaut-privkey.pem does not exist', "
                    "and /var/log/dlmtools/dlmdrlog reports 'NON-SSL Server initialized!'."
                ),
                "cause": "DLm does not permit passphrase-encrypted private key certificates (headers starting with `-----BEGIN ENCRYPTED PRIVATE KEY-----`).",
                "resolution": (
                    "1. Strip the passphrase encryption using OpenSSL:\n"
                    "   `openssl rsa -in dlm8500.privkey.pem -out dlm8500.deckey.pem`\n"
                    "2. Confirm the output key begins with `-----BEGIN RSA PRIVATE KEY-----`.\n"
                    "3. Install per DLMDRD Software for DLm8500 with PowerMax Service Guide Chapter 6 (DLMDRD SSL Certificates Installation)."
                ),
            },
            {
                "kb_number": "000050140",
                "title": "DLm Console certificate install fails, unable to restart apache",
                "status": "OBSOLETE - DO NOT USE OLD WORKAROUND",
                "applies_to": ["DLm8500", "DLm2500", "DLm Console", "Apache"],
                "url": "https://www.dell.com/support/kbdoc/en-us/000050140/dlm-console-certificate-install-fails-unable-to-restart-apache?lang=en",
                "tags": ["certificate", "apache", "rcapache2", "nss", "DLmServerCert", "-8179", "unknown issuer", "self-signed", "obsolete"],
                "symptoms": (
                    "Updating a DLm Console site certificate fails on `rcapache2 restart`, making DLm Console inaccessible. "
                    "/var/log/apache2/error_log shows: `Unable to verify certificate 'DLmServerCert'` and "
                    "`SSL Library Error: -8179 Certificate is signed by an unknown issuer`."
                ),
                "cause": "A self-signed certificate was installed on the DLm without proper CA trust chain validation.",
                "resolution": (
                    "CRITICAL WARNING: This KB is OBSOLETE. Do NOT disable `NSSEnforceValidCerts off` in `nss.conf` "
                    "(that old workaround disables required security checks). Follow Dell corporate KB 000079759 "
                    "('How to update DLm site certificates', requires Dell login) or open a Dell SR."
                ),
            },
            {
                "kb_number": "000198864",
                "title": "Data Domain: Web UI Inaccessible Due to Expired https Certificate",
                "status": "Active",
                "applies_to": ["DLm8500", "DLm2500", "PowerProtect Data Domain"],
                "url": "https://www.dell.com/support/kbdoc/en-us/000198864/data-domain-gui-issues-due-to-expired-https-certificate?lang=en",
                "tags": ["certificate", "expired", "https", "data domain", "trusted-ca", "apache", "gui", "zero downtime"],
                "symptoms": "HTTP 404 / Apache errors or Data Domain Web UI inaccessible when DD HTTPS (1-year) or trusted-ca (6-year) certificates expire.",
                "cause": "Expired HTTPS or CA certificate on the backend Data Domain.",
                "resolution": (
                    "Inspect with `adminaccess certificate show` on Data Domain and renew/regenerate. "
                    "DLm-specific reassurance: DLm does NOT use HTTP/HTTPS to communicate with Data Domain, "
                    "so Data Domain HTTPS certificate updates can be performed WITHOUT interrupting DLm tape mount processing."
                ),
            },
            {
                "kb_number": "000211676",
                "title": "Data Domain: Configuring external key manager (KMIP) fails when there is a chain of trust for the KMIP server certificate",
                "status": "Active",
                "applies_to": ["DLm8500", "DLm2500", "Data Domain", "KMIP"],
                "url": "https://www.dell.com/support/kbdoc/en-us/000211676/data-domain-configuring-external-key-manager-kmip-fails?lang=en",
                "tags": ["certificate", "kmip", "chain of trust", "intermediate ca", "tls", "-300", "data domain"],
                "symptoms": (
                    "Configuring external KMIP on Data Domain fails TLS validation: "
                    "`ERROR: Failed validating server, error code = -300, error_msg = There was an error with the TLS connection` "
                    "and `Status: Offline: ** KMIP is not configured correctly`."
                ),
                "cause": "KMIP server certificate is signed by an intermediate CA (chain of trust), and DDOS CLI/UI does not allow importing multiple CA certificates in a chain.",
                "resolution": "Contact Dell Data Domain Support to manually assemble the KMIP certificate chain file via BASH access (no downtime required).",
            },
            {
                "kb_number": "000184479",
                "title": "DLm attached Data Domain alert: Error communicating with ESRS server",
                "status": "Active",
                "applies_to": ["DLm8500", "DLm2500", "Data Domain", "ESRS", "ConnectEMC"],
                "url": "https://www.dell.com/support/kbdoc/en-us/000184479/dlm-attached-data-domain-alert-error-communicating-with-esrs-server-esrs-server-name?lang=en",
                "tags": ["esrs", "connectemc", "401", "EVT-SMTOOL-00003", "data domain", "gateway"],
                "symptoms": (
                    "DLm Console and Data Domain report `EVT-SMTOOL-00003: Error communicating with ESRS gateway` "
                    "and `support connectemc test` fails with `HTTP request error (401)`."
                ),
                "cause": "ESRS/ConnectEMC gateway configuration mismatch on Data Domain behind DLm.",
                "resolution": (
                    "Validate the SRS/VE IP in DLm tools and verify Data Domain's `support connectemc config show`, "
                    "`support connectemc test`, `net hosts show`, and `net show set` mappings match DLm."
                ),
            },
        ],
        "service_guide_extracts": [
            {
                "title": "DLMDRD Software for DLm8500 with PowerMax Service Guide — Chapter 6: DLMDRD SSL Certificates Installation",
                "url": "https://dl.dell.com/content/manual27238981-dlmdrd-software-for-dlm8500-with-powermax-service-guide.pdf?language=en-us",
                "pages": "28-34",
                "tags": ["dlmdrd", "ssl", "pkcs12", "pfx", "openssl", "private key", "certificate install", "dlm8500"],
                "content": ch6_ssl_text,
            },
            {
                "title": "DLMDRD Software for DLm8500 with PowerMax Service Guide — Chapter 8: AT-TLS & RACF Digital Certificates on Mainframe",
                "url": "https://dl.dell.com/content/manual27238981-dlmdrd-software-for-dlm8500-with-powermax-service-guide.pdf?language=en-us",
                "pages": "36-42",
                "tags": ["at-tls", "racf", "keyring", "mainframe", "digital certificate", "dlmdrd", "dlm8500"],
                "content": ch8_attls_text,
            },
        ],
    }

    (OUT_DIR / "dlm_certificate_kbs.json").write_text(
        json.dumps(cert_kb_data, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"=== CERTIFICATE PLAYBOOK SAVED: {len(cert_kb_data['public_kbs'])} KBs + 2 Service Guide Chapters ===")


if __name__ == "__main__":
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    parse_dlm_5_5()
    build_certificate_playbook()
