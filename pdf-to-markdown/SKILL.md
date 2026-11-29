---
name: pdf-to-markdown
description: Split one PDF textbook or long paper into per-chapter PDFs, convert each to Markdown with Docling on Google Colab (recovering from out-of-memory failures by splitting into smaller pieces), audit the result, and add page markers for citation. Use when adding a new book or long PDF to the knowledge base, or when the user asks to split a PDF by chapter, convert a PDF/textbook to Markdown, mentions Docling, or hits OOM / std::bad_alloc during PDF conversion. Scanned chapters are supported when tagged `scan` in chapter_index.txt (rasterize, then Docling OCR). Not for a short PDF the user only wants read, summarized or quoted — read it directly instead.
---

# Processing one PDF into Markdown

Turns a single large PDF into one clean Markdown file per chapter, ready for
LLM-wiki ingest: split → convert (Colab) → audit → page markers → table
gate and repair (PaddleOCR-VL, local) → `md_validated/`.

## Ask the user before

Get an explicit yes in this conversation before each of these; a yes for one
book or one run does not carry over to the next:

- **Reconverting with `--force` a chapter that already has page markers or
  routed figures** — overwrites existing `md/` and `provenance/`, which drops
  that work.
- **`--strip --apply`** on page markers for a whole book.
- **Any `--apply` from [references/old-patterns.md](references/old-patterns.md).**

The user has pre-authorized uploading to Colab: run
`convert_docling_colab.py --apply` without asking, including the stop-rule
reconverts of `BAD`/`STALE` chapters that have no page markers or figure
routing yet. Still run the plan (no `--apply`) first and show it (chapters,
sizes, GPU) in your message, then go straight on to `--apply`.

Dry runs, `audit_md.py`, and `split_chapters.py` into a new, empty book root
need no confirmation.

## Folder layout

```
<book root>/                 # e.g. Output/<Book>/
  pdf/          one PDF per chapter (step 1 output; read-only afterwards)
  md/           one Markdown file per chapter (step 2) + conversion_log.txt
  provenance/   ch{NN}.json: tables + pictures with bboxes (step 2), used by figure-extraction
  temp_pdf/     transient slices used to survive OOM (auto-cleaned)
  tables/       crops + raw PaddleOCR output for repaired tables (step 5, cached)
  md_validated/ Validated Source: md/ with failed tables repaired (step 5)
  table_validation.json / .md   per-table decision and scores (step 5)
```

The original source PDF stays where it is and is never modified. Quote paths:
book titles usually contain spaces.

## Environment

- **Local macOS (steps 1, 3, 4)**: Python 3 with `pypdf`, `pymupdf`,
  `pillow`. Docling is **not** installed locally.
- **PaddleOCR-VL (step 5 only)**: the sibling folder `paddleocr-local/`
  (MLX 4-bit model, own `.venv`, Apple Silicon). Found via `--paddle-root`,
  `PADDLEOCR_LOCAL`, or `../paddleocr-local` next to this skill. If its venv
  was moved, `mlx_vlm` stops importing: its editable-install paths still point
  at the old folder.
- **Google Colab (step 2 only)**: driven from macOS by `colab-cli`, installed
  in `.colab-cli-venv/` at the repo root and found automatically. Docling is
  installed on the VM by the wrapper.

## Scripts

All paths are relative to this skill folder. **Run** scripts; don't read them
unless a run fails in a way the output does not explain.

