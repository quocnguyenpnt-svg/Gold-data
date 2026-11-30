# Old patterns: repairing outputs from earlier versions

Read this only when an existing book was converted by an older version of the
pipeline. New conversions need none of it. Each `--apply` needs the user's yes.

## MediaBox page sizes (books converted before 2026-07-31)

Provenance `page_width`/`page_height` and the `bbox_xyxy` flip used to come
from the MediaBox. Where the CropBox is offset, every `bbox_xyxy` was pushed
down (48.2pt on one book, 22.7pt on another), clipping the top text line off
every figure crop. Padding hid it well enough that audits stayed green.

The raw Docling `bbox` was always correct, so repair in place instead of
re-running Docling:

```bash
python3 scripts/repair_provenance_pagesize.py --root "Output/Book Name"          # dry-run
python3 scripts/repair_provenance_pagesize.py --root "Output/Book Name" --apply
```

figure-extraction's `extract_images.py` warns per chapter when provenance page
height and the real page disagree by more than 1pt.

## Back Matter chapter id 99 → 9999

Before the collision fix, Back Matter table ids started with `ch99_` and there
was no `provenance/ch9999.json`, so it could overwrite a real chapter 99.
Repair locally without Docling:

```bash
python3 scripts/legacy/migrate_back_matter_id.py --root "Output/Book Name"          # dry-run
python3 scripts/legacy/migrate_back_matter_id.py --root "Output/Book Name" --apply
```

It backs up Back Matter Markdown/provenance and never edits real chapter 99.

## STALE chapters from an older schema

A chapter converted before unified provenance reads fine as text but has no
`provenance/chNN.json` (or no FIGURE/TABLE markers), making it invisible to
figure-extraction. Two chapters of one book went through a full figure run
like that. `audit_md.py` reports them as `STALE`; reconvert with
`--only <n> --force --apply`.
