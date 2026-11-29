#!/usr/bin/env python3
"""Convert one page range of a PDF with Docling, in its own process.

Emits:
  <out.md>                markdown with TABLE_* and FIGURE markers
  <out.md>.prov.json      slice provenance (unified elements schema)

Usage:
  docling_worker.py <src.pdf> <start_0based> <end_exclusive> <temp.pdf> <out.md> \
      [tables:0|1] [chapter_num] [tbl_offset] [pic_offset]
"""
from __future__ import annotations

import gc
import json
import re
import sys
from pathlib import Path

from pypdf import PdfReader, PdfWriter

IMAGE_PH = "<!-- image -->"


def _bbox_dict(bb) -> dict:
    return {
        "l": float(bb.l),
        "t": float(bb.t),
        "r": float(bb.r),
        "b": float(bb.b),
        "coord_origin": str(getattr(bb.coord_origin, "value", bb.coord_origin)),
    }


def _bbox_xyxy(bbox: dict, page_height: float) -> list[float]:
    """Docling BOTTOMLEFT {l,t,r,b} -> top-left [x0,y0,x1,y1] for PyMuPDF.

    `page_height` must be the CropBox height (see _page_size). Flipping
    against the MediaBox instead pushes every box down by the CropBox offset,
    which silently clips the top of every figure crop downstream.
    """
    l, t, r, b = bbox["l"], bbox["t"], bbox["r"], bbox["b"]
    origin = (bbox.get("coord_origin") or "BOTTOMLEFT").upper()
    if "BOTTOM" in origin:
        y0 = page_height - max(t, b)
        y1 = page_height - min(t, b)
        return [float(l), float(y0), float(r), float(y1)]
    return [float(min(l, r)), float(min(t, b)), float(max(l, r)), float(max(t, b))]


def _page_size(reader: PdfReader, page_in_slice_1based: int) -> tuple[float, float]:
    """CropBox size — the space Docling actually lays its bboxes out in.

    PyMuPDF renders the CropBox too, so this is what downstream crops clip
    against. Elias 2022 has a CropBox inset 24.09pt on every side; reporting
    the MediaBox there cost 48.2pt of vertical drift in every figure.
    """
    idx = max(0, page_in_slice_1based - 1)
    if idx >= len(reader.pages):
        idx = 0
    page = reader.pages[idx]
    box = getattr(page, "cropbox", None) or page.mediabox
    return float(box.width), float(box.height)


def _table_markdown(table, doc) -> str:
    try:
        return (table.export_to_markdown(doc=doc) or "").strip()
    except TypeError:
        return (table.export_to_markdown() or "").strip()


def _caption_for(table, doc) -> str:
    try:
        text = (table.caption_text(doc=doc) or "").strip()
        if text:
            return text
    except Exception:
        pass
    return ""


def _dims(table) -> tuple[int, int]:
    data = getattr(table, "data", None)
    if data is None:
        return 0, 0
    rows = getattr(data, "num_rows", None) or 0
    cols = getattr(data, "num_cols", None) or 0
    if not cols and getattr(data, "grid", None):
        grid = data.grid
        rows = len(grid)
        cols = len(grid[0]) if grid else 0
    return int(rows or 0), int(cols or 0)


def wrap_tables(
    md: str, doc, chapter: int, start: int, tbl_offset: int, slice_reader: PdfReader
) -> tuple[str, list[dict]]:
    meta: list[dict] = []
    out = md
    replacements: list[tuple[int, int, str]] = []
    search_from = 0
    for i, table in enumerate(doc.tables or []):
        tid = f"ch{chapter}_tbl{tbl_offset + i + 1}"
        tmd = _table_markdown(table, doc)
        page_in_slice = int(table.prov[0].page_no) if table.prov else 1
        bbox = _bbox_dict(table.prov[0].bbox) if table.prov else None
        page_in_chapter = start + page_in_slice
        pw, ph = _page_size(slice_reader, page_in_slice)
        nrows, ncols = _dims(table)
        entry = {
            "element_type": "table",
            "id": tid,
            "chapter": chapter,
            "page": page_in_chapter,
            "index": tbl_offset + i,
            "bbox": bbox,
            "bbox_xyxy": _bbox_xyxy(bbox, ph) if bbox else None,
            "page_width": pw,
            "page_height": ph,
            "caption": _caption_for(table, doc),
            "n_rows": nrows,
            "n_cols": ncols,
            "status": "from_docling",
            "page_in_chapter": page_in_chapter,
            "page_in_slice": page_in_slice,
        }
        meta.append(entry)
        if not tmd:
            continue
        idx = out.find(tmd, search_from)
        if idx < 0:
            first_line = tmd.splitlines()[0].strip()
            idx = out.find(first_line, search_from)
            if idx < 0:
                continue
            end = idx
            block = []
            for line in out[idx:].splitlines(keepends=True):
                if line.strip().startswith("|"):
                    block.append(line)
                    end += len(line)
                elif block:
                    break
                else:
                    break
            tmd_found = "".join(block).rstrip("\n")
            if not tmd_found:
                continue
        else:
            tmd_found = tmd
            end = idx + len(tmd_found)

        wrapped = (
            f"<!-- TABLE_START: {tid} | page:{page_in_chapter} | status:unverified -->\n"
            f"{tmd_found}\n"
            f"<!-- TABLE_END: {tid} -->"
        )
        replacements.append((idx, end, wrapped))
        search_from = end

    offset = 0
    for idx, end, wrapped in replacements:
        a, b = idx + offset, end + offset
        out = out[:a] + wrapped + out[b:]
        offset += len(wrapped) - (end - idx)
    return out, meta


