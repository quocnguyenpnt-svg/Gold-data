#!/usr/bin/env python3
"""Step 1 — split one source PDF into per-chapter PDFs.

The source PDF is opened read-only and never modified.

Usage:
  python split_chapters.py "book.pdf" --out-root "Output/Book Name" --dry-run
  python split_chapters.py "book.pdf" --out-root "Output/Book Name"
  python split_chapters.py "book.pdf" --out-root "Output/Book Name" \
      --extra-split '877=39_Appendix General Review Questions'
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from pypdf import PdfReader, PdfWriter

# "Chapter 12. Title", "CHAPTER 12 Title"
PAT_LABELLED = re.compile(r"^chapter\s+(\d+)\b", re.IGNORECASE)
# "12 Title", "12. Title"
PAT_BARE = re.compile(r"^(\d+)[.\s]\s*\S")
PATTERNS = {"labelled": PAT_LABELLED, "bare": PAT_BARE}


def sanitize(name: str, max_len: int = 110) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len] or "untitled"


def walk(reader: PdfReader, items, depth: int, out: list[tuple[int, int | None, str]]) -> None:
    for item in items or []:
        if isinstance(item, list):
            walk(reader, item, depth + 1, out)
            continue
        title = (getattr(item, "title", None) or str(item)).strip()
        try:
            page = reader.get_destination_page_number(item)
        except Exception:
            page = None
        out.append((depth, page, title))


def collect(bookmarks, pattern: re.Pattern, depth: int | None) -> list[tuple[int, str, int]]:
    """Return [(chapter_number, title, start_page_0based)] deduped by number."""
    hits: list[tuple[int, str, int]] = []
    for d, page, title in bookmarks:
        if page is None or (depth is not None and d != depth):
            continue
        m = pattern.match(title)
        if not m:
            continue
        hits.append((int(m.group(1)), title, page))

    seen: set[int] = set()
    unique: list[tuple[int, str, int]] = []
    for num, title, page in sorted(hits, key=lambda x: (x[2], x[0])):
        if num in seen:
            continue
        seen.add(num)
        unique.append((num, title, page))
    return unique


def run_length(found: list[tuple[int, str, int]]) -> int:
    """How many chapters form the run 1, 2, 3, ... in page order."""
    expected, hit = 1, 0
    for num, _, _ in found:
        if num == expected:
            hit += 1
            expected += 1
    return hit


def autodetect(bookmarks) -> tuple[str, int | None, list[tuple[int, str, int]]]:
    """Pick the (pattern, depth) yielding the longest clean chapter sequence.

    Maximising raw match count is not enough: a title like "2020 Guideline
    for ..." matches the bare pattern and would add a bogus chapter, so
    candidates carrying numbers outside the sequence are penalised.
    """
    candidates = []
    for pname in ("labelled", "bare"):
        for depth in (None, 0, 1, 2, 3):
            found = collect(bookmarks, PATTERNS[pname], depth)
            if not found:
                continue
            seq = run_length(found)
            candidates.append(
                (
                    -seq,                       # longest consecutive run wins
                    len(found) - seq,           # then fewest off-sequence extras
                    0 if pname == "labelled" else 1,
                    99 if depth is None else depth,
                    pname,
                    depth,
                    found,
                )
            )
    if not candidates:
        return "labelled", None, []
    best = min(candidates)
    return best[4], best[5], best[6]


def write_range(reader: PdfReader, start: int, end: int, out_path: Path) -> None:
    writer = PdfWriter()
    for p in range(start, end):
        writer.add_page(reader.pages[p])
    with out_path.open("wb") as f:
        writer.write(f)
    print(
        f"Wrote {out_path.name}  (pages {start + 1}-{end}, "
        f"{end - start} pages, {out_path.stat().st_size / 1e6:.1f} MB)",
        flush=True,
    )


def apply_extra_splits(ranges, extras, n_pages):
    """Cut an existing range at a 1-based page and name the tail explicitly."""
    for spec in extras:
        if "=" not in spec:
            print(f"Ignoring malformed --extra-split: {spec}", flush=True)
            continue
        page_s, label = spec.split("=", 1)
        page = int(page_s) - 1
        label = sanitize(label.strip())
        for i, (lab, start, end) in enumerate(ranges):
            if start < page < end:
                ranges[i] = (lab, start, page)
                ranges.insert(i + 1, (label, page, end))
                print(f"Split '{lab}' at page {page + 1} -> '{label}'", flush=True)
                break
            if page == start:
                # The cut falls on an existing boundary (e.g. the appendix
                # that opens 99_Back_Matter): just rename that range.
                ranges[i] = (label, start, end)
                print(f"Renamed '{lab}' (starts at page {page + 1}) -> '{label}'", flush=True)
                break
        else:
            print(f"No range contains page {page + 1}; skipped", flush=True)
    return ranges


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="source PDF")
    ap.add_argument("--out-root", required=True, help="book root; PDFs go to <root>/pdf")
    ap.add_argument("--pattern", choices=["auto", "labelled", "bare"], default="auto")
    ap.add_argument("--depth", default="auto", help="bookmark depth, or 'auto'/'any'")
    ap.add_argument("--extra-split", action="append", default=[], metavar="PAGE=LABEL")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    src = Path(args.source)
    if not src.exists():
        print(f"Missing source PDF: {src}")
        return 1
    out_dir = Path(args.out_root) / "pdf"

    print(f"Reading: {src.name} ({src.stat().st_size / 1e6:.1f} MB)", flush=True)
    reader = PdfReader(str(src))
    n_pages = len(reader.pages)
    print(f"Pages: {n_pages}", flush=True)

    bookmarks: list[tuple[int, int | None, str]] = []
    walk(reader, reader.outline, 0, bookmarks)
    if not bookmarks:
        print("No bookmarks in this PDF — split by page range manually instead.")
        return 1

    if args.pattern == "auto" and args.depth == "auto":
        pname, depth, chapters = autodetect(bookmarks)
    else:
        pname = "labelled" if args.pattern == "auto" else args.pattern
        depth = None if args.depth in ("auto", "any") else int(args.depth)
        chapters = collect(bookmarks, PATTERNS[pname], depth)

    if not chapters:
        print("No chapter bookmarks matched. Inspect the outline manually.")
        for d, page, title in bookmarks[:40]:
            print(f"  d{d} [{'?' if page is None else page + 1}] {title}")
        return 1

    print(
        f"Detected {len(chapters)} chapters (#{chapters[0][0]}-#{chapters[-1][0]}) "
        f"via pattern={pname} depth={depth}",
        flush=True,
    )
    extras = len(chapters) - run_length(chapters)
    if extras:
        print(
            f"Warning: {extras} bookmark(s) matched outside the 1..N sequence; "
            "check the dry-run plan before writing files.",
            flush=True,
        )

    # Back matter: first top-level bookmark after the last chapter that is not a PART header.
    last_start = chapters[-1][2]
    back_start = n_pages
    for d, page, title in bookmarks:
        if d != 0 or page is None or page <= last_start:
            continue
        if re.match(r"^part\s+", title, re.I):
            continue
        back_start = page
        break

    ranges: list[tuple[str, int, int]] = []
    if chapters[0][2] > 0:
        ranges.append(("00_Front_Matter", 0, chapters[0][2]))
    for i, (num, title, start) in enumerate(chapters):
        end = chapters[i + 1][2] if i + 1 < len(chapters) else back_start
        ranges.append((f"{num:02d}_{sanitize(title)}", start, end))
    if back_start < n_pages:
        ranges.append(("99_Back_Matter", back_start, n_pages))

    ranges = apply_extra_splits(ranges, args.extra_split, n_pages)
    ranges = [r for r in ranges if r[2] > r[1]]

    if args.dry_run:
        print("\n--- plan (dry run) ---")
        for label, start, end in ranges:
            print(f"{label}.pdf\tpages {start + 1}-{end}\t({end - start} pages)")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.pdf"):
        old.unlink()

    for label, start, end in ranges:
        write_range(reader, start, end, out_dir / f"{label}.pdf")

    manifest = out_dir / "chapter_index.txt"
    lines = [f"Source: {src.name}", f"Total pages: {n_pages}", f"Parts: {len(ranges)}", ""]
    lines += [
        f"{label}.pdf\tpages {start + 1}-{end}\t({end - start} pages)"
        for label, start, end in ranges
    ]
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"\nDone. {len(ranges)} PDFs in: {out_dir}", flush=True)
    print(f"Index: {manifest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
