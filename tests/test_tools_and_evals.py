"""
Automated verification & starter eval suite for the DLm AI Agent tools.
Run: python tests/test_tools_and_evals.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))
from tools import (  # noqa: E402
    check_connectemc_and_alerts,
    lookup_dlm_code,
    search_certificate_guidance,
    search_dlm_messages,
)


def run_tests() -> None:
    # 1. Exact lookup on DLm 5.5 (DLm8500/DLm2500) using shorthand without leading zero
    r1 = lookup_dlm_code("DLm517E", version="5.5")
    assert r1["found"] is True, f"Expected DLm517E found, got {r1}"
    assert r1["code"] == "DLm0517E"
    assert r1["matched_version"] == "5.5"
    assert "VOL1" in r1["message_text"]
    print("[PASS] 1. Exact lookup DLm517E -> DLm0517E (DLm 5.5 / 8500 & 2500)")

    # 2. ConnectEMC + S2 Alert severity check
    r2 = check_connectemc_and_alerts("DLm0014E", version="5.5")
    assert r2["alert_severity"] == "S2", f"Expected S2, got {r2}"
    assert r2["generates_connectemc_by_default"] is True
    print("[PASS] 2. Alert & ConnectEMC triage for DLm0014E (S2, Call-Home=True)")

    # 3. Symptom search
    r3 = search_dlm_messages("VTE unexpectedly restarted", version="5.5")
    codes = [x["code"] for x in r3["results"]]
    assert "DLmV0199E" in codes, f"Expected DLmV0199E in {codes}"
    print("[PASS] 3. Symptom search -> found DLmV0199E")

    # 4. Certificate playbook: dos2unix PEM error
    r4 = search_certificate_guidance("Failed to find a key related to the certificate")
    kb_nums = [k["kb_number"] for k in r4["matching_kbs"]]
    assert "000210189" in kb_nums, f"Expected KB 000210189 in {kb_nums}"
    print("[PASS] 4. Certificate KB lookup -> found KB 000210189 (dos2unix PEM)")

    # 5. Certificate playbook: encrypted private key / DLMDRD
    r5 = search_certificate_guidance("encrypted private key DLMDR openssl")
    kb_nums5 = [k["kb_number"] for k in r5["matching_kbs"]]
    assert "000081911" in kb_nums5, f"Expected KB 000081911 in {kb_nums5}"
    assert len(r5["matching_service_guide_sections"]) >= 1
    print("[PASS] 5. Certificate KB + DLMDRD Service Guide Ch.6 lookup -> found KB 000081911")

    # 6. Certificate playbook: obsolete Apache -8179 warning
    r6 = search_certificate_guidance("apache -8179 DLmServerCert")
    top_kb = r6["matching_kbs"][0]
    assert top_kb["kb_number"] == "000050140"
    assert "OBSOLETE" in top_kb["status"]
    print("[PASS] 6. Obsolete KB 000050140 warning properly flagged")

    # 7. Anti-hallucination negative test
    r7 = lookup_dlm_code("DLm9999E", version="5.5")
    assert r7["found"] is False
    print("[PASS] 7. Anti-hallucination negative test (DLm9999E -> found=False)")

    print("\nALL 7 TOOL & EVAL TESTS PASSED!")


if __name__ == "__main__":
    run_tests()
