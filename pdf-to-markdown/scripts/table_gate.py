#!/usr/bin/env python3
"""Table quality gate — check every Docling table against the PDF text layer.

For each table in provenance/chNN.json this finds its TABLE_START block in
md/, reads the words PyMuPDF sees inside the table's bbox, and scores the
Markdown against them:

  recall      share of PDF tokens present in the table (multiset)
  precision   share of distinct table tokens that occur in the PDF region
  numbers     PDF numbers missing from the table (any missing number fails)
  noise       cells carrying page furniture such as "© ESC 2024"
  structure   marker missing from md/, or column count off from provenance

A table on a page without a text layer (scanned) cannot be checked this way;
it is reported NO_TEXT and routed to PaddleOCR like a failed table.

Usage:
  python table_gate.py --root "Output/Book Name"            # report
  python table_gate.py --root "Output/Book Name" --json gate.json
  python table_gate.py --root "Output/Book Name" --only 5,7

Exit 0 when every table passes, 1 when any table fails or has no text layer.
repair_tables.py imports this module and repairs what it flags.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

# ---------------------------------------------------------------- thresholds
MIN_RECALL = 0.97
MIN_PRECISION = 0.95
MAX_EXTRA_TOKENS = 0  # any word the PDF text layer lacks is an OCR error or invented
BBOX_PAD = 2.0  # pt, so glyphs touching the bbox edge are not clipped
SHORT_CELL_MAX = 6  # chars: a line this short in an all-short block is a cell value
COL_TOL = 20.0  # pt: lines whose left edges are this close form one column
ROW_TOL = 2.5   # pt: item starts this close in height belong to one row
CONT_MAX_GAP = 14.0  # pt: larger vertical gap below a bbox ends the table

# Page furniture that layout models glue into table cells. Removed from both
# the PDF reference and every candidate before scoring.
NOISE_PATTERNS = [
    re.compile(r"©\s*[A-Z][A-Za-z&. ]{1,40}?\s*(19|20)\d{2}"),
    re.compile(r"©"),
]

TABLE_BLOCK_RE = re.compile(
    r"<!--\s*TABLE_START:\s*(?P<id>\S+)\s*\|(?P<attrs>[^>]*?)-->\n"
    r"(?P<body>.*?)\n?"
    r"<!--\s*TABLE_END:\s*(?P=id)\s*-->",
    re.S,
)

LATEX_MAP = {
    r"\pm": "±", r"\geq": "≥", r"\ge": "≥", r"\leq": "≤", r"\le": "≤",
    r"\times": "×", r"\%": "%", r"\cdot": "·", r"\geqslant": "≥",
    r"\leqslant": "≤", r"\rightarrow": "→", r"\to": "→", r"\alpha": "α",
    r"\beta": "β", r"\mu": "µ", r"\approx": "≈", r"\neq": "≠",
}

# Commas always split numbers: "41,42" (citations) and "54,2" (decimal comma)
# tokenize the same way on both sides, so nothing is lost by not telling them apart.
TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[^\W\d_]+", re.U)
NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")


# ------------------------------------------------------------------ text utils
def delatex(text: str) -> str:
    """PaddleOCR writes symbols as inline LaTeX: \\(\\pm\\) -> ±."""
    text = re.sub(r"\\\(|\\\)|\\\[|\\\]|\$", "", text)
    for k in sorted(LATEX_MAP, key=len, reverse=True):
        text = re.sub(re.escape(k) + r"(?![A-Za-z])", LATEX_MAP[k], text)
    text = re.sub(r"\\mathrm\{([^}]*)\}|\\text\{([^}]*)\}",
                  lambda m: m.group(1) or m.group(2) or "", text)
    text = re.sub(r"[\^_]\{+([^{}]*)\}+", r" \1", text)  # superscript: "Class a", "patient. 41,42"
    text = re.sub(r"\{\}", "", text)
    text = text.replace("\\n", " ")  # Paddle writes in-cell line breaks as a literal \n
    text = re.sub(r"[\^_](\w)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def strip_noise(text: str) -> str:
    for pat in NOISE_PATTERNS:
        text = pat.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def has_noise(text: str) -> bool:
    return any(p.search(text) for p in NOISE_PATTERNS)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return text.replace("\u00ad", "")  # soft hyphen


def tokens(text: str) -> list[str]:
    # glyphs first: NFKC would turn a "¼" that stands for "=" into the numbers 1 and 4
    return TOKEN_RE.findall(normalize(apply_glyph_map(text)))


# ------------------------------------------------------------------- markdown
def parse_md_table(body: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in body.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", s.strip("|"))]
        if cells and all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue  # separator row
        rows.append([c.replace("\\|", "|") for c in cells])
    return rows


def grid_to_markdown(grid: list[list[str]]) -> str:
    if not grid:
        return ""
    ncols = max(len(r) for r in grid)
    rows = [[(c or "").replace("|", "\\|").replace("\n", " ").strip()
             for c in r] + [""] * (ncols - len(r)) for r in grid]
    widths = [max(3, *(len(r[i]) for r in rows)) for i in range(ncols)]

    def fmt(r: list[str]) -> str:
        return "| " + " | ".join(c.ljust(widths[i]) for i, c in enumerate(r)) + " |"

    out = [fmt(rows[0]), "|" + "|".join("-" * (w + 2) for w in widths) + "|"]
    out += [fmt(r) for r in rows[1:]]
    return "\n".join(out)


def grid_text(grid: list[list[str]]) -> str:
    return " ".join(c for r in grid for c in r)


def find_blocks(md_text: str) -> dict[str, re.Match]:
    return {m.group("id"): m for m in TABLE_BLOCK_RE.finditer(md_text)}


# ------------------------------------------------------------------ PDF words
def join_spans(spans: list[dict]) -> str:
    """Join a line's spans, with a space only where the PDF has a gap or a size
    change. A superscript mark ("Classᵃ") is split off; a ligature drawn from
    another font ("conﬁdent") is not torn into "con ﬁ dent"."""
    out = spans[0]["text"]
    for prev, sp in zip(spans, spans[1:]):
        gap = sp["bbox"][0] - prev["bbox"][2]
        size_jump = abs(sp["size"] - prev["size"]) > 0.15 * max(prev["size"], 1)
        sep = " " if gap > 0.15 * max(sp["size"], 1) or size_jump else ""
        out += sep + sp["text"]
    return out


# Some fonts store symbols as other glyphs in the text layer (KDIGO: "≥" as
# "$", "+" as "þ", "=" as "¼"). Docling copies them, so text-layer checks
# cannot see it. repair_tables.py learns the mapping from PaddleOCR and sets
# GLYPH_MAP; until then cell comparisons use the glyphs as they are.
GLYPH_PATTERNS = {
    "$": re.compile(r"\$(?=\s?\d)"),
    "þ": re.compile(r"þ"),
    "¼": re.compile(r"¼"),
}
GLYPH_MAP: dict[str, str] = {}


def glyph_suspects(text: str) -> list[str]:
    return [g for g, pat in GLYPH_PATTERNS.items() if pat.search(text)]


def apply_glyph_map(text: str, mapping: dict[str, str] | None = None) -> str:
    for g, sym in (mapping if mapping is not None else GLYPH_MAP).items():
        text = GLYPH_PATTERNS[g].sub(sym, text)
    return text


DASHES = str.maketrans({"–": "-", "—": "-", "−": "-", "‑": "-", "‐": "-"})


def cell_key(text: str) -> str:
    # Docling writes "60-89" where the PDF draws "60–89"
    return re.sub(r"\s+", "", normalize(apply_glyph_map(strip_noise(text))).translate(DASHES))


def is_value_cell(key: str) -> bool:
    """A short standalone value ("i", "iia", "b", "≥140") — not a wrapped word."""
    if not key or len(key) > SHORT_CELL_MAX:
        return False
    return any(ch.isdigit() for ch in key) or len(key) <= 3


def block_is_values(block: dict) -> bool:
    keys = [cell_key("".join(sp["text"] for sp in ln.get("spans", [])))
            for ln in block.get("lines", [])]
    keys = [k for k in keys if k]
    return bool(keys) and all(is_value_cell(k) for k in keys)


def continuation_below(page: pymupdf.Page, bbox_xyxy: list[float]) -> pymupdf.Rect | None:
    """Rect of table rows that sit below a truncated Docling bbox, else None.

    Walks down from the bbox through blocks in the same column band, stopping
    at the first vertical gap wider than CONT_MAX_GAP. The bbox counts as
    truncated only when that run holds a block of bare values (Class/Level
    cells, numbers) — plain body text right after a table does not.
    """
    r = pymupdf.Rect(bbox_xyxy)
    blocks = [b for b in page.get_text("dict")["blocks"] if b.get("type") == 0]
    below = []
    for b in blocks:
        br = pymupdf.Rect(b["bbox"])
        if br.y0 < r.y1 - 1 or br.width <= 0:
            continue
        overlap = max(0.0, min(br.x1, r.x1) - max(br.x0, r.x0))
        if overlap / br.width >= 0.6:
            below.append((br, b))
    below.sort(key=lambda t: t[0].y0)
    bottom, run, has_values = r.y1, [], False
    for br, b in below:
        if br.y0 - bottom > CONT_MAX_GAP:
            break
        text = " ".join(sp["text"] for ln in b.get("lines", []) for sp in ln.get("spans", []))
        if CONTINUED_RE.match(text):
            break  # "Continued" footer of a table running onto the next page
        run.append(br)
        bottom = max(bottom, br.y1)
        has_values = has_values or block_is_values(b)
    if not has_values:
        return None
    ext = pymupdf.Rect(r)
    for br in run:
        ext |= br
    return ext


CONTINUED_RE = re.compile(r"^\s*\(?\s*continued\s*\)?\s*$", re.I)
SENTENCE_END = re.compile(r"[.;:!?)\]]\s*[\d,–\-\s]*$")


def split_sentences(grid: list[list[str]]) -> list[int]:
    """Rows whose long text cell stops mid-sentence and the next row goes on in
    lowercase: a row boundary drawn through one sentence (Rec Table 1, p.24)."""
    hits = []
    for i in range(1, len(grid) - 1):
        cur, nxt = grid[i], grid[i + 1]
        if not cur or not nxt:
            continue
        a, b = cur[0].strip(), nxt[0].strip()
        if len(a.split()) >= 8 and b and b[0].islower() and not SENTENCE_END.search(a):
            hits.append(i)
    return hits


ITEM_START = re.compile(r"^[(\[\"'‘“]?[A-Z0-9≥≤<>]")  # bullets (•, ·, \x0f) excluded: a list inside one cell


def pdf_row_starts(data: dict, rect: pymupdf.Rect) -> tuple[list[tuple], list[tuple]]:
    """Text lines that open a PDF table row: (x0, y0, x1, y1, text).

    A line opens an item when it begins with a capital/number/bullet and has
    row padding above it or follows a short line (a list, not wrapped prose).
    It opens a row only when another text column opens an item at the same
    height. Value cells (I, B, 1.6) are ignored: they sit mid-row.
    Returns (row-opening lines, all text lines).
    """
    lines = []
    for block in data.get("blocks", []):
        for ln in block.get("lines", []):
            x0, y0, x1, y1 = ln["bbox"]
            if not rect.contains(pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)):
                continue
            spans = [sp for sp in ln.get("spans", []) if sp["text"].strip()]
            if spans:
                text = strip_noise(join_spans(spans))
                if text and not is_value_cell(cell_key(text)):
                    lines.append((x0, y0, x1, y1, text))
    cols: list[list[tuple]] = []
    for ln in sorted(lines, key=lambda l: l[0]):
        if cols and ln[0] - cols[-1][0][0] <= COL_TOL:
            cols[-1].append(ln)
        else:
            cols.append([ln])
    starts: list[tuple[int, tuple]] = []
    for ci, col in enumerate(cols):
        col.sort(key=lambda l: l[1])
        right = max(l[2] for l in col)
        width = max(right - min(l[0] for l in col), 1)
        prev = None
        for ln in col:
            if prev is None:
                new_item = True
            else:
                spaced = ln[1] - prev[3] >= 0.5 * (ln[3] - ln[1])
                prev_short = prev[2] < right - 0.35 * width
                new_item = spaced or prev_short
            if new_item and ITEM_START.match(ln[4]):
                starts.append((ci, ln))
            prev = ln
    opening = []
    for ci, ln in starts:
        if any(cj != ci and abs(o[1] - ln[1]) <= ROW_TOL for cj, o in starts):
            opening.append(ln)
    return opening, lines


def merged_row_cells(data: dict, rect: pymupdf.Rect, grid: list[list[str]]) -> list[str]:
    """Cells that contain two or more row-opening PDF lines ("Age Race …",
    "High Low"): Docling merged several table rows into one cell.

    The cell is walked token by token, matching whole PDF lines greedily
    (longest first), so a word inside a longer line ("patients" in "Most
    patients should…") can never pass for a one-word opening line.
    """
    opening, lines = pdf_row_starts(data, rect)
    if len(opening) < 2:
        return []
    open_top = {id(l): round(l[1]) for l in opening}
    by_first: dict[str, list[tuple[list[str], tuple]]] = {}
    for l in lines:
        t = tokens(l[4])
        if t:
            by_first.setdefault(t[0], []).append((t, l))
    for v in by_first.values():
        v.sort(key=lambda x: -len(x[0]))
    bad = []
    for row in grid:
        for cell in row:
            if " - " in cell:  # Docling's "Header - subheader" label, not row text
                continue
            ct = tokens(cell)
            tops, i = set(), 0
            while i < len(ct):
                for lt, l in by_first.get(ct[i], []):
                    if ct[i:i + len(lt)] == lt:
                        if id(l) in open_top:
                            tops.add(open_top[id(l)])
                        i += len(lt)
                        break
                else:
                    i += 1
            if len(tops) >= 2:
                bad.append(cell[:40])
    return bad


def repeated_in_cell(grid: list[list[str]], n: int = 5) -> list[str]:
    """Cells repeating a run of n words: Docling folded spanned rows into one cell."""
    bad = []
    for row in grid:
        for cell in row:
            t = tokens(cell)
            grams = Counter(tuple(t[i:i + n]) for i in range(len(t) - n + 1))
            if grams and grams.most_common(1)[0][1] >= 2:
                bad.append(cell[:40])
    return bad


def orphan_value_rows(grid: list[list[str]]) -> list[int]:
    """Rows carrying value cells but an empty text cell, in a table whose other
    rows have text there: that row's text was merged into a neighbour."""
    if len(grid) < 3:
        return []
    texty = sum(1 for r in grid[1:] if r and len(r[0].strip()) > SHORT_CELL_MAX)
    if texty < 2:
        return []
    return [i for i, r in enumerate(grid[1:], 1)
            if r and not r[0].strip()
            and any(is_value_cell(cell_key(c)) for c in r[1:] if c.strip())]


@dataclass
class Region:
    """What the PDF text layer holds inside one table bbox."""
    tokens: list[str]
    joined: set[str]          # words hyphenated across lines, rejoined
    short_cells: Counter      # standalone short values: "I", "IIa", "B", "≥140"
    surface: dict[str, str] = field(default_factory=dict)  # token -> PDF spelling
    # (tokens of the text line beside a run of value cells, the values left->right)
    anchors: list[tuple[list[str], list[str]]] = field(default_factory=list)
    layout: dict | None = None            # page dict for row geometry
    rect: pymupdf.Rect | None = None


def pdf_region(page: pymupdf.Page, bbox_xyxy: list[float]) -> Region:
    rect = pymupdf.Rect(bbox_xyxy) + (-BBOX_PAD, -BBOX_PAD, BBOX_PAD, BBOX_PAD)
    rect &= page.rect
    # Spans, not words: a superscript footnote mark ("Classᵃ") is its own span
    # but glued to the word in get_text("words").
    lines: list[str] = []
    short = Counter()
    data = page.get_text("dict", clip=rect, sort=True)
    for block in data.get("blocks", []):
        block_lines = []
        for line in block.get("lines", []):
            spans = [sp for sp in line.get("spans", [])
                     if sp["text"].strip()
                     and rect.contains(pymupdf.Point((sp["bbox"][0] + sp["bbox"][2]) / 2,
                                                     (sp["bbox"][1] + sp["bbox"][3]) / 2))]
            if spans:
                # page furniture spans several spans ("© ESC 2024"): strip per line
                block_lines.append(strip_noise(join_spans(spans)))
        lines.extend(block_lines)
        # A one-line block of a few characters is a cell value of its own
        # (Class/Level, a threshold). Wrong row boundaries drop or shift these
        # while barely moving token recall.
        keys = [cell_key(t) for t in block_lines if t]
        if keys and all(is_value_cell(k) for k in keys):
            short.update(keys)
    toks: list[str] = []
    joined: set[str] = set()
    surface: dict[str, str] = {}
    for i, lt in enumerate(lines):
        toks.extend(tokens(lt))
        for w in TOKEN_RE.findall(unicodedata.normalize("NFKC", lt)):
            surface.setdefault(normalize(w), w)
        if lt.endswith("-") and i + 1 < len(lines):
            a, b = tokens(lt), tokens(lines[i + 1])
            if a and b:
                joined.add(a[-1] + b[0])
    return Region(toks, joined, short, surface, value_anchors(data, rect), data, rect)


def value_anchors(data: dict, rect: pymupdf.Rect) -> list[tuple[list[str], list[str]]]:
    """Pair each row of value cells with the text line level with it on its left.

    In the PDF, "IIa  B" sits beside the recommendation it grades. Counting
    values cannot see a candidate that shifts them onto the wrong row; this
    pairing can: the row holding that line must carry those values next.
    """
    value_lines, text_lines = [], []
    for block in data.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for ln in block.get("lines", []):
            x0, y0, x1, y1 = ln["bbox"]
            if not rect.contains(pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)):
                continue
            text = strip_noise("".join(sp["text"] for sp in ln.get("spans", [])))
            if not text:
                continue
            # line-level: values often share a block with their row's text
            is_val = is_value_cell(cell_key(text))
            (value_lines if is_val else text_lines).append((x0, y0, x1, y1, text))
    # cluster value lines into rows by vertical centre
    rows: list[list[tuple]] = []
    for vl in sorted(value_lines, key=lambda l: ((l[1] + l[3]) / 2, l[0])):
        yc = (vl[1] + vl[3]) / 2
        if rows and abs(yc - (rows[-1][0][1] + rows[-1][0][3]) / 2) <= 3:
            rows[-1].append(vl)
        else:
            rows.append([vl])
    out = []
    for row in rows:
        row.sort(key=lambda l: l[0])
        # split a row where another text column sits between value runs
        runs, cur = [], [row[0]]
        for vl in row[1:]:
            gap_has_text = any(t[0] >= cur[-1][2] and t[2] <= vl[0]
                               and t[1] < vl[3] and t[3] > vl[1] for t in text_lines)
            if gap_has_text:
                runs.append(cur)
                cur = [vl]
            else:
                cur.append(vl)
        runs.append(cur)
        for run in runs:
            gx0, gy0 = run[0][0], min(l[1] for l in run)
            gy1 = max(l[3] for l in run)
            left = [t for t in text_lines
                    if t[2] <= gx0 + 1 and min(t[3], gy1 + 2) - max(t[1], gy0 - 2) > 0]
            if not left:
                continue
            anchor = max(left, key=lambda t: t[2])  # nearest on the left
            atoks = tokens(anchor[4])
            if len(atoks) >= 3:
                out.append((atoks, [cell_key(l[4]) for l in run]))
    return out


