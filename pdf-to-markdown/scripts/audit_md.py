#!/usr/bin/env python3
"""Quality gate — compare <root>/md against <root>/pdf and report defects.

Exit 0 only when every chapter PDF has a Markdown file that is complete:
no failure markers, no text-extraction fallback, a plausible text density,
and the marker/provenance schema figure-extraction depends on. Run this after
convert_docling.py, before using the Markdown.

A chapter converted by an older schema looks perfectly healthy by text alone
while being invisible to figure-extraction, so a missing provenance/chNN.json
is reported as STALE (Elias ch24/ch29 were found that way).

Usage:
  python audit_md.py --root "Output/Book Name"
  python audit_md.py --root "Output/Book Name" --min-kb-per-page 1.5
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pypdf import PdfReader

BAD_PATTERNS = {
    "docling_failed": re.compile(r"docling failed", re.I),
    "fallback_text": re.compile(r"pypdf fallback", re.I),
    "failed_batch": re.compile(r"FAILED pages", re.I),
    "empty_pages": re.compile(r"no extractable content", re.I),
}

MARKER_RE = re.compile(r"<!--\s*(?:FIGURE:|TABLE_START:)", re.I)
BACK_MATTER_STEM = "99_Back_Matter"
BACK_MATTER_CHAPTER = 9999


def chapter_num_from_stem(stem: str) -> int | None:
    if stem.casefold() == BACK_MATTER_STEM.casefold():
        return BACK_MATTER_CHAPTER
    match = re.match(r"^(\d+)", stem)
    return int(match.group(1)) if match else None


def provenance_path(root: Path, stem: str) -> Path | None:
    """provenance/chNN.json for a chapter stem, whichever padding was used."""
    ch = chapter_num_from_stem(stem)
    if ch is None:
        return None
    prov_dir = root / "provenance"
    for name in (f"ch{ch:02d}.json", f"ch{ch}.json"):
        p = prov_dir / name
        if p.exists():
            return p
    return None


def schema_defect(prov: Path | None, text: str) -> str:
    """Why figure-extraction would be blind to this chapter, '' if it is fine.

    A chapter can legitimately have no figures or tables (Elias ch24/ch29), so
    the absence of markers only matters when provenance says elements exist.
    """
    if prov is None:
        return "no provenance/chNN.json"
    if MARKER_RE.search(text):
        return ""
    try:
        elements = json.loads(prov.read_text(encoding="utf-8")).get("elements") or []
    except (OSError, ValueError):
        return "unreadable provenance/chNN.json"
    if elements:
        return f"{len(elements)} provenance element(s) but no FIGURE/TABLE markers"
    return ""


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--min-kb-per-page", type=float, default=1.5)
    args = ap.parse_args()

    root = Path(args.root)
    pdf_dir, md_dir = root / "pdf", root / "md"
    pdfs = sorted(pdf_dir.glob("*.pdf"))
    if not pdfs:
        print(f"No PDFs in {pdf_dir}")
        return 1

    ok = thin = bad = missing = stale = 0
    total_kb = 0.0
    problems: list[str] = []
    stale_chapters: list[int] = []

    for pdf in pdfs:
        md = md_dir / f"{pdf.stem}.md"
        pages = len(PdfReader(str(pdf)).pages)
        if not md.exists():
            missing += 1
            problems.append(f"MISSING  {pdf.name}")
            continue

        text = md.read_text(encoding="utf-8", errors="replace")
        kb = md.stat().st_size / 1024
        total_kb += kb
        density = kb / max(pages, 1)
        hits = {k: len(p.findall(text)) for k, p in BAD_PATTERNS.items()}
        hard = hits["docling_failed"] + hits["fallback_text"] + hits["failed_batch"]

        prov = provenance_path(root, pdf.stem)
        if hard:
            bad += 1
            detail = ", ".join(f"{k}={v}" for k, v in hits.items() if v)
            problems.append(f"BAD      {pdf.name[:60]}  ({detail})")
        elif defect := schema_defect(prov, text):
            stale += 1
            chapter = chapter_num_from_stem(pdf.stem)
            if chapter is not None:
                stale_chapters.append(chapter)
            problems.append(f"STALE    {pdf.name[:60]}  ({defect})")
        elif density < args.min_kb_per_page:
            thin += 1
            problems.append(
                f"THIN     {pdf.name[:60]}  ({density:.2f} KB/page over {pages} pages)"
            )
        else:
            ok += 1
        if hits["empty_pages"]:
            problems.append(
                f"note     {pdf.name[:60]}  {hits['empty_pages']} blank page(s) — "
                "usually figure-only pages, verify a sample"
            )

    print(f"Root: {root}")
    print(
        f"chapters={len(pdfs)} ok={ok} thin={thin} stale={stale} bad={bad} "
        f"missing={missing} markdown={total_kb / 1024:.1f} MB"
    )
    for line in problems:
        print("  " + line)

    if bad or missing:
        print("\nRerun the affected chapters:")
        print('  python scripts/convert_docling.py --root "<root>" --only <nums> --chunk 2 --force')
        return 2
    if stale:
        nums = ",".join(str(c) for c in sorted(stale_chapters))
        print(
            "\nSTALE chapters predate the marker/provenance schema — "
            "figure-extraction cannot see their figures. Reconvert:"
        )
        print(f'  python scripts/convert_docling.py --root "<root>" --only {nums} --force')
        return 2
    if thin:
        print("\nTHIN chapters may be legitimately image-heavy — spot-check before rerunning.")
        return 1
    print("\nAll chapters complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
