#!/usr/bin/env python3
"""Repair the tables Docling got wrong — PyMuPDF crop -> PaddleOCR-VL -> cross-check.

Pipeline (after step 3, audit_md.py, passes):

  Raw PDF -> Docling (Colab) -> table_gate.py
     PASS                 -> keep Docling's table
     FAIL / NO_TEXT       -> crop the table region with PyMuPDF (bbox, extended
                             over rows Docling cut off) -> PaddleOCR-VL 4-bit
                             (MLX, local Mac) -> score Docling and Paddle against
                             the PDF text layer -> keep the better one
  -> <root>/md_validated/ (Validated Source)

md/ is never modified. md_validated/ is rebuilt from md/ on every run, with
each table marker's status set to one of:

  docling_ok        gate passed, Docling table kept as is
  docling_cleaned   only page furniture (© ESC 2024) was wrong; removed
  docling_glyphfixed  only glyph-encoded symbols were wrong ($90 -> ≥90), fixed
                    with the book-wide mapping learned from PaddleOCR
  paddle_verified   Paddle's table replaced Docling's and passes every check
  paddle_crosschecked  no text layer (scan); Paddle and Docling OCR agree
  needs_review      neither candidate passes; Docling's table is kept and the
                    report says what is wrong with each

Outputs in <root>:
  tables/<id>.png, tables/<id>.paddle.txt   crops and raw Paddle output (cached)
  md_validated/<stem>.md                    every chapter, repaired tables in place
  table_validation.json / .md               per-table decision and scores

Usage:
  python repair_tables.py --root "Output/Book Name" --dry-run    # gate + plan only
  python repair_tables.py --root "Output/Book Name"
  python repair_tables.py --root "Output/Book Name" --only 5,7 --force-ocr
  python repair_tables.py --root "Output/Book Name" --tables ch5_tbl2,ch7_tbl13
  python repair_tables.py --root "Output/Book Name" --all        # Paddle on every table

Exit 0 when no table is left needs_review, 1 otherwise.
"""
from __future__ import annotations

import argparse
import html.parser
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import table_gate as gate  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent
CROP_DPI = 200
CROP_PAD = 4.0  # pt around the table region
AGREE_F1 = 0.90  # scan pages: Paddle vs Docling-OCR token agreement


# ------------------------------------------------------- Paddle output parsing
OTSL_RE = re.compile(r"<(fcel|ecel|lcel|ucel|xcel|nl|ched|rhed|srow|otsl|/otsl)>")


def parse_otsl(text: str) -> list[list[str]]:
    """PaddleOCR-VL "Table Recognition:" output (OTSL) -> grid of cell strings.

    <fcel>x  filled cell   <ecel>  empty cell   <nl>  end of row
    <lcel>/<ucel>/<xcel>   continuation of a cell spanning left/up/both: left
    empty so a span is not counted twice.
    """
    rows: list[list[str]] = []
    row: list[str] = []
    parts = OTSL_RE.split(text)
    # parts: [lead, tag, content, tag, content, ...]
    i = 1
    while i < len(parts):
        tag, content = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
        i += 2
        if tag in ("fcel", "ched", "rhed", "srow"):
            row.append(gate.delatex(content.strip()))
        elif tag in ("ecel", "lcel", "ucel", "xcel"):
            row.append("")
        elif tag == "nl":
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return [r for r in rows if any(c.strip() for c in r)] or rows