def _contains_seq(hay: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


def misaligned_values(region: "Region", grid: list[list[str]]) -> list[str]:
    """Anchored value runs whose row in the candidate carries other values."""
    bad = []
    for atoks, values in region.anchors:
        seen = ok = False
        for row in grid:
            for j, cell in enumerate(row):
                if not _contains_seq(tokens(cell), atoks):
                    continue
                nxt = [cell_key(c) for c in row[j + 1:] if c.strip()][:len(values)]
                if "".join(values) not in cell_key(cell) and not all(map(is_value_cell, nxt or [""])):
                    continue  # prose follows: a label in the next column, not a value cell
                seen = True
                # values kept in the anchor's own cell ("… 43", "… (a)") are on the right row too
                if nxt == values or "".join(values) in cell_key(cell):
                    ok = True
        if seen and not ok:
            bad.append(f"{' '.join(atoks[:5])}…→{'/'.join(values)}")
    return bad


@dataclass
class Score:
    recall: float
    precision: float
    missing_numbers: list[str]
    missing_tokens: list[str]
    extra_tokens: list[str]
    missing_cells: dict[str, int]   # short value -> how many cells short
    misaligned: list[str]           # value runs sitting on the wrong row
    merged: list[str]               # cells holding text of several PDF rows
    n_ref: int
    n_cand: int

    @property
    def f1(self) -> float:
        if self.recall + self.precision == 0:
            return 0.0
        return 2 * self.recall * self.precision / (self.recall + self.precision)

    def problems(self) -> list[str]:
        out = []
        if self.recall < MIN_RECALL:
            out.append(f"recall {self.recall:.3f} < {MIN_RECALL}")
        if self.precision < MIN_PRECISION:
            out.append(f"precision {self.precision:.3f} < {MIN_PRECISION}")
        elif len(self.extra_tokens) > MAX_EXTRA_TOKENS:
            out.append(f"tokens not in PDF {self.extra_tokens[:8]}")
        if self.missing_numbers:
            out.append(f"missing numbers {self.missing_numbers[:8]}")
        if self.missing_cells:
            out.append(f"missing short cells {self.missing_cells}")
        if self.misaligned:
            out.append(f"values on wrong row {self.misaligned[:3]}")
        if self.merged:
            out.append(f"cells merge several PDF rows {self.merged[:3]}")
        return out

    def passes(self) -> bool:
        return not self.problems()

    def as_dict(self) -> dict:
        return {**asdict(self), "f1": round(self.f1, 4)}


def score_against(region: Region, grid: list[list[str]], context: str = "") -> Score:
    """Score a candidate table grid against the PDF text of its region.

    `context` (the caption) may account for PDF tokens — Docling moves a title
    drawn inside the table frame into the caption — but never counts against
    precision, since a caption usually sits outside the bbox.
    """
    ref = region.tokens
    cand = tokens(strip_noise(grid_text(grid)))
    ref_c = Counter(ref)
    cand_c = Counter(cand) + Counter(tokens(strip_noise(context)))
    found = sum(min(n, cand_c[t]) for t, n in ref_c.items())
    missing = [t for t, n in ref_c.items() if cand_c[t] < n]
    # PDF halves of a joined word count as found when the candidate has the join
    cand_set = set(cand)
    rescued = 0
    for t in list(missing):
        if any(j.startswith(t) or j.endswith(t) for j in region.joined & cand_set):
            rescued += ref_c[t] - min(ref_c[t], cand_c[t])
            missing.remove(t)
    recall = (found + rescued) / len(ref) if ref else 1.0
    ref_set = set(ref) | region.joined
    extra = sorted(t for t in cand_set if t not in ref_set)
    precision = 1 - len(extra) / len(cand_set) if cand_set else 0.0
    missing_numbers = sorted(t for t in missing if NUMBER_RE.match(t))
    cells = Counter(cell_key(c) for row in grid for c in row)
    missing_cells = {v: n - cells[v] for v, n in region.short_cells.items() if cells[v] < n}
    return Score(round(recall, 4), round(precision, 4), missing_numbers,
                 sorted(missing)[:30], extra[:30], missing_cells,
                 misaligned_values(region, grid),
                 merged_row_cells(region.layout, region.rect, grid) if region.layout else [],
                 len(ref), len(cand))


# ---------------------------------------------------------------------- gate
@dataclass
class TableCheck:
    id: str
    chapter: int
    stem: str
    page: int
    bbox_xyxy: list[float] | None
    caption: str
    verdict: str = "PASS"  # PASS | FAIL | NO_TEXT
    reasons: list[str] = field(default_factory=list)
    score: dict | None = None
    md_rows: int = 0
    md_cols: int = 0
    prov_rows: int = 0
    prov_cols: int = 0
    crop_xyxy: list[float] | None = None  # bbox extended over truncated rows


def load_chapters(root: Path, only: set[int] | None):
    """Yield (chapter, stem, provenance dict) for chapters with provenance."""
    for prov_path in sorted((root / "provenance").glob("ch*.json")):
        prov = json.loads(prov_path.read_text(encoding="utf-8"))
        ch = int(prov.get("chapter", -1))
        if only and ch not in only:
            continue
        src = prov.get("source_pdf")
        if not src:
            continue
        yield ch, Path(src).stem, prov


def check_table(el: dict, md_text: str, blocks: dict, doc: pymupdf.Document,
                stem: str) -> TableCheck:
    tc = TableCheck(
        id=el["id"], chapter=el["chapter"], stem=stem, page=int(el["page"]),
        bbox_xyxy=el.get("bbox_xyxy"), caption=el.get("caption") or "",
        prov_rows=int(el.get("n_rows") or 0), prov_cols=int(el.get("n_cols") or 0),
    )
    m = blocks.get(tc.id)
    if m is None:
        tc.verdict, tc.reasons = "FAIL", ["marker missing from md"]
        return tc
    grid = parse_md_table(m.group("body"))
    tc.md_rows = len(grid)
    tc.md_cols = max((len(r) for r in grid), default=0)
    if not grid:
        tc.verdict, tc.reasons = "FAIL", ["empty table block"]
        return tc
    text = grid_text(grid)
    if has_noise(text):
        tc.reasons.append("noise in cells (©…)")
    if rows := split_sentences(grid):
        tc.reasons.append(f"row boundary inside a sentence at row(s) {rows}")
    if rows := orphan_value_rows(grid):
        tc.reasons.append(f"values without row text at row(s) {rows}")
    if cells := repeated_in_cell(grid):
        tc.reasons.append(f"text repeated inside a cell {cells[:2]}")
    if glyphs := glyph_suspects(text):
        tc.reasons.append(f"symbols stored as glyphs {glyphs} (e.g. $90 for ≥90)")
    if tc.prov_cols and tc.md_cols and tc.md_cols < tc.prov_cols:
        tc.reasons.append(f"md has {tc.md_cols} cols, Docling saw {tc.prov_cols}")

    if not tc.bbox_xyxy or not (1 <= tc.page <= doc.page_count):
        tc.reasons.append("no bbox/page in provenance")
        tc.verdict = "FAIL"
        return tc
    page = doc[tc.page - 1]
    ext = continuation_below(page, tc.bbox_xyxy)
    if ext is not None:
        tc.crop_xyxy = [round(v, 2) for v in ext]
        tc.reasons.append(f"table continues {ext.y1 - tc.bbox_xyxy[3]:.0f}pt below bbox")
    region = pdf_region(page, tc.bbox_xyxy)
    if len(region.tokens) < 3:
        tc.verdict = "NO_TEXT"
        tc.reasons.append("no text layer in table region")
        return tc
    s = score_against(region, grid, tc.caption)
    tc.score = s.as_dict()
    tc.reasons += s.problems()
    if tc.reasons:
        tc.verdict = "FAIL"
    return tc


def run_gate(root: Path, only: set[int] | None = None) -> list[TableCheck]:
    results: list[TableCheck] = []
    for ch, stem, prov in load_chapters(root, only):
        tables = [e for e in prov.get("elements", []) if e.get("element_type") == "table"]
        if not tables:
            continue
        md_path = root / "md" / f"{stem}.md"
        pdf_path = root / "pdf" / f"{stem}.pdf"
        if not md_path.exists() or not pdf_path.exists():
            for el in tables:
                results.append(TableCheck(el["id"], ch, stem, int(el["page"]),
                                          el.get("bbox_xyxy"), el.get("caption") or "",
                                          "FAIL", ["chapter md/pdf missing"]))
            continue
        md_text = md_path.read_text(encoding="utf-8")
        blocks = find_blocks(md_text)
        with pymupdf.open(pdf_path) as doc:
            for el in tables:
                results.append(check_table(el, md_text, blocks, doc, stem))
    return results


def print_report(results: list[TableCheck]) -> None:
    n = Counter(r.verdict for r in results)
    print(f"tables={len(results)} pass={n['PASS']} fail={n['FAIL']} no_text={n['NO_TEXT']}")
    for r in results:
        if r.verdict == "PASS":
            continue
        sc = r.score or {}
        rp = f"R={sc.get('recall', 0):.2f} P={sc.get('precision', 0):.2f}" if sc else "—"
        print(f"  {r.verdict:<7} {r.id:<12} p.{r.page:<3} {rp}  {'; '.join(r.reasons)}")


def parse_only(s: str | None) -> set[int] | None:
    if not s:
        return None
    return {9999 if x.strip().lower() == "back_matter" else int(x) for x in s.split(",") if x.strip()}


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--only", help="chapter numbers, e.g. 5,7")
    ap.add_argument("--json", help="write the full per-table report here")
    args = ap.parse_args()

    results = run_gate(Path(args.root), parse_only(args.only))
    print_report(results)
    if args.json:
        Path(args.json).write_text(
            json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False),
            encoding="utf-8")
    return 0 if all(r.verdict == "PASS" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
