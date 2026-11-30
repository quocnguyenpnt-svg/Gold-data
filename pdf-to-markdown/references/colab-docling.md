# Step 2 in depth: Docling on Google Colab

Read this when a Colab run fails, when tuning flags for a heavy book, or when
converting without `colab-cli`.

## Contents
- What `convert_docling_colab.py` automates
- Flags
- How Docling runs (slices, OOM recovery, table mode)
- Output markers and provenance
- Manual Colab fallback (without `colab-cli`)
- Operational notes

## What `convert_docling_colab.py` automates

1. Skips chapters whose local `md/` + `provenance/ch{NN}.json` are already
   complete (unless `--force`), then zips only the needed `pdf/*.pdf` with
   `convert_docling.py` and `docling_worker.py`.
2. Creates (or reuses via `--reuse-session`) a Colab session, installs
   `docling` and `pypdf` if missing, and uploads the bundle.
3. Runs `convert_docling.py` on Colab with `--timeout 0`.
4. Downloads `md/` and `provenance/` into `<book root>`, rewrites `book_root`
   in provenance JSONs to the local path, and stops the session (unless
   `--keep-session`) — including a `--reuse-session` session and one left
   behind by a failed run.

It also creates the remote work dir before uploading (the Jupyter contents
API cannot create parent folders → HTTP 500 otherwise), and points
`SSL_CERT_FILE` / `WEBSOCKET_CLIENT_CA_BUNDLE` at certifi when unset
(python.org Python on macOS has no root certificates, which surfaces as
`WebSocketConnectionClosedException` from `colab exec`).

The colab CLI is found via `--colab-bin`, `COLAB_BIN`, `PATH`, or the nearest
`.colab-cli-venv/bin/colab` above the book root, script, or cwd. Install with
`python3 -m venv .colab-cli-venv && .colab-cli-venv/bin/pip install google-colab-cli`.
Check sign-in without starting a VM: `.colab-cli-venv/bin/colab usage`.

## Flags

| flag | use |
|---|---|
| `--apply` | actually upload and convert (default is a plan-only dry run) |
| `--gpu T4` (or `L4`, `A100`, `none`) | Colab accelerator (default `T4`; `none` for CPU) |
| `--high-mem` | request a high-RAM VM for heavy books |
| `--chunk 4` (or `2`) | smaller slices for a figure-dense book or after OOM |
| `--only 17,18` | convert only these chapters |
| `--force` | reconvert even when local Markdown looks complete |
| `--keep-session` | keep the VM after download (back-to-back runs) |
| `--reuse-session` | reuse a running session (skips VM creation and `pip install`) |
| `--timeout 0` | `colab exec` silence timeout in seconds (`0` = unlimited, default) |
| `--colab-bin <path>` | explicit `colab` CLI path |

## How Docling runs (slices, OOM recovery, table mode)

Each Docling call runs in its own subprocess over an 8-page slice written to
`temp_pdf/`. Process exit is what actually frees Docling's native memory, so
one OOM cannot poison the chapters that follow.

**OOM handling is automatic.** When a slice fails — `std::bad_alloc`, a hard
abort, anything — `convert_docling.py` halves it and retries each half, down
to a single page. A single page that still fails is retried with **table
structure kept on** (explicit GC + backoff 2s → 5s → 10s, up to 3 attempts).
Only then is the page recorded as `<!-- page N: docling failed after retry -->`.
There is no silent path that converts a page without table structure.

Tables use **`TableFormerMode.ACCURATE`** with `do_cell_matching=True`, set
explicitly in `docling_worker.py`. There is no post-hoc camelot pass.

OCR is off for digital chapters: it is the biggest memory consumer and
digital PDFs do not need it. It is on only for chapters tagged `scan` in
`pdf/chapter_index.txt` (`is_scan_chapter()` in `docling_worker.py`; see
"Scanned chapters" in SKILL.md). Consequence for untagged chapters: pages
whose text is drawn as vector paths or scanned images
come out empty.

## Output markers and provenance

```markdown
<!-- TABLE_START: ch2_tbl1 | page:3 | status:unverified -->
| ... |
<!-- TABLE_END: ch2_tbl1 -->

<!-- FIGURE: ch2_fig3_0 | page:3 | class:pending -->
<!-- image -->
<!-- /FIGURE -->
```

Unified per-chapter provenance lands at `provenance/ch{NN}.json` (also copied
to `md/<stem>.prov.json`). Each element has Docling `bbox` plus `bbox_xyxy`
(top-left) for PyMuPDF; page sizes are the **CropBox**, the space Docling lays
bboxes out in and the box PyMuPDF renders.

## Manual Colab fallback (without `colab-cli`)

1. Upload `scripts/convert_docling.py`, `scripts/docling_worker.py`, and
   `<book root>/pdf/*.pdf` to `/content/docling_job/`.
2. In a Colab cell:
   ```bash
   !pip install -q docling pypdf
   !python3 -u /content/docling_job/scripts/convert_docling.py --root /content/docling_job/book --chunk 8
   ```
3. Zip and download **both** `md/` and `provenance/` into the local
   `<book root>/` so `pdf/`, `md/`, `provenance/` sit side by side.

## Operational notes

- Keep `--timeout 0` (the default): `colab-cli`'s 30s silence timeout fires
  while Docling loads models or parses dense pages.
- Let the wrapper stop sessions after each batch so idle GPUs do not burn
  Compute Units.
- Keep temp filenames short and ASCII (`c17_p1-8.pdf`).