class _HTMLTable(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._cell: list[str] | None = None
        self._span = 1

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self._cell = []
            self._span = int(dict(attrs).get("colspan") or 1)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            if not self.rows:
                self.rows.append([])
            self.rows[-1].append(gate.delatex(" ".join(self._cell).strip()))
            self.rows[-1].extend([""] * (self._span - 1))
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def parse_paddle(text: str) -> list[list[str]]:
    if "<table" in text.lower():
        p = _HTMLTable()
        p.feed(text)
        return [r for r in p.rows if r]
    if OTSL_RE.search(text):
        return parse_otsl(text)
    # plain Markdown fallback
    return gate.parse_md_table(text)


def clean_grid(grid: list[list[str]]) -> list[list[str]]:
    return [[gate.strip_noise(c) for c in row] for row in grid]


CITATION_ONLY = re.compile(r"^[\d\s,.–\-]+$")


def merge_citation_rows(grid: list[list[str]]) -> list[list[str]]:
    """Paddle sometimes puts a trailing citation ("309,312") on a row of its own."""
    out: list[list[str]] = []
    for row in grid:
        rest_empty = all(not c.strip() for c in row[1:])
        if out and row and rest_empty and CITATION_ONLY.match(row[0].strip() or "x"):
            out[-1][0] = (out[-1][0].rstrip() + " " + row[0].strip()).strip()
        else:
            out.append(list(row))
    return out


def snap_to_pdf(grid: list[list[str]], region: gate.Region,
                min_ratio: float = 0.8) -> tuple[list[list[str]], list[str]]:
    """Replace OCR misreadings with the PDF text layer's spelling.

    A Paddle token absent from the PDF region is swapped for the most similar
    PDF token that the candidate is still missing (difflib ratio >= min_ratio,
    both at least 4 characters). Invented words have no close counterpart and
    stay, so the strict extra-token check still rejects them.
    """
    from difflib import SequenceMatcher

    text = gate.grid_text(grid)
    cand = Counter(gate.tokens(text))
    ref = Counter(region.tokens)
    missing = ref - cand
    ref_set = set(ref) | region.joined
    fixes: dict[str, str] = {}
    for tok in sorted(t for t in cand if t not in ref_set and len(t) >= 4):
        best, best_r = None, min_ratio
        for m in missing:
            if len(m) < 4:
                continue
            r = SequenceMatcher(None, tok, m).ratio()
            if r >= best_r:
                best, best_r = m, r
        if best:
            fixes[tok] = best
            missing[best] -= min(missing[best], cand[tok])
    if not fixes:
        return grid, []

    def fix_cell(cell: str) -> str:
        def sub(m: re.Match) -> str:
            key = gate.normalize(m.group(0))
            return region.surface.get(fixes[key], fixes[key]) if key in fixes else m.group(0)
        return gate.TOKEN_RE.sub(sub, cell)

    log = [f"{a}->{region.surface.get(b, b)}" for a, b in fixes.items()]
    return [[fix_cell(c) for c in row] for row in grid], log


# ------------------------------------------------------- glyph-encoded symbols
SYMBOLS = "≥≤<>+=±×"


def learn_glyph_map(pairs: list[tuple[str, str]], min_votes: int = 2,
                    min_share: float = 0.7) -> tuple[dict[str, str], dict[str, dict]]:
    """Learn what each suspect glyph stands for, book-wide, from PaddleOCR.

    `pairs` are (Docling text, Paddle text) of the same table. Every glyph
    occurrence in Docling votes for the symbol Paddle shows right before the
    same following word or number: "$90" vs "≥90" is a vote for "$" -> "≥".
    """
    votes: dict[str, Counter] = {}
    for dtext, ptext in pairs:
        for g, pat in gate.GLYPH_PATTERNS.items():
            for m in pat.finditer(dtext):
                ctx = re.match(r"\s?([\w.,/%-]{1,12})", dtext[m.end():])
                if not ctx:
                    continue
                for pm in re.finditer(r"([" + re.escape(SYMBOLS) + r"])\s?" + re.escape(ctx.group(1)), ptext):
                    votes.setdefault(g, Counter())[pm.group(1)] += 1
    mapping, evidence = {}, {}
    for g, c in votes.items():
        sym, n = c.most_common(1)[0]
        total = sum(c.values())
        evidence[g] = dict(c)
        if n >= min_votes and n / total >= min_share:
            mapping[g] = sym
    return mapping, evidence


# ------------------------------------------------------------------- checks
def full_check(grid: list[list[str]], region: gate.Region | None,
               caption: str) -> tuple[list[str], gate.Score | None]:
    problems: list[str] = []
    if not grid:
        return ["empty"], None
    if rows := gate.split_sentences(grid):
        problems.append(f"row boundary inside a sentence at row(s) {rows}")
    widths = {len(r) for r in grid}
    if len(widths) > 1:
        # e.g. Paddle drops the empty top-left header cell: every header shifts left
        problems.append(f"rows of unequal width {sorted(widths)}")
    if rows := gate.orphan_value_rows(grid):
        problems.append(f"values without row text at row(s) {rows}")
    if cells := gate.repeated_in_cell(grid):
        problems.append(f"text repeated inside a cell {cells[:2]}")
    if gate.has_noise(gate.grid_text(grid)):
        problems.append("noise in cells")
    score = None
    if region is not None:
        score = gate.score_against(region, grid, caption)
        problems += score.problems()
    return problems, score


def agreement(a: list[list[str]], b: list[list[str]]) -> float:
    ta, tb = Counter(gate.tokens(gate.grid_text(a))), Counter(gate.tokens(gate.grid_text(b)))
    if not ta or not tb:
        return 0.0
    common = sum((ta & tb).values())
    p, r = common / sum(tb.values()), common / sum(ta.values())
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


# ------------------------------------------------------------------ paddle IO
def paddle_python(paddle_root: Path) -> Path:
    py = paddle_root / ".venv" / "bin" / "python"
    if not py.exists():
        sys.exit(f"PaddleOCR venv not found: {py}")
    return py


def run_paddle(paddle_root: Path, jobs: list[dict], work: Path) -> None:
    if not jobs:
        return
    jobs_file = work / "_paddle_jobs.json"
    jobs_file.write_text(json.dumps(jobs, indent=1), encoding="utf-8")
    cmd = [str(paddle_python(paddle_root)), "-u",
           str(paddle_root / "scripts" / "batch_recognize.py"), str(jobs_file)]
    print(f"PaddleOCR-VL: {len(jobs)} crop(s)…", flush=True)
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=paddle_root, stdout=subprocess.PIPE, text=True)
    done = 0
    for line in proc.stdout:  # type: ignore[union-attr]
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("event") == "loaded":
            print(f"  model loaded in {ev['seconds']}s", flush=True)
        elif ev.get("event") == "done":
            done += 1
            flag = "" if ev.get("ok") else "  FAILED"
            print(f"  [{done}/{len(jobs)}] {Path(ev['image']).stem}  {ev['seconds']}s{flag}",
                  flush=True)
    proc.wait()
    jobs_file.unlink(missing_ok=True)
    print(f"  Paddle finished in {time.perf_counter() - t0:.0f}s (exit {proc.returncode})")