| Script | Role |
|---|---|
| `scripts/split_chapters.py` | step 1 — cut the PDF at its bookmarks |
| `scripts/convert_docling_colab.py` | step 2 — plan, then (`--apply`) run Docling on Colab |
| `scripts/audit_md.py` | step 3 — quality gate; exit 0 required |
| `scripts/add_page_markers.py` | step 4 — `<!-- page N | printed P -->` markers |
| `scripts/table_gate.py` | step 5 — table quality gate against the PDF text layer (report only) |
| `scripts/repair_tables.py` | step 5 — crop failed tables, PaddleOCR-VL, cross-check, write `md_validated/` |
| `scripts/repair_provenance_pagesize.py` | repair provenance from books converted before 2026-07-31 — see [references/old-patterns.md](references/old-patterns.md) |
| `scripts/convert_docling.py`, `scripts/docling_worker.py` | run **on Colab** by the wrapper; never run locally |
| `scripts/legacy/*` | repairs for older outputs — see [references/old-patterns.md](references/old-patterns.md) |

## Progress checklist

```
- [ ] Step 1: split the PDF into chapter PDFs (dry run first)
- [ ] Step 2: plan the Colab run, show it, then --apply (no confirmation needed)
- [ ] Step 3: audit; rerun any BAD/STALE chapter until the audit passes
- [ ] Step 4: add page markers (again after any re-convert)
- [ ] Step 5: table gate + repair; review every needs_review table
```

## Step 1 — cut the PDF into chapters

Chapter boundaries come from the PDF's own bookmarks. Dry-run first and read
the plan before writing hundreds of files:

```bash
python scripts/split_chapters.py "Book.pdf" --out-root "Output/Book Name" --dry-run
python scripts/split_chapters.py "Book.pdf" --out-root "Output/Book Name"
```

Auto-detection tries `Chapter N Title` and bare `N Title` bookmarks at each
outline depth and keeps whichever yields the most chapters. Front matter
becomes `00_Front_Matter.pdf`, trailing index/appendix material becomes
`99_Back_Matter.pdf`, and `pdf/chapter_index.txt` records every page range.
`99_Back_Matter` uses internal chapter id `9999`; select it with `--only 9999`
or `--only Back_Matter` (numeric `--only 99` is the real chapter 99).

When the plan looks wrong:

```bash
--pattern bare --depth 1        # force one interpretation
--extra-split '877=39_Appendix General Review Questions and Answers'   # cut at 1-based page, name the tail
```

If the PDF has no bookmarks at all, the script says so — fall back to manual
page ranges rather than guessing.

## Step 2 — convert to Markdown with Docling (on Google Colab)

The wrapper only plans by default; `--apply` uploads. Run both back to back:

```bash
python3 scripts/convert_docling_colab.py --root "Output/Book Name"                  # plan
python3 scripts/convert_docling_colab.py --root "Output/Book Name" --gpu T4 --apply
```

It skips chapters already complete locally, runs Docling in 8-page
subprocess slices (halving down to one page on OOM), downloads `md/` +
`provenance/`, and stops the Colab session. A whole book takes hours: start
the `--apply` run with the Bash tool's `run_in_background`, not a foreground
shell that times out.

OCR is off for digital chapters, so text drawn as vector paths comes out
empty (`audit_md.py` shows it as `THIN`). Flags, OOM details, marker format,
manual Colab fallback: [references/colab-docling.md](references/colab-docling.md).

### Scanned chapters (OCR)

The worker turns Docling OCR on only for a chapter whose line in
`pdf/chapter_index.txt` contains `scan`; the wrapper uploads the index with
the PDFs. Scans whose content sits in annotations (e.g. `Stamp`) or that have
no embedded page image must be rasterized first so OCR sees the pixels:

```python
import pymupdf
src = pymupdf.open("Source.pdf"); out = pymupdf.open()
for i in range(first - 1, last):            # 1-based source pages
    p = src[i]; pix = p.get_pixmap(dpi=300, annots=True)
    page = out.new_page(width=p.rect.width, height=p.rect.height)
    page.insert_image(page.rect, stream=pix.tobytes("png"))
out.save("<book root>/pdf/05_Scan.pdf", deflate=True)
```

Keep the unrendered slice in `<book root>/originals/`, then tag the chapter:

```
05_Scan.pdf	pages 24-26	(scan: rasterized 300 dpi + Docling OCR; source: Source.pdf)
```

