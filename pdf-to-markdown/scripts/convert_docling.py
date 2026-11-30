#!/usr/bin/env python3
"""Step 2 — convert <root>/pdf/*.pdf to <root>/md/*.md with Docling.

Every Docling call is a subprocess (docling_worker.py) over a small page
range written to <root>/temp_pdf/. When a range fails — std::bad_alloc, a
hard abort, anything — the range is halved and each half retried, recursing
down to a single page. A single page that still fails is retried with
table structure kept on (GC + backoff), then recorded as a failure marker.

Also merges per-slice provenance into <root>/provenance/ch{NN}.json
(and legacy <root>/md/<stem>.prov.json) so figure-extraction can locate
each table/picture by page + bbox.

Chapter PDFs in <root>/pdf are opened read-only and never modified.

Usage:
  python convert_docling.py --root "Output/Book Name"
  python convert_docling.py --root "Output/Book Name" --chunk 4
  python convert_docling.py --root "Output/Book Name" --only 17,18 --force
"""
from __future__ import annotations

import argparse
import gc
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from pypdf import PdfReader

WORKER = Path(__file__).resolve().parent / "docling_worker.py"
FAIL_MARK = "docling failed"
TABLE_MARK = "TABLE_START:"
FIGURE_MARK = "<!-- FIGURE:"
BACK_MATTER_STEM = "99_Back_Matter"
BACK_MATTER_CHAPTER = 9999


def is_back_matter(stem: str) -> bool:
    return stem.casefold() == BACK_MATTER_STEM.casefold()


def short_id(pdf: Path, index: int) -> str:
    """Short ASCII temp-file id — long chapter titles blow past Windows MAX_PATH."""
    if is_back_matter(pdf.stem):
        return "cback"
    m = re.match(r"^(\d+)", pdf.stem)
    return f"c{m.group(1)}" if m else f"c{index:03d}"


def chapter_num(pdf: Path) -> int:
    # 99_Back_Matter is a filename convention, not clinical chapter 99.
    # Give it a collision-free internal id for provenance and marker ids.
    if is_back_matter(pdf.stem):
        return BACK_MATTER_CHAPTER
    m = re.match(r"^(\d+)", pdf.stem)
    return int(m.group(1)) if m else 0


def part_is_good(part: Path) -> bool:
    if not part.exists():
        return False
    text = part.read_text(encoding="utf-8", errors="replace")
    return bool(text.strip()) and FAIL_MARK not in text


def load_prov(part: Path) -> dict:
    path = Path(str(part) + ".prov.json")
    if not path.exists():
        return {"tables": [], "pictures": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"tables": [], "pictures": []}