def wrap_figures(
    md: str, doc, chapter: int, start: int, pic_offset: int, slice_reader: PdfReader
) -> tuple[str, list[dict]]:
    """Wrap each <!-- image --> with FIGURE markers, in document order."""
    pics_meta: list[dict] = []
    pictures = list(getattr(doc, "pictures", None) or [])
    parts: list[str] = []
    rest = md
    fig_i = 0
    while True:
        idx = rest.find(IMAGE_PH)
        if idx < 0:
            parts.append(rest)
            break
        parts.append(rest[:idx])
        page_in_slice = 1
        bbox = None
        if fig_i < len(pictures) and pictures[fig_i].prov:
            page_in_slice = int(pictures[fig_i].prov[0].page_no)
            bbox = _bbox_dict(pictures[fig_i].prov[0].bbox)
        page_in_chapter = start + page_in_slice
        index_in_chapter = pic_offset + fig_i
        fid = f"ch{chapter}_fig{page_in_chapter}_{index_in_chapter}"
        pw, ph = _page_size(slice_reader, page_in_slice)
        entry = {
            "element_type": "picture",
            "id": fid,
            "chapter": chapter,
            "page": page_in_chapter,
            "index": index_in_chapter,
            "bbox": bbox,
            "bbox_xyxy": _bbox_xyxy(bbox, ph) if bbox else None,
            "page_width": pw,
            "page_height": ph,
            "class": "pending",
            "page_in_chapter": page_in_chapter,
            "page_in_slice": page_in_slice,
            "index_in_chapter": index_in_chapter,
        }
        pics_meta.append(entry)
        wrapped = (
            f"<!-- FIGURE: {fid} | page:{page_in_chapter} | class:pending -->\n"
            f"{IMAGE_PH}\n"
            f"<!-- /FIGURE -->"
        )
        parts.append(wrapped)
        rest = rest[idx + len(IMAGE_PH) :]
        fig_i += 1

    # Pictures Docling found but no <!-- image --> left — still record provenance
    while fig_i < len(pictures):
        page_in_slice = int(pictures[fig_i].prov[0].page_no) if pictures[fig_i].prov else 1
        bbox = _bbox_dict(pictures[fig_i].prov[0].bbox) if pictures[fig_i].prov else None
        page_in_chapter = start + page_in_slice
        index_in_chapter = pic_offset + fig_i
        pw, ph = _page_size(slice_reader, page_in_slice)
        pics_meta.append(
            {
                "element_type": "picture",
                "id": f"ch{chapter}_fig{page_in_chapter}_{index_in_chapter}",
                "chapter": chapter,
                "page": page_in_chapter,
                "index": index_in_chapter,
                "bbox": bbox,
                "bbox_xyxy": _bbox_xyxy(bbox, ph) if bbox else None,
                "page_width": pw,
                "page_height": ph,
                "class": "pending",
                "page_in_chapter": page_in_chapter,
                "page_in_slice": page_in_slice,
                "index_in_chapter": index_in_chapter,
                "unmarked_in_md": True,
            }
        )
        fig_i += 1

    return "".join(parts), pics_meta


