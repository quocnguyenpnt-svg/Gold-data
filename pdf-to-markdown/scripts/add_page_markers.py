#!/usr/bin/env python3
"""Insert `<!-- page N -->` markers into chapter Markdown so body text is citable by page.

Docling's Markdown only carries page numbers on FIGURE/TABLE markers, and the
provenance JSON records only tables and pictures, so ordinary paragraphs have
no page. This script recovers it from the chapter PDF: every Markdown block is
located in the PDF's text (normalized to lowercase alphanumerics, which absorbs
hyphenation, line breaks and ligatures), and a marker is inserted wherever the
page changes:

  <!-- page 12 -->                 N = page within the chapter PDF (same
                                   numbering as FIGURE/TABLE `page:N`)
  <!-- page 12 | printed 2376 -->  printed = number in the running header or
                                   footer, when the chapter shows a consistent one

Run after convert_docling.py + audit_md.py (and again after any re-convert,
which rewrites the Markdown). Idempotent: existing page markers are removed and
recomputed. FIGURE/TABLE blocks are never split. Only marker lines are added,
so no backup is kept; `--strip --apply` restores the unmarked text exactly.
Dry-run by default. Exit 1 when a chapter matches under 60% of its blocks
(`LOW MATCH`): do not cite pages from that file.

Usage:
  python add_page_markers.py --root "raw/processed/ESC" --only 59,60
  python add_page_markers.py --root "raw/processed/ESC" --only 59,60 --apply
  python add_page_markers.py --root "raw/processed/<Book>" --apply     # whole book
  python add_page_markers.py --root "raw/processed/ESC" --only 59 --strip --apply
"""
from __future__ import annotations

import argparse
import bisect
import html
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import fitz  # PyMuPDF

BACK_MATTER_STEM = "99_Back_Matter"
BACK_MATTER_CHAPTER = 9999

PAGE_MARKER_RE = re.compile(r"^<!-- page \d+(?: \| printed [\w.]+)? -->$")
REGION_START_RE = re.compile(r"^<!--\s*(FIGURE|TABLE_START):\s*\S+\s*\|\s*page:(\d+)")
REGION_END_RE = {"FIGURE": re.compile(r"^<!--\s*/FIGURE\s*-->"),
                 "TABLE_START": re.compile(r"^<!--\s*TABLE_END:")}
MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
TAG_RE = re.compile(r"<[^>]+>")

PRINTED_WHOLE_RE = re.compile(r"^([A-Z]?\d{1,4}(?:\.e\d{1,3})?)$")  # S136: journal supplement pages
PREFIX_RE = re.compile(r"^([A-Z]?)(\d+)$")
PRINTED_EDGE_RE = re.compile(r"^(\d{1,4})\s|\s(\d{1,4})$")

PROBE = 40          # chars of normalized text used to locate a block
MIN_BLOCK = 12      # blocks shorter than this inherit the current page
SHORT_WINDOW = 2    # pages ahead a short probe (heading) may jump
BACKTRACK = 1500    # chars a block may sit behind the cursor (floats, columns)


def chapter_num(stem: str) -> int | None:
    if stem.casefold() == BACK_MATTER_STEM.casefold():
        return BACK_MATTER_CHAPTER
    m = re.match(r"^(\d+)", stem)
    return int(m.group(1)) if m else None


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", html.unescape(text)).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def md_block_text(lines: list[str]) -> str:
    text = " ".join(lines)
    text = MD_LINK_RE.sub(r"\1", text)
    text = TAG_RE.sub(" ", text)
    return norm(text)


# ---------------------------------------------------------------- PDF side

def pdf_streams(pdf: Path) -> tuple[str, list[int], list[str | None]]:
    """Normalized text of the whole chapter, page start offsets, printed labels."""
    doc = fitz.open(pdf)
    parts, starts, candidates = [], [], []
    pos = 0
    for page in doc:
        text = norm(page.get_text("text"))
        starts.append(pos)
        parts.append(text)
        pos += len(text)
        candidates.append(printed_candidates(page))
    doc.close()
    return "".join(parts), starts, resolve_printed(candidates)


def printed_candidates(page) -> list[str]:
    h = page.rect.height or 1
    out = []
    for x0, y0, x1, y1, text, *_ in page.get_text("blocks"):
        if not (y1 < h * 0.1 or y0 > h * 0.9):
            continue
        t = " ".join(text.split())
        # a page number may share its block with the journal line ("S170\nKidney Int ...")
        whole = [m.group(1) for line in text.splitlines() if (m := PRINTED_WHOLE_RE.match(line.strip()))]
        if whole:
            out.extend(whole)
        elif m := PRINTED_EDGE_RE.search(t):
            out.append(m.group(1) or m.group(2))
    return out


