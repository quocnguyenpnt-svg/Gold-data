#!/usr/bin/env python3
"""Repair provenance written with MediaBox page sizes (pre-2026-07-31 books).

`docling_worker._page_size` used to report the MediaBox while Docling lays its
bboxes out in the CropBox, so `page_width`/`page_height` and every derived
`bbox_xyxy` are shifted wherever the two boxes differ. Docling itself does not
need to run again — the raw `bbox` is untouched, only the page size and the
flip are wrong — so this rewrites both in place.

Touches `provenance/ch*.json` and their `md/*.prov.json` mirrors.

Usage:
  python repair_provenance_pagesize.py --root "<book>"            # dry-run
  python repair_provenance_pagesize.py --root "<book>" --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parent))

from docling_worker import _bbox_xyxy, _page_size  # noqa: E402

ELEMENT_LISTS = ("elements", "tables", "pictures")


def repair_doc(data: dict, pdf_dir: Path) -> tuple[int, float]:
    """Rewrite page size + bbox_xyxy in place. Returns (n_fixed, max_drift)."""
    src = data.get("source_pdf")
    pdf = pdf_dir / src if src else None
    if not (pdf and pdf.exists()):
        return 0, 0.0
    reader = PdfReader(str(pdf))

    n_fixed = 0
    max_drift = 0.0
    for key in ELEMENT_LISTS:
        for el in data.get(key) or []:
            page = int(el.get("page") or el.get("page_in_chapter") or 0)
            if not page:
                continue
            pw, ph = _page_size(reader, page)
            drift = abs(float(el.get("page_height") or ph) - ph)
            if drift <= 0.01 and el.get("page_width") == pw:
                continue
            max_drift = max(max_drift, drift)
            el["page_width"] = pw
            el["page_height"] = ph
            if el.get("bbox"):
                el["bbox_xyxy"] = _bbox_xyxy(el["bbox"], ph)
            n_fixed += 1
    return n_fixed, max_drift


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    root = Path(args.root)
    pdf_dir = root / "pdf"
    targets = sorted((root / "provenance").glob("ch*.json")) + sorted(
        (root / "md").glob("*.prov.json")
    )
    if not targets:
        print(f"No provenance under {root}")
        return 1

    total_files = 0
    total_els = 0
    worst = 0.0
    for path in targets:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"  SKIP {path.name}: {exc}")
            continue
        n, drift = repair_doc(data, pdf_dir)
        if not n:
            continue
        total_files += 1
        total_els += n
        worst = max(worst, drift)
        print(f"  {path.name}: {n} elements, drift {drift:.1f}pt")
        if args.apply:
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )

    print(
        f"\nDone. files={total_files} elements={total_els} "
        f"max_drift={worst:.1f}pt apply={args.apply}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