class Converter:
    def __init__(self, args):
        self.root = Path(args.root)
        self.pdf_dir = self.root / "pdf"
        self.md_dir = self.root / "md"
        self.temp_dir = self.root / "temp_pdf"
        self.chunk = args.chunk
        self.force = args.force
        self.python = args.python or sys.executable
        self.require_table_meta = not args.allow_legacy_md
        self.log_lines: list[str] = []
        self.log_path = self.md_dir / "conversion_log.txt"

    def log(self, msg: str) -> None:
        print(msg, flush=True)
        self.log_lines.append(msg)
        self.log_path.write_text("\n".join(self.log_lines) + "\n", encoding="utf-8")

    def run_worker(
        self,
        pdf: Path,
        start: int,
        end: int,
        part: Path,
        cid: str,
        tables: bool,
        chapter: int,
        tbl_offset: int,
        pic_offset: int,
    ) -> bool:
        temp_pdf = self.temp_dir / f"{cid}_p{start + 1}-{end}.pdf"
        proc = subprocess.run(
            [
                self.python,
                str(WORKER),
                str(pdf),
                str(start),
                str(end),
                str(temp_pdf),
                str(part),
                "1" if tables else "0",
                str(chapter),
                str(tbl_offset),
                str(pic_offset),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.stdout:
            print("   ", proc.stdout.strip(), flush=True)
        if proc.returncode != 0 or not part_is_good(part):
            try:
                part.unlink(missing_ok=True)
            except Exception:
                pass
            try:
                Path(str(part) + ".prov.json").unlink(missing_ok=True)
            except Exception:
                pass
            try:
                temp_pdf.unlink(missing_ok=True)
            except Exception:
                pass
            return False
        return True

    def convert_span(
        self,
        pdf: Path,
        start: int,
        end: int,
        parts_dir: Path,
        cid: str,
        chapter: int,
        tbl_offset: int,
        pic_offset: int,
    ) -> tuple[list[Path], int, int]:
        """Convert [start, end); return (parts, new_tbl_offset, new_pic_offset)."""
        part = parts_dir / f"p{start + 1:05d}-{end:05d}.md"
        if not self.force and part_is_good(part):
            prov = load_prov(part)
            n_t = len(prov.get("tables") or [])
            n_p = len(prov.get("pictures") or [])
            print(f"    pages {start + 1}-{end}: cached ({n_t} tables)", flush=True)
            return [part], tbl_offset + n_t, pic_offset + n_p

        if self.run_worker(
            pdf, start, end, part, cid, True, chapter, tbl_offset, pic_offset
        ):
            prov = load_prov(part)
            return (
                [part],
                tbl_offset + len(prov.get("tables") or []),
                pic_offset + len(prov.get("pictures") or []),
            )

        if end - start > 1:
            mid = (start + end) // 2
            print(f"    pages {start + 1}-{end} failed -> splitting", flush=True)
            left, tbl_offset, pic_offset = self.convert_span(
                pdf, start, mid, parts_dir, cid, chapter, tbl_offset, pic_offset
            )
            right, tbl_offset, pic_offset = self.convert_span(
                pdf, mid, end, parts_dir, cid, chapter, tbl_offset, pic_offset
            )
            return left + right, tbl_offset, pic_offset

        # Single page still failing: never disable table structure.
        # GC + increasing backoff, retry with tables=True up to N times.
        max_retries = 3
        backoffs = (2.0, 5.0, 10.0)
        for attempt in range(max_retries):
            delay = backoffs[min(attempt, len(backoffs) - 1)]
            print(
                f"    page {start + 1}: retry {attempt + 1}/{max_retries} "
                f"(tables=on, backoff {delay:.0f}s)",
                flush=True,
            )
            gc.collect()
            time.sleep(delay)
            if self.run_worker(
                pdf, start, end, part, cid, True, chapter, tbl_offset, pic_offset
            ):
                self.log(
                    f"    page {start + 1}: recovered after retry {attempt + 1} "
                    f"(table structure kept on)"
                )
                prov = load_prov(part)
                return (
                    [part],
                    tbl_offset + len(prov.get("tables") or []),
                    pic_offset + len(prov.get("pictures") or []),
                )

        part.write_text(
            f"<!-- page {start + 1}: {FAIL_MARK} after retry -->\n", encoding="utf-8"
        )
        Path(str(part) + ".prov.json").write_text(
            json.dumps(
                {
                    "chapter": chapter,
                    "slice": {"start_0based": start, "end_exclusive": end},
                    "tables": [],
                    "pictures": [],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.log(f"    page {start + 1}: UNRECOVERABLE (table structure never disabled)")
        return [part], tbl_offset, pic_offset

    def convert_chapter(self, pdf: Path, index: int, total: int) -> bool:
        out_md = self.md_dir / f"{pdf.stem}.md"
        out_prov_legacy = self.md_dir / f"{pdf.stem}.prov.json"
        chapter = chapter_num(pdf)
        prov_dir = self.root / "provenance"
        out_prov = prov_dir / f"ch{chapter:02d}.json"
        pages = len(PdfReader(str(pdf)).pages)
        cid = short_id(pdf, index)
        parts_dir = self.temp_dir / f"parts_{cid}"
        parts_dir.mkdir(parents=True, exist_ok=True)

        self.log(
            f"[{index}/{total}] {pdf.name} ({pages} pages, "
            f"{pdf.stat().st_size / 1e6:.1f} MB, ch={chapter})"
        )
        t0 = time.time()
        parts: list[Path] = []
        tbl_offset = 0
        pic_offset = 0
        for start in range(0, pages, self.chunk):
            end = min(start + self.chunk, pages)
            chunk_parts, tbl_offset, pic_offset = self.convert_span(
                pdf, start, end, parts_dir, cid, chapter, tbl_offset, pic_offset
            )
            parts += chunk_parts
            print(f"    {end}/{pages} pages done", flush=True)

        body = "\n\n".join(
            t
            for t in (
                p.read_text(encoding="utf-8", errors="replace").strip() for p in parts
            )
            if t
        )
        merged_tables: list[dict] = []
        merged_pics: list[dict] = []
        merged_elements: list[dict] = []
        for p in parts:
            prov = load_prov(p)
            merged_tables.extend(prov.get("tables") or [])
            merged_pics.extend(prov.get("pictures") or [])
            els = prov.get("elements")
            if els:
                merged_elements.extend(els)
            else:
                merged_elements.extend(prov.get("tables") or [])
                merged_elements.extend(prov.get("pictures") or [])

        # Re-number picture index field to be sequential in chapter (already done via offsets)
        payload = {
            "chapter": chapter,
            "source_pdf": pdf.name,
            "book_root": str(self.root),
            "elements": merged_elements,
            "tables": merged_tables,
            "pictures": merged_pics,
        }

        out_md.parent.mkdir(parents=True, exist_ok=True)
        prov_dir.mkdir(parents=True, exist_ok=True)
        out_md.write_text(body.strip() + "\n", encoding="utf-8")
        text = json.dumps(payload, indent=2) + "\n"
        out_prov.write_text(text, encoding="utf-8")
        # Legacy md/<stem>.prov.json (same payload as provenance/chNN.json)
        out_prov_legacy.write_text(text, encoding="utf-8")

        for p in parts_dir.glob("*.md"):
            p.unlink(missing_ok=True)
        for p in parts_dir.glob("*.prov.json"):
            p.unlink(missing_ok=True)
        try:
            parts_dir.rmdir()
        except OSError:
            pass

        kb = out_md.stat().st_size / 1024
        failed = body.count(FAIL_MARK)
        self.log(
            f"[{index}/{total}] {'OK' if not failed else 'PARTIAL'}: {out_md.name} "
            f"({kb:.0f} KB, {kb / max(pages, 1):.1f} KB/page, "
            f"tables={len(merged_tables)}, pics={len(merged_pics)}, "
            f"failed_pages={failed}, {time.time() - t0:.0f}s)"
        )
        return failed == 0

    def md_ready(self, pdf: Path, out_md: Path) -> bool:
        if not out_md.exists():
            return False
        text = out_md.read_text(encoding="utf-8", errors="replace")
        pages = len(PdfReader(str(pdf)).pages)
        if FAIL_MARK in text or out_md.stat().st_size / 1024 < 1.5 * pages:
            return False
        if self.require_table_meta:
            chapter = chapter_num(pdf)
            prov = self.root / "provenance" / f"ch{chapter:02d}.json"
            legacy = self.md_dir / f"{pdf.stem}.prov.json"
            if not prov.exists() and not legacy.exists():
                return False
            # Need FIGURE markers whenever placeholders exist; TABLE markers when tables present
            if "<!-- image -->" in text and FIGURE_MARK not in text:
                return False
            data = {}
            try:
                data = json.loads(
                    (prov if prov.exists() else legacy).read_text(encoding="utf-8")
                )
            except Exception:
                return False
            if data.get("chapter") != chapter:
                return False
            if data.get("tables") and TABLE_MARK not in text:
                return False
            # Old schema without elements/bbox_xyxy must reconvert
            els = data.get("elements") or []
            if data.get("pictures") and not els:
                return False
            if any(
                p.get("bbox") and not p.get("bbox_xyxy")
                for p in (data.get("pictures") or [])
            ):
                return False
        return True

    def run(self, only: list[str]) -> int:
        self.md_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        pdfs = sorted(self.pdf_dir.glob("*.pdf"))
        if only:
            def _match(stem: str) -> bool:
                ch = chapter_num(Path(stem))
                for o in only:
                    if o.isdigit() and ch == int(o):
                        return True
                    if not o.isdigit() and (stem.startswith(o) or o in stem):
                        return True
                return False

            pdfs = [p for p in pdfs if _match(p.stem)]
        if not pdfs:
            print(f"No matching PDFs in {self.pdf_dir}")
            return 1

        self.log(
            f"Converting {len(pdfs)} PDFs | chunk={self.chunk} pages | root={self.root}"
        )
        bad = 0
        for i, pdf in enumerate(pdfs, 1):
            out_md = self.md_dir / f"{pdf.stem}.md"
            if not self.force and self.md_ready(pdf, out_md):
                self.log(f"[{i}/{len(pdfs)}] SKIP (already complete): {out_md.name}")
                continue
            if not self.convert_chapter(pdf, i, len(pdfs)):
                bad += 1

        for p in self.temp_dir.glob("*.pdf"):
            p.unlink(missing_ok=True)
        self.log(f"\nDone. {len(pdfs)} PDFs processed, {bad} with unrecovered pages.")
        return 0 if bad == 0 else 2


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="book root containing pdf/")
    ap.add_argument("--chunk", type=int, default=8, help="pages per Docling call (default 8)")
    ap.add_argument("--only", default="", help="comma-separated chapter number/name filters")
    ap.add_argument("--force", action="store_true", help="reconvert even if md looks complete")
    ap.add_argument(
        "--allow-legacy-md",
        action="store_true",
        help="skip chapters whose md looks complete even without TABLE markers/provenance",
    )
    ap.add_argument("--python", default="", help="interpreter for the worker (default: this one)")
    args = ap.parse_args()

    only = [s.strip() for s in args.only.split(",") if s.strip()]
    return Converter(args).run(only)


if __name__ == "__main__":
    raise SystemExit(main())