def resolve_printed(candidates: list[list[str]]) -> list[str | None]:
    """Printed page per PDF page, only when most numbered pages agree on one offset.

    Online-only pages (Braunwald `1037.e1`) are interleaved with print pages, so
    the offset is counted over print pages only; e-pages keep their own label.
    Header/footer noise (figure axis ticks, volume numbers) is outvoted.
    """
    n = len(candidates)
    printed: list[str | None] = [None] * n
    epages = {i: c for i, cands in enumerate(candidates) for c in cands if ".e" in c}
    k, rank = 0, {}
    for i in range(n):
        if i not in epages:
            rank[i] = k
            k += 1
    offsets = Counter()
    for i, r in rank.items():
        for c in {c for c in candidates[i] if PREFIX_RE.match(c)}:
            prefix, digits = PREFIX_RE.match(c).groups()
            offsets[(prefix, int(digits) - r)] += 1
    if offsets:
        (prefix, off), votes = offsets.most_common(1)[0]
        # a one-page chapter has a single vote; more pages need two and 40%
        if votes >= max(min(2, len(rank)), 0.4 * len(rank)):
            support = [i for i, r in rank.items() if f"{prefix}{r + off}" in candidates[i]]
            lo, hi = (support[0], support[-1]) if epages else (0, n - 1)
            for i, r in rank.items():
                if lo <= i <= hi:
                    printed[i] = f"{prefix}{r + off}"
    for i, c in epages.items():
        printed[i] = c
    return printed


# ----------------------------------------------------------- Markdown side

def strip_markers(text: str) -> list[str]:
    out, skip_blank = [], False
    for line in text.splitlines():
        if PAGE_MARKER_RE.match(line.strip()):
            skip_blank = True
            continue
        if skip_blank and not line.strip():
            skip_blank = False
            continue
        skip_blank = False
        out.append(line)
    return out


def blocks(lines: list[str]):
    """Yield (start_line, kind, payload): kind 'text' -> block lines, 'region' -> page."""
    i, n = 0, len(lines)
    while i < n:
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if m := REGION_START_RE.match(line):
            end_re = REGION_END_RE[m.group(1)]
            j = i + 1
            while j < n and not end_re.match(lines[j].strip()):
                j += 1
            yield i, "region", int(m.group(2))
            i = j + 1
            continue
        if line.startswith("<!--") or line.startswith("!["):
            i += 1
            continue
        j = i
        while j < n and lines[j].strip() and not lines[j].strip().startswith("<!--"):
            j += 1
        yield i, "text", lines[i:j]
        i = j


def occurrences(stream: str, probe: str, lo: int = 0, hi: int | None = None, cap: int = 8) -> list[int]:
    hits, pos = [], stream.find(probe, lo, hi)
    while pos != -1 and len(hits) < cap:
        hits.append(pos)
        pos = stream.find(probe, pos + 1, hi)
    return hits


def nearest(hits: list[int], cursor: int) -> int:
    """Closest hit to the cursor; text normally moves forward, so penalize going back.

    Distance must be absolute inside the backtrack window: a signed `p - cursor`
    made the hit furthest behind the cursor win, so a running head ("Nature
    Medicine") resolved to the previous page's copy and the page ran backwards
    (EMPULSE p.7 -> 6 -> 7).
    """
    return min(hits, key=lambda p: abs(p - cursor) if p >= cursor - BACKTRACK else 4 * (cursor - p))