def is_scan_chapter(src: Path) -> bool:
    """True when pdf/chapter_index.txt tags this chapter PDF as a scan.

    OCR is the biggest memory consumer, so it stays off for digital chapters
    and is enabled only for lines like "05_Scan.pdf<TAB>pages 24-26<TAB>(scan: ...)".
    """
    index = src.parent / "chapter_index.txt"
    if not index.is_file():
        return False
    for line in index.read_text(encoding="utf-8").splitlines():
        parts = line.split(None, 1)
        if parts and parts[0] == src.name and "scan" in line.lower():
            return True
    return False


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if len(sys.argv) < 6 or len(sys.argv) > 10:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(sys.argv[1])
    start = int(sys.argv[2])
    end = int(sys.argv[3])
    temp_pdf = Path(sys.argv[4])
    out_md = Path(sys.argv[5])
    tables = True
    chapter = 0
    tbl_offset = 0
    pic_offset = 0
    if len(sys.argv) >= 7:
        tables = sys.argv[6] != "0"
    if len(sys.argv) >= 8:
        chapter = int(sys.argv[7])
    if len(sys.argv) >= 9:
        tbl_offset = int(sys.argv[8])
    if len(sys.argv) >= 10:
        pic_offset = int(sys.argv[9])

    if chapter <= 0:
        m = re.match(r"^(\d+)", src.stem)
        chapter = int(m.group(1)) if m else 0

    reader = PdfReader(str(src))
    n = len(reader.pages)
    start, end = max(0, start), min(end, n)
    if end <= start:
        out_md.write_text(
            f"<!-- pages {start + 1}-{end}: out of range -->\n", encoding="utf-8"
        )
        return 1

    writer = PdfWriter()
    for i in range(start, end):
        writer.add_page(reader.pages[i])
    temp_pdf.parent.mkdir(parents=True, exist_ok=True)
    with temp_pdf.open("wb") as f:
        writer.write(f)

    span = f"{start + 1}-{end}"
    prov_path = Path(str(out_md) + ".prov.json")
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            PdfPipelineOptions,
            TableFormerMode,
            TableStructureOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption

        opts = PdfPipelineOptions()
        opts.do_ocr = is_scan_chapter(src)
        opts.do_table_structure = tables
        if tables:
            opts.table_structure_options = TableStructureOptions(
                mode=TableFormerMode.ACCURATE,
                do_cell_matching=True,
            )
        opts.generate_page_images = False
        opts.generate_picture_images = False
        converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
        )
        doc = converter.convert(str(temp_pdf)).document
        slice_reader = PdfReader(str(temp_pdf))
        md = (doc.export_to_markdown() or "").strip()
        table_meta: list[dict] = []
        pic_meta: list[dict] = []
        # chapter 0 is valid front matter (00_*.pdf); only skip when stem has no leading digits
        known_chapter = bool(re.match(r"^\d+", src.stem))
        if md and known_chapter:
            if tables:
                md, table_meta = wrap_tables(
                    md, doc, chapter, start, tbl_offset, slice_reader
                )
            md, pic_meta = wrap_figures(
                md, doc, chapter, start, pic_offset, slice_reader
            )

        elements = table_meta + pic_meta
        # Stable reading order: by page then type (table before picture on same page
        # is not guaranteed; keep emission order from wrapping instead.
        prov = {
            "chapter": chapter,
            "source_pdf": src.name,
            "slice": {"start_0based": start, "end_exclusive": end},
            "elements": elements,
            "tables": table_meta,
            "pictures": pic_meta,
        }
        prov_path.write_text(json.dumps(prov, indent=2), encoding="utf-8")

        if md:
            out_md.write_text(md + "\n", encoding="utf-8")
            print(
                f"OK pages {span} ({len(md)} chars, tables={len(table_meta)}, "
                f"pics={len(pic_meta)})",
                flush=True,
            )
        else:
            out_md.write_text(
                f"<!-- pages {span}: no extractable content -->\n", encoding="utf-8"
            )
            print(f"OK pages {span} (empty)", flush=True)
        return 0
    except Exception as e:
        err = str(e).encode("ascii", "replace").decode("ascii")[:300]
        out_md.write_text(
            f"<!-- pages {span}: docling failed ({type(e).__name__}: {err}) -->\n",
            encoding="utf-8",
        )
        print(f"FAIL pages {span}: {type(e).__name__}: {err}", flush=True)
        return 1
    finally:
        try:
            temp_pdf.unlink(missing_ok=True)
        except Exception:
            pass
        gc.collect()


if __name__ == "__main__":
    raise SystemExit(main())