and convert it like any chapter (`--only 5`). OCR output still has character
errors (digits, `o`/`a`), so table cells from scanned pages need a manual
check before LLM-wiki. Page markers do not work on these chapters (next
step).

## Step 3 — audit before trusting the output (local)

```bash
python3 scripts/audit_md.py --root "Output/Book Name"
```

| verdict | meaning | action |
|---|---|---|
| `ok` | complete, no failure markers, provenance present | done |
| `THIN` | under 1.5 KB of text per page | spot-check; image-heavy chapters can be legitimately thin |
| `STALE` | no `provenance/chNN.json`, or provenance has elements but the `.md` has no FIGURE/TABLE markers | `convert_docling_colab.py --only <nums> --force --apply` |
| `BAD` | failure or text-fallback markers present | `convert_docling_colab.py --only <n> --chunk 2 --force --apply` |
| `MISSING` | no Markdown for a chapter PDF | rerun that chapter on Colab |

`STALE` is the defect text alone cannot show: the chapter reads fine but is
invisible to figure-extraction. A chapter with provenance and zero elements
is genuinely figure-free and stays `ok`.

Exit code is 0 only when every chapter is `ok`. Loop steps 2 and 3 until it
is — do not hand `BAD` or `STALE` Markdown to figure-extraction or LLM-wiki.

**Stop rule.** Reconverts run without asking (see top), but each one is a new
Colab upload, so give one chapter at most two reconverts (the second with `--chunk 2`, and
`--high-mem` if the log shows OOM). If it is still `BAD`/`STALE`, stop: report
the chapter, its audit line and the failing pages from `md/conversion_log.txt`
to the user rather than trying again. A `THIN` chapter is a spot-check, not a
reconvert — if its pages are vector text, more Docling runs will not help;
if they are scanned, tag the chapter `scan` (see Step 2) instead.

## Step 4 — page markers for body text (local)

Docling records pages only on FIGURE/TABLE markers. `add_page_markers.py`
finds each Markdown block in the chapter PDF's text and inserts a marker
wherever the page changes:

```markdown
<!-- page 12 | printed 2376 -->
```

`12` is the page inside the chapter PDF (same numbering as `page:N`).
`printed` is the number in the running header or footer, written only when
most pages agree on one offset; online-only `.eN` pages keep their own label
(`1037.e1`).

```bash
python3 scripts/add_page_markers.py --root "Output/Book Name" --only 59,60          # dry-run report
python3 scripts/add_page_markers.py --root "Output/Book Name" --only 59,60 --apply
python3 scripts/add_page_markers.py --root "Output/Book Name" --only 59 --strip --apply  # remove
```

- The report shows per chapter the share of blocks matched (typically
  95–100%), how many FIGURE/TABLE markers agree, and the printed range.
  `LOW MATCH` (under 60%) exits 1: do not cite pages from that chapter.
  A rasterized `scan` chapter has no text layer, so it always reports 0%:
  skip `--apply` for it and cite its tables and figures by their `page:N`.
- Idempotent; it only adds marker lines, so `--strip` restores the exact
  unmarked text.
- Re-converting on Colab drops the markers. Rerun this step afterwards.

## Step 5 — table quality gate and repair (local, PaddleOCR-VL)

Docling's tables can read fine and still be wrong: a row boundary through a
sentence, a bbox that stops before the last rows, `© ESC 2024` glued into a
cell. Step 5 checks every table against the PDF text layer and re-reads the
failures with PaddleOCR-VL:

```
Docling table ─ table_gate.py ─ PASS ──────────────────────────────┐
                    └ FAIL / NO_TEXT → PyMuPDF crop → PaddleOCR-VL  │
                                     → cross-check vs PDF text ─────┴→ md_validated/
```

```bash
python3 scripts/table_gate.py --root "Output/Book Name"                 # gate report only
python3 scripts/repair_tables.py --root "Output/Book Name" --dry-run    # gate + plan
python3 scripts/repair_tables.py --root "Output/Book Name"              # crop, OCR, write
```