def locate(block: str, stream: str, starts: list[int], cursor: int) -> int | None:
    """Stream offset of the block's first character, or None.

    A long probe that occurs once in the chapter is trusted wherever it lands,
    so one bad match cannot strand the cursor; repeated probes (running heads,
    abbreviation lists, TOC entries) resolve to the hit nearest the cursor.
    Short blocks (headings) are only searched a few pages around the cursor.
    """
    if len(block) < PROBE:
        page = bisect.bisect_right(starts, cursor) - 1
        nxt = page + SHORT_WINDOW + 1
        hi = starts[nxt] + len(block) if nxt < len(starts) else len(stream)
        hits = occurrences(stream, block, max(0, cursor - BACKTRACK), hi)
        return nearest(hits, cursor) if hits else None
    for off in (0, len(block) // 2 - PROBE // 2, len(block) - PROBE):
        hits = occurrences(stream, block[off:off + PROBE])
        if hits:
            return max(0, nearest(hits, cursor + off) - off)
    return None


def annotate(md: Path, pdf: Path) -> tuple[str, dict]:
    stream, starts, printed = pdf_streams(pdf)
    lines = strip_markers(md.read_text(encoding="utf-8"))
    inserts: dict[int, int] = {}
    cursor, cur_page = 0, None
    stats = Counter()
    for start, kind, payload in blocks(lines):
        if kind == "region":
            stats["anchors"] += 1
            if cur_page is not None and abs(payload - cur_page) <= 1:
                stats["anchors_agree"] += 1
            # Docling's page:N on a FIGURE/TABLE is authoritative. When a
            # paragraph runs across the break, no text block starts on the next
            # page, so let the region advance the page (EMPULSE p.5: Table 2
            # sat under a page-4 marker). Only forward, and only one step at a
            # time from a known page, so an early float cannot skip pages.
            if cur_page is not None and payload == cur_page + 1 and payload <= len(starts):
                inserts[start] = payload
                cur_page = payload
                # Move the search cursor too, or the next running head still
                # resolves to the previous page's copy and the page steps back.
                cursor = max(cursor, starts[payload - 1])
            continue
        text = md_block_text(payload)
        if len(text) < MIN_BLOCK:
            continue
        stats["blocks"] += 1
        pos = locate(text, stream, starts, cursor)
        if pos is None:
            continue
        stats["matched"] += 1
        page = bisect.bisect_right(starts, pos)
        cursor = pos
        if page != cur_page:
            inserts[start] = page
            cur_page = page
    out: list[str] = []
    for i, line in enumerate(lines):
        if i in inserts:
            p = inserts[i]
            label = printed[p - 1] if p - 1 < len(printed) else None
            out.append(f"<!-- page {p}" + (f" | printed {label}" if label else "") + " -->")
            out.append("")
        out.append(line)
    stats["markers"] = len(inserts)
    stats["pages"] = len(starts)
    stats["printed"] = next((f"{a}..{b}" for a in printed if a for b in reversed(printed) if b), "-")
    return "\n".join(out) + "\n", stats


def write_md(md: Path, text: str) -> None:
    eol = "\r\n" if b"\r\n" in md.read_bytes()[:65536] else "\n"
    md.write_text(text, encoding="utf-8", newline=eol)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, help="book folder containing pdf/ and md/")
    ap.add_argument("--only", default="", help="comma-separated chapter numbers")
    ap.add_argument("--apply", action="store_true", help="write the Markdown (default: dry-run)")
    ap.add_argument("--strip", action="store_true", help="remove all page markers instead of adding them")
    args = ap.parse_args()

    root = Path(args.root)
    only = {int(x) for x in args.only.split(",") if x.strip().isdigit()}
    mds = [p for p in sorted((root / "md").glob("*.md")) if not p.name.startswith("table_")]
    if only:
        mds = [p for p in mds if chapter_num(p.stem) in only]
    if not mds:
        print(f"no Markdown matched in {root / 'md'}")
        return 1

    if args.strip:
        for md in mds:
            old = md.read_text(encoding="utf-8")
            new = "\n".join(strip_markers(old)) + "\n"
            removed = sum(bool(PAGE_MARKER_RE.match(x.strip())) for x in old.splitlines())
            print(f"{md.stem[:50]:<50} {removed} marker(s)")
            if args.apply and new != old:
                write_md(md, new)
        if not args.apply:
            print("\ndry-run: nothing written (add --apply)")
        return 0

    weak = 0
    print(f"{'chapter':<50} pages matched  markers anchors printed")
    for md in mds:
        pdf = root / "pdf" / f"{md.stem}.pdf"
        if not pdf.exists():
            print(f"{md.stem[:50]:<50} no matching PDF — skipped")
            continue
        new, s = annotate(md, pdf)
        rate = s["matched"] / s["blocks"] if s["blocks"] else 0
        anchors = f"{s['anchors_agree']}/{s['anchors']}" if s["anchors"] else "-"
        flag = "" if rate >= 0.6 else "  LOW MATCH — check before citing pages"
        weak += bool(flag)
        print(f"{md.stem[:50]:<50} {s['pages']:>5} {rate:>7.0%} {s['markers']:>8} {anchors:>7} {s['printed']}{flag}")
        if args.apply and new != md.read_text(encoding="utf-8"):
            write_md(md, new)
    if not args.apply:
        print("\ndry-run: nothing written (add --apply)")
    return 1 if weak else 0


if __name__ == "__main__":
    raise SystemExit(main())