# --------------------------------------------------------------- md rewriting
PARA_SPLIT = re.compile(r"\n\s*\n")
PAGE_MARKER = re.compile(r"^\s*<!--\s*page\s+\d+", re.I)


def drop_continuation_paragraphs(after: str, cont_tokens: list[str]) -> tuple[str, int]:
    """Remove paragraphs right after a table that are rows Docling cut off.

    A paragraph goes when ≥90% of its tokens are in the continuation region;
    page-marker comments in between are kept. Stops at the first paragraph
    that does not match.
    """
    if not cont_tokens:
        return after, 0
    pool = Counter(cont_tokens)
    paras = PARA_SPLIT.split(after)
    kept_lead: list[str] = []
    removed = 0
    i = 0
    # paras[0] is "" when `after` starts with "\n\n"
    while i < len(paras):
        para = paras[i]
        stripped = para.strip()
        if not stripped or PAGE_MARKER.match(stripped):
            kept_lead.append(para)
            i += 1
            continue
        toks = gate.tokens(stripped)
        if not toks or stripped.startswith(("<!--", "#")):
            break
        hit = sum(min(n, pool[t]) for t, n in Counter(toks).items())
        if hit / len(toks) < 0.9:
            break
        pool -= Counter(toks)
        removed += 1
        i += 1
    if not removed:
        return after, 0
    rest = paras[i:]
    return "\n\n".join([p for p in kept_lead] + rest), removed


def rewrite_block(match: re.Match, grid: list[list[str]] | None, status: str,
                  source: str) -> str:
    attrs = match.group("attrs")
    attrs = re.sub(r"status:\s*\S+", f"status:{status}", attrs)
    if "status:" not in attrs:
        attrs = attrs.rstrip() + f" | status:{status} "
    attrs = re.sub(r"\s*\|\s*source:\s*\S+", "", attrs).rstrip()
    if source != "docling":
        attrs += f" | source:{source}"
    body = gate.grid_to_markdown(grid) if grid is not None else match.group("body").strip("\n")
    tid = match.group("id")
    return f"<!-- TABLE_START: {tid} |{attrs} -->\n{body}\n<!-- TABLE_END: {tid} -->"


