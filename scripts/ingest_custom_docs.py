"""
Drop-in Runbook & Private Guide Ingester for the Dell DLm AI Agent.

When you are on your work network with Dell corporate Service Guides, Installation
Guides, Security Configuration Guides, KB 000079759, or internal team runbooks:
  1. Drop any `.pdf`, `.md`, or `.txt` files into `docs/custom/`
  2. Run: `python scripts/ingest_custom_docs.py`
  3. Restart the DLm AI Agent — it automatically indexes and searches them via
     the `search_custom_runbooks` tool (and `docs/custom/` + `custom_runbooks.json`
     are gitignored so private company docs are never accidentally pushed to GitHub!).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
CUSTOM_DOCS_DIR = ROOT / "docs" / "custom"
OUT_PATH = ROOT / "knowledge_base" / "custom_runbooks.json"


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 180) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return []
    chunks = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + chunk_size)
        chunks.append(clean[start:end].strip())
        if end == len(clean):
            break
        start = max(0, end - overlap)
    return chunks


def ingest() -> None:
    CUSTOM_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    records = []

    files = sorted(
        p for p in CUSTOM_DOCS_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in {".pdf", ".md", ".txt"}
    )

    for path in files:
        rel = str(path.relative_to(CUSTOM_DOCS_DIR))
        if path.suffix.lower() == ".pdf":
            reader = PdfReader(str(path))
            for page_idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                for c_idx, chunk in enumerate(chunk_text(txt), start=1):
                    records.append(
                        {
                            "source": rel,
                            "page": page_idx,
                            "chunk_id": f"{rel}#p{page_idx}-c{c_idx}",
                            "content": chunk,
                        }
                    )
        else:
            txt = path.read_text(encoding="utf-8", errors="ignore")
            for c_idx, chunk in enumerate(chunk_text(txt), start=1):
                records.append(
                    {
                        "source": rel,
                        "page": None,
                        "chunk_id": f"{rel}#c{c_idx}",
                        "content": chunk,
                    }
                )

    payload = {
        "source_dir": "docs/custom",
        "file_count": len(files),
        "chunk_count": len(records),
        "chunks": records,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Ingested {len(files)} file(s) -> {len(records)} searchable chunks in {OUT_PATH}")


if __name__ == "__main__":
    ingest()
