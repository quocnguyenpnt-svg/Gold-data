#!/usr/bin/env python3
"""Build reference.json, figures_reference.json and tables_preview.md for the 2026 ESC Guidelines
for the management of heart failure (gold, Opus).

Every label comes from the source PDF (text layer, vector drawings, renders). Nothing is read from
pipeline output, from paddleocr-local/, from pdf-to-markdown/, or from any other gold set.

Rule-based parts, computed here:
- page anchors, printed page labels, two-column reading-order chains;
- every table with Class/Level cells (28 Recommendation Tables, Table 5 New recommendations,
  Table 6 Revised recommendations), extracted from the coloured Class/Level cell pairs: one scored
  entry per page and column segment, every graded row and every in-table sub-heading row;
- figure boxes (the red ESC frame, grown by 12 pt to the logo and drawings on it) and the numeric
  anchors inside flowchart figures.
Judgement parts are in tables_gold.py: the 18 tables without Class/Level cells, the figures that
are tables drawn as graphics, and the figure route classes.

  python3 ESC_HF_2026_opus/build_reference.py --source "ESC HF 2026.pdf"

Needs pymupdf. The scorers (evaluate.py, evaluate_figures.py) need only the standard library.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata

import pymupdf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from tables_gold import CONTENT, FL, FLOW_ANCHORS, HAND_TABLES, IL, ROUTE_OF, TABLE_REF, TB  # noqa: E402

SHA256 = "a43de166e39ce0344d7aa5bdc90b9afccc37259eacca0dfa8958de5220ac6038"
N_FIGURES = 23
N_RT = 28
PAGE_OFFSET = 5345  # printed journal page = PDF page + 5345 (EHJ 2026;47:5346-5457)

# ---------------------------------------------------------------- parts
# Chapter starts come from the level-2 bookmarks, names from the printed table of contents
# (pp. 3-4: the bookmarks drop the numbers of 18. Appendix and 19. References). A chapter owns the
# pages from its start to the page before the next chapter's start. Chapters 15, 16, 17 and 18 all
# start on p. 80; the page goes to 17. Author information, which fills most of it (same choice as
# for the identical layout of the 2024 hypertension guidelines). 15, 16 and 18 have no part.
# 19. References is bookmarked twice on p. 81.
PARTS = [
    ("00_Front_Matter", 1, 6),
    ("01_1. Preamble", 7, 8),
    ("02_2. Introduction", 9, 14),
    ("03_3. Definition, epidemiology, and classifications", 15, 18),
    ("04_4. Prevention of heart failure", 19, 20),
    ("05_5. Diagnosis of chronic heart failure", 21, 30),
    ("06_6. Management of chronic heart failure", 31, 41),
    ("07_7. Decompensated heart failure", 42, 51),
    ("08_8. Advanced heart failure", 52, 57),
    ("09_9. Cardiovascular comorbidities", 58, 64),
    ("10_10. Non-cardiovascular comorbidities", 65, 68),
    ("11_11. Multidisciplinary team management, long-term follow-up, and patient care", 69, 73),
    ("12_12. Specific conditions", 74, 76),
    ("13_13. Key messages", 77, 77),
    ("14_14. Gaps in evidence", 78, 79),
    ("17_17. Author information", 80, 80),
    ("19_19. References", 81, 112),
]
# heading that must appear on each part's first page (checks the split against the page itself)
PART_HEADING = {7: "1. Preamble", 9: "2. Introduction", 15: "3. Definition, epidemiology",
                19: "4. Prevention of heart failure", 21: "5. Diagnosis of chronic heart",
                31: "6. Management of chronic heart", 42: "7. Decompensated heart failure",
                52: "8. Advanced heart failure", 58: "9. Cardiovascular comorbidities",
                65: "10. Non-cardiovascular comorbidities", 69: "11. Multidisciplinary team",
                74: "12. Specific conditions", 77: "13. Key messages", 78: "14. Gaps in evidence",
                80: "17. Author information", 81: "19. References"}

# two-column prose pages with no full-width table or figure between body lines, spread over the
# chapters (chapters 1 and 2 have none: abbreviation list, full-width tables and figures)
READING_ORDER_PAGES = [16, 19, 21, 22, 25, 32, 33, 34, 35, 42, 48, 54, 59, 62, 65, 66, 68, 71, 74,
                       78, 79, 85, 95, 105]

BODY = ("Lato-Regular", "Lato-Italic", "Lato-Bold", "Lato-BoldItalic")
CLS = re.compile(r"^(I|IIa|IIb|III)$")
LVL = re.compile(r"^(A|B|B1|B2|C)$")
CAP = re.compile(r"^(Recommendation Table \d+|Table \d+(?!\s*\)))\b")
_V = r"[<>≥≤~±]?\s?\d+(?:[.,]\d+)?%?"
NUM = re.compile(_V + r"(?:\s?[–/-]\s?" + _V + r")*"
                 r"(?:\s?(?:mL/min/1\.73 m|mg/g|mg/mmol|pg/mL|ng/L|ng/mL|µg/L|mmol/L|mmHg|m/s|g/m|"
                 r"mL/m|mL/kg/min|L/min/m|L/min|mL/h|mL|mg|ms|years|year|months|month|weeks|week|days|"
                 r"hours|min|h|mm|cm|kg|g|bpm|days/week|times/week))?"
                 r"(?![\w.])")


def tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"\w+|[<>≥≤=±]", text))


# ---------------------------------------------------------------- text layer
def _span_rect(s):
    """Span box without trailing blanks (the PDF pads some cells with spaces up to the margin)."""
    r = pymupdf.Rect(s["bbox"])
    t = s["text"]
    if t and t.rstrip() != t and t.strip():
        r.x1 = r.x0 + r.width * len(t.rstrip()) / len(t)
    return r


def page_lines(page):
    """Horizontal lines with superscript spans marked by '^' (a span ≥1.2 pt smaller than the
    line's largest). Rotated text (the 'Downloaded from' margin note, '© ESC 2026') is dropped."""
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            if abs(line["dir"][0] - 1) > 1e-3:
                continue
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            big = max(s["size"] for s in spans)
            text = "".join(("^" + s["text"]) if s["size"] < big - 1.2 and s["text"].strip() else s["text"]
                           for s in line["spans"]).strip()
            bare = re.sub(r"\s+", " ", "".join(" " if s["size"] < big - 1.2 and s["text"].strip() else s["text"]
                                               for s in line["spans"])).strip()
            r = pymupdf.Rect(_span_rect(spans[0]))
            for s in spans[1:]:
                r |= _span_rect(s)
            out.append(dict(r=r, t=text, bare=bare, font=spans[0]["font"],
                            size=round(big, 1), fonts={s["font"] for s in spans}))
    return out


LEXICON = {"words": set(), "hyphenated": set()}


def set_lexicon(lines):
    """Words seen inside lines (never at a line break), to undo end-of-line hyphenation."""
    for L in lines.values():
        for l in L:
            ws = plain(l["t"]).split()
            for w in ws[:-1] if l["t"].endswith("-") else ws:
                w = w.strip(".,;:()[]‘’'\"").casefold()
                (LEXICON["hyphenated"] if "-" in w else LEXICON["words"]).add(w)


def _dehyphen(s, t):
    """Join 'preven-' + 'tion' as 'prevention', but 'cardioverter-' + 'defibrillator' as
    'cardioverter-defibrillator': the hyphen goes only when the closed-up word occurs elsewhere in
    the document and the hyphenated one does not."""
    head = re.search(r"(\S+)-$", s)[1].strip("([‘'\"").casefold()
    tail = re.match(r"\S+", t)[0].strip(".,;:)]’'\"").casefold()
    if (head + tail) in LEXICON["words"] and f"{head}-{tail}" not in LEXICON["hyphenated"]:
        return s[:-1] + t
    return s + t


def join(ls):
    """Cell text: lines in reading order, soft hyphens (U+00AD) and end-of-line hyphenation closed
    up."""
    s = ""
    for l in sorted(ls, key=lambda l: (round((l["r"].y0 + l["r"].y1) / 6), l["r"].x0)):
        t = l["t"]
        if s.endswith("\xad"):
            s = s[:-1] + t
        elif re.search(r"[a-z]-$", s) and re.match(r"[a-z]", t):
            s = _dehyphen(s, t)
        elif s:
            s += " " + t
        else:
            s = t
    return re.sub(r"\s+", " ", s.replace("\xad", "")).strip()


def within(l, box):
    cy = (l["r"].y0 + l["r"].y1) / 2
    return box.x0 - 1 <= l["r"].x0 and l["r"].x1 <= box.x1 + 1 and box.y0 <= cy <= box.y1


def plain(text):
    return text.replace("^", "")


def bold(l):
    return any("Bold" in f or "Heavy" in f for f in l["fonts"])


# ---------------------------------------------------------------- graded tables
def graded_rows(page, L):
    fills = [(d["rect"], d["fill"]) for d in page.get_drawings() if d.get("fill") and d["rect"].height > 6]
    cells = [r for r, f in fills if f != (1.0, 1.0, 1.0) and 20 < r.width < 45]

    def txt(box):
        return " ".join(l["t"] for l in L if within(l, box))

    rows = []
    for r in cells:
        c = txt(r)
        if not CLS.match(c):
            continue
        q = [q for q in cells if abs(q.x0 - r.x1) < 2 and abs(q.y0 - r.y0) < 1.5 and abs(q.y1 - r.y1) < 1.5]
        assert len(q) == 1 and LVL.match(txt(q[0])), (page.number + 1, r)
        q = q[0]
        # the row's text cell is the background fill ending at the Class cell
        left = [f for f, _ in fills if abs(f.x1 - r.x0) < 2.5 and f.y0 < r.y1 - 2 and f.y1 > r.y0 + 2
                and f.width > 40]
        assert left, (page.number + 1, r)
        box = pymupdf.Rect(min(f.x0 for f in left), r.y0, r.x0, r.y1)
        rows.append(dict(cls=r, lvl=q, c=c, l=txt(q), box=box,
                         text=join([l for l in L if within(l, box)])))
    return rows, fills


def segments(doc):
    segs = []
    for pno in range(1, doc.page_count + 1):
        page = doc[pno - 1]
        L = page_lines(page)
        rows, fills = graded_rows(page, L)
        if not rows:
            continue
        # Table 6 puts a 2021 and a 2026 Class/Level pair on one row
        for r in rows:
            r["right"] = any(abs(r["box"].x0 - o["lvl"].x1) < 3 and o["lvl"].y0 < r["cls"].y1
                             and o["lvl"].y1 > r["cls"].y0 for o in rows)
        for r in rows:
            r["left"] = any(o["right"] and abs(o["box"].x0 - r["lvl"].x1) < 3 and o["cls"].y0 < r["cls"].y1
                            and o["cls"].y1 > r["cls"].y0 for o in rows)
        groups = {}
        for r in rows:
            key = "dual" if (r["left"] or r["right"]) else (r["box"].x0 < 150, r["lvl"].x1 > 400)
            groups.setdefault(key, []).append(r)
        caps = [l for l in L if CAP.match(l["t"]) and bold(l)]
        for key, g in groups.items():
            x0 = min(r["box"].x0 for r in g)
            x1 = max(r["lvl"].x1 for r in g)
            g.sort(key=lambda r: (r["cls"].y0, r["cls"].x0))
            parts = [[g[0]]]
            for a, b in zip(g, g[1:]):
                if any(a["cls"].y1 - 1 <= c["r"].y0 <= b["cls"].y0 and x0 - 15 <= c["r"].x0 <= x1 for c in caps):
                    parts.append([b])
                else:
                    parts[-1].append(b)
            for part in parts:
                top = min(r["cls"].y0 for r in part)
                bot = max(r["cls"].y1 for r in part)
                grown = True
                while grown:  # header row and sub-heading bars sit on fills just above the rows
                    grown = False
                    for f, _ in fills:
                        if f.x0 >= x0 - 3 and f.x1 <= x1 + 3 and f.y1 >= top - 2.5 and f.y0 < top - 0.5 and f.height < 60:
                            top, grown = f.y0, True
                cap = [c for c in caps if c["r"].y1 <= top + 2 and x0 - 15 <= c["r"].x0 <= x1 and top - c["r"].y1 < 45]
                caption = None
                if cap:
                    c0 = max(cap, key=lambda c: c["r"].y0)
                    caption = plain(join([l for l in L if l["r"].y0 >= c0["r"].y0 - 1 and l["r"].y1 <= top + 1
                                          and c0["r"].x0 - 2 <= l["r"].x0 <= x1]))
                box = pymupdf.Rect(x0, top, x1, bot)
                row_boxes = [pymupdf.Rect(r["box"].x0, r["cls"].y0, r["lvl"].x1, r["cls"].y1) for r in part]
                rest = [l for l in L if within(l, box) and not any(within(l, b) for b in row_boxes)]
                header = [l for l in rest if "Bold" in l["font"] and l["size"] <= 8.5
                          and re.match(r"^(Recommendations?|Class|Level)", l["t"])]
                if header:  # the header row only; bold sub-headings like 'Recommendations for …' stay rows
                    hy = min(l["r"].y0 for l in header)
                    header = [l for l in header if l["r"].y0 < hy + 6]
                    hy0 = min(l["r"].y0 for l in header) - 1
                    hy1 = max(l["r"].y1 for l in header) + 1
                    rest = [l for l in rest if not hy0 <= l["r"].y0 <= hy1]
                subs = []
                for l in sorted(rest, key=lambda l: l["r"].y0):
                    if subs and l["r"].y0 - subs[-1][-1]["r"].y1 < 6 and abs(l["r"].x0 - subs[-1][0]["r"].x0) < 3:
                        subs[-1].append(l)
                    else:
                        subs.append([l])
                segs.append(dict(page=pno, box=box, dual=key == "dual", caption=caption, header=header,
                                 rows=part, subs=[(min(l["r"].y0 for l in s), join(s)) for s in subs]))
    # reading order: page, then left column before right column (full-width counts as left)
    segs.sort(key=lambda s: (s["page"], s["box"].x0 > 290, s["box"].y0))
    return segs


def label_for(text, others, min_words=6):
    """Shortest opening of the cell (≥ min_words words, no superscript) that no other first cell on
    the page contains."""
    words = [w for w in text.split() if w != "•"]
    # runs of words free of superscripts; a word carrying one is dropped whole, since a parser may
    # glue the superscript to it ('catheterizatione'). The opening run is tried first.
    runs, run = [], []
    for w in words:
        if "^" in w:
            runs.append(run)
            run = []
        else:
            run.append(w)
    runs.append(run)
    # other cells as a parser may render them: superscripts glued on, or set apart
    seen = [f" {tokens(v)} " for o in others for v in (plain(o), o.replace("^", " "))]
    for i, clean in enumerate(runs):
        if i and len(clean) < min_words:
            continue  # a later run must be long enough to stand on its own
        for n in range(min(min_words, len(clean)), len(clean) + 1):
            label = " ".join(clean[:n]).rstrip(",;:")
            tk = tokens(label)
            if tk and not any(f" {tk} " in s for s in seen):
                return label
    return None


def graded_tables(doc):
    segs = segments(doc)
    current, entries, count = None, [], {}
    by_page = {}
    for s in segs:
        by_page.setdefault(s["page"], []).append(s)
    for s in segs:
        if s["caption"]:
            m = re.match(r"^(Recommendation Table|Table) (\d+)", s["caption"])
            current = (("rt" if m[1].startswith("Rec") else "t") + m[2], s["caption"])
        assert current, s["page"]
        tid, caption = current
        base = f"{tid}-p{s['page']}"
        count[base] = count.get(base, 0) + 1
        sid = base if count[base] == 1 else f"{base}-right"
        assert count[base] <= 2 and (count[base] == 1 or s["box"].x0 > 290), base
        # every first cell on the page, for label uniqueness
        others_all = []
        for o in by_page[s["page"]]:
            for r in o["rows"]:
                if not (o["dual"] and r["right"]):
                    others_all.append(r["text"])
            others_all += [t for _, t in o["subs"]]
        width = 6 if s["dual"] else 3
        if s["header"]:
            hdr = sorted(s["header"], key=lambda l: l["r"].x0)
            headers = [l["t"].split("^")[0].strip() for l in hdr]
            assert len(headers) == width, (sid, headers)
        else:
            headers = [None] * width
        rows = []
        items = [(r["cls"].y0, "row", r) for r in s["rows"] if not (s["dual"] and r["right"])]
        items += [(y, "sub", t) for y, t in s["subs"]]
        for y, kind, item in sorted(items, key=lambda i: i[0]):
            if kind == "sub":
                rows.append(dict(label=plain(item), values=[None] * (width - 1), y=y, sub=True))
                continue
            r = item
            label = label_for(r["text"], [o for o in others_all if o is not r["text"]])
            assert label, (sid, r["text"])
            if s["dual"]:
                twin = [o for o in s["rows"] if o["right"] and abs(o["cls"].y0 - r["cls"].y0) < 2
                        and abs(o["cls"].y1 - r["cls"].y1) < 2]
                # a 2021 cell merged over several 2026 rows (or a 2026 cell merged over several 2021
                # rows) lands on whichever Markdown row the parser picks, so its Class/Level is not
                # scored (the 2021 label still is)
                spans = sum(1 for o in s["rows"] if o["right"] and o["cls"].y0 < r["cls"].y1 - 2
                            and o["cls"].y1 > r["cls"].y0 + 2)
                own = [r["c"], r["l"]] if spans <= 1 else [None, None]
                vals = own + [None] + ([twin[0]["c"], twin[0]["l"]] if len(twin) == 1 else [None, None])
            else:
                vals = [r["c"], r["l"]]
            rows.append(dict(label=label, values=vals, y=y, text=plain(r["text"]), raw=r["text"]))
        entries.append(dict(id=sid, source_page=s["page"], label=caption, column_headers=headers,
                            continues=None if s["caption"] else tid, box=[round(v, 1) for v in s["box"]],
                            rows=rows))
    return entries


# ---------------------------------------------------------------- figures
def red(c):
    return c and c[0] > 0.55 and c[1] < 0.3 and c[2] < 0.35


def figures(doc, lines):
    out = []
    for pno in range(1, doc.page_count + 1):
        page, L = doc[pno - 1], lines[pno]
        drawings = page.get_drawings()
        for l in L:
            m = re.match(r"^Figure (\d+)\b", l["t"])
            if not m or not bold(l):
                continue
            cap = l["r"]
            block = [l]
            for o in sorted(L, key=lambda o: o["r"].y0):
                if (o["r"].y0 > block[-1]["r"].y1 - 1 and o["r"].y0 - block[-1]["r"].y1 < 4
                        and abs(o["r"].x0 - cap.x0) < 12 and o["size"] <= 9.1):
                    block.append(o)
            frames = [d["rect"] for d in drawings if red(d.get("color")) and d["rect"].width > 150
                      and d["rect"].height > 80 and d["rect"].y1 <= cap.y0 + 2]
            frame = min(frames, key=lambda r: cap.y0 - r.y1)
            assert cap.y0 - frame.y1 < 40, (pno, m[1])
            grow = pymupdf.Rect(frame.x0 - 12, frame.y0 - 12, frame.x1 + 12, frame.y1 + 12)
            box = pymupdf.Rect(frame)
            for d in drawings:
                r = d["rect"]
                if grow.contains(r) and r.intersects(frame) and not (r.width < 0.5 and r.height < 0.5):
                    box |= r
            for o in L:
                if grow.contains(o["r"]) and o not in block and o["r"].intersects(frame):
                    box |= o["r"]
            caption = plain(join(block))
            # title = first sentence; the central illustration's title has two
            parts = re.split(r"(?<=[a-z\)])\. ", caption)
            title = parts[0] + (". " + parts[1] if parts[0].endswith("Central illustration") else "")
            title = title.strip().rstrip(".")
            out.append(dict(n=int(m[1]), page=pno, box=[round(v, 1) for v in box], title=title))
    out.sort(key=lambda f: f["n"])
    assert [f["n"] for f in out] == list(range(1, N_FIGURES + 1)), [f["n"] for f in out]
    for f in out:
        box = pymupdf.Rect(f["box"])
        anchors = []
        for l in lines[f["page"]]:
            if not box.contains(l["r"]):
                continue
            t = l["bare"]  # superscript spans (footnote letters, the + of uNa+) blanked out
            if re.fullmatch(r"[\d\s.,–-]+", t):
                continue  # bare step numbers, gauge ticks
            for m in NUM.finditer(t):
                for a in re.split(r"\s[–-]\s", m[0].strip()):
                    if re.search(r"[<>≥≤±%/–-]|[a-zA-Z]", a) and tokens(a) and a not in anchors:
                        anchors.append(a)
        f["anchors"] = anchors
        # most figures carry their labels as images, or as glyphs with no Unicode mapping
        text = "".join(l["t"] for l in lines[f["page"]] if box.contains(l["r"]))
        f["readable"] = sum(c.isascii() and c.isalpha() for c in text) > 100
    return out


# ---------------------------------------------------------------- build
def build(source):
    doc = pymupdf.open(source)
    sha = hashlib.sha256(Path(source).read_bytes()).hexdigest()
    assert sha == SHA256, sha
    part_of = {}
    for stem, first, last in PARTS:
        for pno in range(first, last + 1):
            part_of[pno] = (stem, pno - first + 1)
    assert sorted(part_of) == list(range(1, doc.page_count + 1))
    lines = {i + 1: page_lines(p) for i, p in enumerate(doc)}
    set_lexicon(lines)
    for pno, heading in PART_HEADING.items():
        assert any(plain(l["t"]).startswith(heading) and l["size"] >= 12 for l in lines[pno]), (pno, heading)
    # each part starts where its bookmark points
    marks = {t: p for lvl, t, p in doc.get_toc() if lvl == 2}
    for stem, first, _ in PARTS[1:]:
        title = stem.split("_", 1)[1]
        assert marks.get(title, marks.get(title.split(". ", 1)[1])) == first, stem

    figs = figures(doc, lines)
    graded = graded_tables(doc)
    hand = HAND_TABLES

    # visible captions per page
    visible = {}
    for pno, L in lines.items():
        for l in L:
            if bold(l) and (m := re.match(r"^(Recommendation Table \d+|Table \d+|Figure \d+)\b(?!\s*\))", l["t"])):
                if l["r"].y0 > 40 and m[1] not in visible.setdefault(pno, []):
                    visible[pno].append(m[1])
    for t in graded:
        if t["continues"]:
            name = ("Recommendation Table " if t["continues"].startswith("rt") else "Table ") + t["continues"][1:].lstrip("t")
            if name + " (continued)" not in visible.setdefault(t["source_page"], []):
                visible[t["source_page"]].append(name + " (continued)")
    for t in hand:
        if t.get("continues"):
            name = "Table " + t["continues"][1:]
            if name + " (continued)" not in visible.setdefault(t["source_page"], []):
                visible[t["source_page"]].append(name + " (continued)")

    # text anchors: 6 words from inside a line (first word dropped), unique in the part
    fig_boxes = {}
    for f in figs:
        fig_boxes.setdefault(f["page"], []).append(pymupdf.Rect(f["box"]))
    corpus = {stem: " " + " ".join(tokens(plain(l["t"])) for p in range(a, b + 1) for l in lines[p]) + " "
              for stem, a, b in PARTS}
    seen_count = {}

    def occurrences(stem, tk):
        n = len(tk.split())
        if (stem, n) not in seen_count:  # every token n-gram of the part, counted once
            toks = corpus[stem].split()
            grams = {}
            for i in range(len(toks) - n + 1):
                g = " ".join(toks[i:i + n])
                grams[g] = grams.get(g, 0) + 1
            seen_count[(stem, n)] = grams
        return seen_count[(stem, n)].get(tk, 0)

    def kind(l):
        if l["r"].y0 < 45 or l["t"].startswith("Downloaded from") or l["r"].x0 > 565:
            return "skip"
        if all(f.startswith(BODY) for f in l["fonts"]) and abs(l["size"] - 9.0) < 0.2:
            return "body"
        if all(f.startswith(BODY) for f in l["fonts"]) and 6.9 <= l["size"] <= 8.6:
            return "small"
        return "other"

    def candidates(pno, kinds):
        out = []
        stem = part_of[pno][0]
        for l in lines[pno]:
            if kind(l) not in kinds or l["r"].y1 > 760 or "^" in l["t"] or l["t"].endswith(("\xad", "-")):
                continue
            if any(fb.intersects(l["r"]) for fb in fig_boxes.get(pno, [])):
                continue
            words = l["t"].replace("\xad", "").split()
            if len(words) < 8:
                continue
            phrase = " ".join(words[1:7])
            tk = tokens(phrase)
            if len(tk.split()) < 5 or occurrences(stem, tk) != 1:
                continue
            out.append((l["r"], phrase))
        return out

    pages, order = [], []
    for pno in range(1, doc.page_count + 1):
        cands = candidates(pno, ("body",))
        if len(cands) < 2:
            cands += candidates(pno, ("small",))
        if len(cands) < 2:
            cands += candidates(pno, ("other",))
        cut = 60 + (750 - 60) / 3
        top = sorted([c for c in cands if c[0].y0 < cut], key=lambda c: (c[0].y0, c[0].x0))
        bottom = sorted([c for c in cands if c[0].y0 >= cut], key=lambda c: (c[0].y0, c[0].x0))
        chosen = []
        if top:
            chosen.append(top[len(top) // 2][1])
        if bottom:
            chosen.append(bottom[(2 * len(bottom)) // 3][1])
        if len(chosen) < 2 and len(cands) >= 2:
            chosen = [cands[0][1], cands[-1][1]]
        if not chosen:  # figure-only page: the caption's own words, which follow the figure number
            cap = [l for l in lines[pno] if re.match(r"^Figure \d+ ", l["t"])]
            chosen = [" ".join(cap[0]["t"].split()[2:8])]
        if len(chosen) < 2:
            print(f"note: p{pno} has {len(chosen)} text anchor")
        stem, local = part_of[pno]
        head = [l for l in lines[pno] if 20 <= l["r"].y0 <= 32]
        nums = [w for l in head for w in l["t"].split() if w.isdigit()]
        printed = nums[0] if nums else None
        if pno > 1:
            assert printed == str(pno + PAGE_OFFSET), (pno, printed)
        pages.append(dict(source_page=pno, part=stem, part_page=local, printed_label=printed,
                          source_type="digital", text_anchors=chosen,
                          visible_tables_and_figures=visible.get(pno, [])))
        if pno in READING_ORDER_PAGES:
            body = candidates(pno, ("body", "small") if pno >= 82 else ("body",))
            left = sorted([c for c in body if c[0].x1 < 300], key=lambda c: c[0].y0)
            right = sorted([c for c in body if c[0].x0 > 295], key=lambda c: c[0].y0)
            assert len(left) >= 3 and len(right) >= 1, (pno, len(left), len(right))
            # skip the column's first line: it may continue a paragraph from the previous page
            order.append(dict(id=f"p{pno}-two-column", source_page=pno,
                              anchors=[left[max(1, len(left) // 4)][1], left[-1][1], right[len(right) // 2][1]]))

    # tables
    tables = []
    for t in graded + hand:
        tables.append(dict(id=t["id"], source_page=t["source_page"], label=t["label"],
                           column_headers=t["column_headers"],
                           rows=[dict(label=r["label"], values=r["values"]) for r in t["rows"]]))
    ids = [t["id"] for t in tables]
    assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
    rt = {t["id"].split("-")[0] for t in graded if t["id"].startswith("rt")}
    assert rt == {f"rt{n}" for n in range(1, N_RT + 1)}, sorted(rt)
    for t in hand:  # every hand-labelled table sits on the page it names
        cap = t["label"].split(" ", 2)[:2]
        if cap[0] in ("Table", "Figure") and not t.get("continues"):
            assert " ".join(cap) in visible.get(t["source_page"], []), (t["id"], t["source_page"])

    # figures
    fig_entries, fig_full = [], []
    for f in figs:
        n = f["n"]
        ctype, alt = CONTENT[n]
        cls = ROUTE_OF[ctype]
        alt = [a for a in alt if a != cls]
        fid = f"fig{n}"
        fig_entries.append(dict(id=fid, source_page=f["page"], label=f["title"], bbox_xyxy=f["box"],
                                route_class=cls))
        entry = dict(id=fid, source_page=f["page"], label=f["title"], caption_key=f["title"],
                     content_type=ctype, kind={FL: "flowchart", IL: "illustration", TB: "table_image"}[cls],
                     bbox_xyxy=f["box"], bbox_method="bbox_frame", route_class=cls,
                     acceptable_route_classes=[cls] + alt)
        if alt:
            entry["ambiguous"] = True
        if cls == FL:
            # text layer where it is real Unicode (Figure 15); elsewhere read off renders
            assert (n in FLOW_ANCHORS) != f["readable"], (n, f["readable"])
            entry["flowchart_anchors"] = FLOW_ANCHORS[n] if n in FLOW_ANCHORS else f["anchors"]
        if n in TABLE_REF:
            entry["table_ref"] = TABLE_REF[n]
        fig_full.append(entry)

    source_meta = dict(filename=Path(source).name, pages=doc.page_count, sha256=sha)
    reference = dict(
        schema_version=1, dataset="esc-hf-2026-gold-opus", source=source_meta,
        coordinate_space="CropBox top-left, PDF points. Figure boxes exclude the caption.",
        parts=[dict(stem=s, first_source_page=a, last_source_page=b, source_type="digital") for s, a, b in PARTS],
        pages=pages, reading_order=order, tables=tables, figures=fig_entries,
        table_segments=[dict(id=t["id"], source_page=t["source_page"], continues=t["continues"],
                             bbox_xyxy=t["box"]) for t in graded])
    figref = dict(
        schema_version=1, dataset="ESC 2026 heart failure figure-extraction gold (Opus)", source=source_meta,
        coordinate_space="CropBox top-left, PDF points, source page. Figure boxes exclude the caption.",
        method=dict(
            bbox_frame="the red ESC frame above the 'Figure N' caption, grown to the drawings and text that "
                       "touch it within 12 pt (the ESC logo on the bottom edge); every box checked on a render",
            content_type="what the graphic is, labelled from the figure alone: decision_algorithm, "
                         "action_steps, threshold_scale, table_graphic, concept_diagram, infographic",
            caption="caption title sentence from the PDF text layer, figure number included",
            route_class="derived from content_type: decision_algorithm, action_steps, threshold_scale -> "
                        "flowchart-kept; table_graphic -> table-from-image; the rest -> illustration-noted. "
                        "acceptable_route_classes lists defensible alternatives (ambiguous)",
            flowchart_anchors="numeric values (thresholds, ranges, units) from the PDF text layer inside the "
                              "figure box, superscripts blanked; bare step numbers and gauge ticks excluded. "
                              "Figures whose labels are images (no text layer) were transcribed from renders"),
        figures=fig_full)
    return reference, figref, graded, hand


def cell(v):
    return "·" if v is None else str(v).replace("|", r"\|")


def preview(graded, hand):
    out = ["# Bản xem trước bảng gold (Opus) · ESC 2026 Heart Failure", "",
           "Tự sinh bởi `build_reference.py`. `·` = ô không chấm (ô gộp, hoặc có chỉ số trên). "
           "Dòng *in nghiêng* là dòng tiêu đề phụ trong bảng (chỉ chấm nhãn dòng).", ""]
    for t in graded + hand:
        cont = f" — nối tiếp `{t['continues']}`" if t.get("continues") else ""
        out += [f"## `{t['id']}` · tr. {t['source_page']}{cont}", "", f"**{t['label']}**", ""]
        hdr = ["(nhãn dòng)"] + [cell(h) for h in t["column_headers"][1:]]
        hdr[0] = cell(t["column_headers"][0]) if t["column_headers"] and t["column_headers"][0] else "(nhãn dòng)"
        out.append("| " + " | ".join(hdr) + " |")
        out.append("|" + "---|" * len(hdr))
        for r in t["rows"]:
            lab = f"*{r['label']}*" if r.get("sub") else r["label"]
            vals = [cell(v) for v in r["values"]] + ["·"] * (len(hdr) - 1 - len(r["values"]))
            out.append("| " + " | ".join([lab.replace("|", r"\|")] + vals) + " |")
        out.append("")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, type=Path)
    ap.add_argument("--out-dir", type=Path, default=HERE)
    a = ap.parse_args()
    reference, figref, graded, hand = build(a.source)
    for name, data in (("reference.json", reference), ("figures_reference.json", figref)):
        (a.out_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (a.out_dir / "tables_preview.md").write_text(preview(graded, hand) + "\n", encoding="utf-8")
    tabs = reference["tables"]
    heads = sum(1 for t in tabs for h in t["column_headers"] if h is not None)
    rows = sum(len(t["rows"]) for t in tabs)
    cells = sum(1 for t in tabs for r in t["rows"] for v in r["values"] if v is not None)
    n_anchor = sum(len(p["text_anchors"]) for p in reference["pages"])
    n_fl = sum(len(f.get("flowchart_anchors", [])) for f in figref["figures"])
    n_pairs = sum(1 for t in graded for r in t["rows"] if not r.get("sub"))
    print(f"pages={len(reference['pages'])} anchors={n_anchor} reading_order={len(reference['reading_order'])} "
          f"tables={len(tabs)} (graded segments={len(graded)}, graded rows={n_pairs}, hand={len(hand)}) "
          f"headers={heads} rows={rows} cells={cells} figures={len(figref['figures'])} flowchart_anchors={n_fl}")


if __name__ == "__main__":
    main()