# ----------------------------------------------------------------------- main
def resolve_paddle_root(arg: str | None) -> Path:
    for cand in (arg, os.environ.get("PADDLEOCR_LOCAL"), str(SKILL_DIR.parent / "paddleocr-local")):
        if cand and (Path(cand) / "scripts" / "batch_recognize.py").exists():
            return Path(cand).resolve()
    sys.exit("paddleocr-local not found: pass --paddle-root or set PADDLEOCR_LOCAL")


def gate_chapter(stem: str) -> int | None:
    if stem.casefold() == "99_back_matter":
        return 9999
    m = re.match(r"^(\d+)", stem)
    return int(m.group(1)) if m else None


def crop_rect(page: pymupdf.Page, tc: gate.TableCheck) -> pymupdf.Rect:
    r = pymupdf.Rect(tc.crop_xyxy or tc.bbox_xyxy)
    return (r + (-CROP_PAD, -CROP_PAD, CROP_PAD, CROP_PAD)) & page.rect


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--only", help="chapter numbers, e.g. 5,7")
    ap.add_argument("--tables", help="also send these table ids to Paddle, e.g. ch5_tbl2")
    ap.add_argument("--all", action="store_true", help="send every table to Paddle")
    ap.add_argument("--dry-run", action="store_true", help="gate and plan only, no OCR, no writes")
    ap.add_argument("--force-ocr", action="store_true", help="ignore cached Paddle output")
    ap.add_argument("--paddle-root", help="paddleocr-local folder (default: sibling of this skill)")
    ap.add_argument("--noise", action="append", default=[],
                    help="extra regex of page furniture to strip from cells (repeatable)")
    ap.add_argument("--max-tokens", type=int, default=4096)
    args = ap.parse_args()

    root = Path(args.root).resolve()
    for pat in args.noise:
        gate.NOISE_PATTERNS.append(re.compile(pat))
    only = gate.parse_only(args.only)
    forced = {t.strip() for t in (args.tables or "").split(",") if t.strip()}

    print("== Quality gate")
    checks = gate.run_gate(root, only)
    gate.print_report(checks)
    if not checks:
        print("No tables found in provenance.")

    routed = [c for c in checks
              if args.all or c.id in forced or c.verdict != "PASS"]
    routed = [c for c in routed if c.bbox_xyxy]
    print(f"\n== Repair plan: {len(routed)} table(s) to PaddleOCR-VL")
    for c in routed:
        crop = "extended crop" if c.crop_xyxy else "bbox crop"
        print(f"  {c.id:<12} {c.stem[:40]:<40} p.{c.page:<3} {crop}")
    if args.dry_run:
        return 0

    tables_dir = root / "tables"
    tables_dir.mkdir(exist_ok=True)
    docs: dict[str, pymupdf.Document] = {}

    def doc_for(stem: str) -> pymupdf.Document:
        if stem not in docs:
            docs[stem] = pymupdf.open(root / "pdf" / f"{stem}.pdf")
        return docs[stem]

    # 1. crop with PyMuPDF
    jobs = []
    for c in routed:
        page = doc_for(c.stem)[c.page - 1]
        png = tables_dir / f"{c.id}.png"
        out = tables_dir / f"{c.id}.paddle.txt"
        rect = crop_rect(page, c)
        page.get_pixmap(dpi=CROP_DPI, clip=rect).save(png)
        # cached OCR is reused only for the very same crop
        meta = tables_dir / f"{c.id}.crop.json"
        key = {"pdf": c.stem, "page": c.page, "rect": [round(v, 2) for v in rect],
               "dpi": CROP_DPI, "max_tokens": args.max_tokens}
        stale = not meta.exists() or json.loads(meta.read_text()) != key
        if args.force_ocr or stale or not out.exists() or out.stat().st_size == 0:
            out.unlink(missing_ok=True)
            meta.write_text(json.dumps(key))
            jobs.append({"image": str(png), "out": str(out), "max_tokens": args.max_tokens})

    # 2. PaddleOCR-VL (local MLX)
    if jobs:
        run_paddle(resolve_paddle_root(args.paddle_root), jobs, tables_dir)
    else:
        print("PaddleOCR-VL: all crops cached (use --force-ocr to redo)")

    # 3a. learn glyph-encoded symbols from Paddle's reading
    pairs = []
    for c in routed:
        raw = tables_dir / f"{c.id}.paddle.txt"
        md_text = (root / "md" / f"{c.stem}.md").read_text(encoding="utf-8")
        block = gate.find_blocks(md_text).get(c.id)
        if raw.exists() and block and gate.glyph_suspects(block.group("body")):
            pairs.append((block.group("body"),
                          gate.grid_text(parse_paddle(raw.read_text(encoding="utf-8")))))
    glyph_map, glyph_votes = learn_glyph_map(pairs)
    gate.GLYPH_MAP.update(glyph_map)
    if glyph_votes:
        print(f"\n== Glyph-encoded symbols: map {glyph_map or '{}'}  (votes {glyph_votes})")

    # 3b. cross-check and decide
    decisions: dict[str, dict] = {}
    for c in checks:
        decisions[c.id] = {"id": c.id, "chapter": c.chapter, "stem": c.stem, "page": c.page,
                           "gate": c.verdict, "gate_reasons": c.reasons,
                           "status": "docling_ok", "source": "docling"}
    for c in routed:
        dec = decisions[c.id]
        page = doc_for(c.stem)[c.page - 1]
        md_text = (root / "md" / f"{c.stem}.md").read_text(encoding="utf-8")
        block = gate.find_blocks(md_text).get(c.id)
        docling = clean_grid(gate.parse_md_table(block.group("body"))) if block else []
        glyph_fixed = 0
        if glyph_map and docling:
            fixed = [[gate.apply_glyph_map(cell) for cell in row] for row in docling]
            glyph_fixed = sum(a != b for ra, rb in zip(docling, fixed) for a, b in zip(ra, rb))
            docling = fixed
        dec["glyph_fixed"] = glyph_fixed
        raw = tables_dir / f"{c.id}.paddle.txt"
        paddle = clean_grid(parse_paddle(raw.read_text(encoding="utf-8"))) if raw.exists() else []

        ref_rect = c.crop_xyxy or c.bbox_xyxy
        region = None if c.verdict == "NO_TEXT" else gate.pdf_region(page, ref_rect)
        paddle = merge_citation_rows(paddle)
        snapped: list[str] = []
        if region is not None and paddle:
            paddle, snapped = snap_to_pdf(paddle, region)
        d_prob, d_score = full_check(docling, region, c.caption)
        p_prob, p_score = full_check(paddle, region, c.caption)
        dec.update({
            "crop": str((tables_dir / f"{c.id}.png").relative_to(root)),
            "extended_crop": bool(c.crop_xyxy),
            "docling": {"problems": d_prob, "rows": len(docling),
                        "score": d_score.as_dict() if d_score else None},
            "paddle": {"problems": p_prob, "rows": len(paddle), "snapped": snapped,
                       "score": p_score.as_dict() if p_score else None},
        })

        if region is None:  # scan: no text layer to judge against
            agree = agreement(docling, paddle)
            dec["agreement_f1"] = round(agree, 4)
            if paddle and agree >= AGREE_F1:
                dec.update(status="paddle_crosschecked", source="paddleocr-vl", grid=paddle)
            else:
                dec.update(status="needs_review", source="docling" if docling else "paddleocr-vl",
                           grid=docling or paddle)
        elif paddle and not p_prob:
            dec.update(status="paddle_verified", source="paddleocr-vl", grid=paddle)
        elif docling and not d_prob:
            if glyph_fixed:
                status = "docling_glyphfixed"
            elif block and gate.has_noise(block.group("body")):
                status = "docling_cleaned"
            else:
                status = "docling_ok"
            dec.update(status=status, source="docling", grid=docling)
        else:
            # Unverified Paddle output never replaces Docling: Docling's words
            # come from the text layer, Paddle's may be shifted or invented.
            dec.update(status="needs_review", source="docling" if docling else "paddleocr-vl",
                       grid=docling or paddle)

        if c.crop_xyxy and dec["source"] == "paddleocr-vl":
            below = pymupdf.Rect(c.bbox_xyxy[0], c.bbox_xyxy[3], c.crop_xyxy[2], c.crop_xyxy[3])
            dec["continuation_tokens"] = gate.pdf_region(page, list(below)).tokens

    # 4. write Validated Source
    out_dir = root / "md_validated"
    out_dir.mkdir(exist_ok=True)
    by_stem: dict[str, list[dict]] = {}
    for d in decisions.values():
        by_stem.setdefault(d["stem"], []).append(d)
    for md_path in sorted((root / "md").glob("*.md")):
        # with --only, leave other chapters' validated files from earlier runs alone
        if only and gate_chapter(md_path.stem) not in only:
            continue
        text = md_path.read_text(encoding="utf-8")
        blocks = gate.find_blocks(text)
        todo = [(blocks[d["id"]], d) for d in by_stem.get(md_path.stem, []) if d["id"] in blocks]
        # back to front, so earlier match offsets stay valid
        for m, d in sorted(todo, key=lambda t: t[0].start(), reverse=True):
            replace = (d["source"] != "docling" or d.get("glyph_fixed")
                       or d["status"] in ("docling_cleaned", "docling_glyphfixed"))
            new_block = rewrite_block(m, d.get("grid") if replace else None,
                                      d["status"], d["source"])
            after = text[m.end():]
            if d.get("continuation_tokens"):
                after, d["dropped_paragraphs"] = drop_continuation_paragraphs(
                    after, d["continuation_tokens"])
            text = text[:m.start()] + new_block + after
        (out_dir / md_path.name).write_text(text, encoding="utf-8")

    for doc in docs.values():
        doc.close()

    # 5. report
    report = [{k: v for k, v in d.items() if k not in ("grid", "continuation_tokens")}
              for d in decisions.values()]
    report_path = root / "table_validation.json"
    if only and report_path.exists():  # keep earlier results for other chapters
        earlier = json.loads(report_path.read_text(encoding="utf-8"))
        report = [d for d in earlier if d["chapter"] not in only] + report
        report.sort(key=lambda d: (d["chapter"], int(re.sub(r"\D", "", d["id"].split("_tbl")[-1]) or 0)))
    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    write_markdown_report(root, report)

    n = Counter(d["status"] for d in report)
    print("\n== Validated Source")
    print("  " + "  ".join(f"{k}={v}" for k, v in sorted(n.items())))
    for d in report:
        if d["status"] in ("docling_ok",):
            continue
        side = "paddle" if d["source"] == "paddleocr-vl" else "docling"
        why = "; ".join((d.get(side) or {}).get("problems") or []) \
            if d["status"] == "needs_review" else ""
        print(f"  {d['status']:<20} {d['id']:<12} p.{d['page']:<3} {why}")
    print(f"\nWrote {out_dir}  and  {root / 'table_validation.md'}")
    return 1 if n.get("needs_review") else 0