Local and non-destructive, so no confirmation is needed: `md/` is never
modified, and `md_validated/` is rebuilt from it each run (with `--only`,
other chapters' validated files and report rows are kept). Paddle output is
cached per crop; `--force-ocr` redoes it. About 5–30 s per table on an M3.

**Gate checks** (per table, against the words PyMuPDF finds in the bbox):
token recall ≥ 0.97, no word absent from the PDF, every number present, every
standalone short cell (`I`, `IIa`, `B`, values) present as a cell, each run
of values on the same row as the PDF line level with it on its left (catches
values shifted onto a neighbouring row), no row carrying values with an empty
text cell, no cell holding two PDF rows (lines that open a row — another
text column opens an item at the same height — matched as whole lines inside
one cell: "Age Race …", "High Low"), no run of 5 words repeated inside a
cell, no symbols stored as other glyphs (`$90` for `≥90`, `þ` for `+`, `¼`
for `=`), no row boundary inside a sentence, no page furniture, and no table rows continuing
below the bbox (the crop is then extended over them).

**Cross-check**: Paddle's misread words are snapped to the PDF's spelling
when a close match is missing from the table (`dozazosin → doxazosin`, logged
as `snapped`); a word with no counterpart is treated as invented and blocks
`paddle_verified`, and so do rows of unequal width (Paddle dropping the empty
top-left header cell shifts every header). Unverified Paddle output never
replaces Docling.

**Glyph-encoded symbols**: some fonts store `≥` as `$` in the text layer, so
Docling and the text layer agree on the wrong symbol. The run learns a
book-wide mapping from Paddle, which reads the pixels: each Docling `$90`
next to Paddle's `≥90` is a vote; a mapping needs ≥2 votes and 70% agreement
and is printed as `== Glyph-encoded symbols`. It is applied to every kept
Docling table and to the text layer before scoring. Not covered: `µ` drawn as
`m` (`mmol/l` for `µmol/l`) — no way to tell from text alone. Marker status in `md_validated/`:

| status | meaning |
|---|---|
| `docling_ok` | gate passed, Docling kept |
| `docling_cleaned` | only page furniture was wrong; removed |
| `docling_glyphfixed` | only glyph-encoded symbols were wrong; fixed with the mapping learned from Paddle |
| `paddle_verified` | Paddle's table replaced Docling's and passes every check (`source:paddleocr-vl`) |
| `paddle_crosschecked` | scan page without text layer; Paddle agrees with Docling OCR |
| `needs_review` | neither passes; Docling's table is kept — see `table_validation.md` |

Exit code 1 while any table is `needs_review`. Do not fix those by hand
inside this skill: list them for the user with the crop path
(`tables/<id>.png`) and the reasons from `table_validation.md`. Common
legitimate causes: annotations in the PDF margin overlapping the bbox, two
side-by-side tables merged into one, a table of contents.

Rerun step 5 after any re-convert or page-marker change (it derives from
`md/`). Page furniture beyond `©…`: `--noise '<regex>'` (repeatable).

## Next steps

- **Figures**: crop + classify + route is the separate
  [figure-extraction](../figure-extraction/SKILL.md) skill. Captions survive
  here as text with `<!-- FIGURE -->` placeholders.
- **LLM-wiki**: the chapter Markdown is a *source*, not a wiki page. Hand the
  audited, page-marked, table-validated `md_validated/` to LLM-wiki's ingest step with the book's
  edition and year, so facts can be cited as `(Book 13e, ch.17, p.NNN)`.
  Chapter numbers in filenames and the page markers are what make those
  citations checkable, so don't rename the files.

## References

- [references/colab-docling.md](references/colab-docling.md) — wrapper internals, flags, OOM recovery, marker format, manual fallback
- [references/old-patterns.md](references/old-patterns.md) — repairing books converted by older versions