def write_markdown_report(root: Path, report: list[dict]) -> None:
    n = Counter(d["status"] for d in report)
    lines = ["# Table validation report", "",
             f"Book root: `{root}`", "",
             "| status | tables |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(n.items())]
    lines += ["", "## Tables routed to PaddleOCR-VL", "",
              "| table | page | gate reasons | Docling R/P | Paddle R/P | decision |",
              "|---|---:|---|---|---|---|"]

    def rp(side: dict | None) -> str:
        s = (side or {}).get("score")
        return f"{s['recall']:.2f} / {s['precision']:.2f}" if s else "—"

    for d in report:
        if "paddle" not in d:
            continue
        reasons = "; ".join(d["gate_reasons"]).replace("|", "\\|")
        lines.append(f"| {d['id']} | {d['page']} | {reasons} | {rp(d.get('docling'))} | "
                     f"{rp(d.get('paddle'))} | **{d['status']}** ({d['source']}) |")
    review = [d for d in report if d["status"] == "needs_review"]
    if review:
        lines += ["", "## Needs review", ""]
        for d in review:
            lines.append(f"- **{d['id']}** (p.{d['page']}, crop `{d.get('crop')}`)")
            for side in ("docling", "paddle"):
                probs = (d.get(side) or {}).get("problems") or []
                lines.append(f"  - {side}: {'; '.join(probs) or 'ok'}")
    (root / "table_validation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
