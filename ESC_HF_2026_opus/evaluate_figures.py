#!/usr/bin/env python3
"""Score a figure-extraction output root against figures_reference.json.

Per gold figure:
  detection   best Docling bbox on the same page (raw_manifest bbox_xyxy_original), IoU >= --iou
  crop        share of the gold box inside the padded crop (bbox_xyxy); >= --cover means nothing clipped
  route       FIGURE marker class in md/ (strict = route_class, lenient = acceptable_route_classes)
  caption     caption_key found in the FIGURE block
  anchors     flowchart_anchors found in the routed logic summary (only for gold flowcharts)
  table       cells of the linked reference.json table (table-from-image figures)
Plus: detections matching no gold figure, and whether any of them was kept as a flowchart or table.

Usage:
  python3 Gold/Testing_Parsing/evaluate_figures.py --root Output/Testing_Parsing [--report out.json]
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evaluate import contains, iou, read_chapter, score_tables  # noqa: E402

FIG_REF = HERE / "figures_reference.json"
PAGE_REF = HERE / "reference.json"
FIG_START = re.compile(r"^<!-- FIGURE:\s*(\S+)\s*\|\s*page:(\d+)\s*\|\s*class:([^\s|]+)")


FROM_FIG = re.compile(r"<!-- from_figure:\s*(\S+)\s*\|(.*?)-->")


def figure_blocks(md_path):
    """id -> (page, class, raw block text incl. comments).

    A table-from-image FIGURE block only points at the inline table; its caption
    sits in the table's `<!-- from_figure: <id> | caption: … -->` line, so that
    line is appended to the block text.
    """
    out, cur = {}, None
    if not md_path.is_file():
        return out
    lines = md_path.read_text(encoding="utf-8").splitlines()
    extra = {}
    for raw in lines:
        if m := FROM_FIG.search(raw):
            extra.setdefault(m[1], []).append(m[2])
    for raw in lines:
        line = raw.strip()
        if cur is None:
            if m := FIG_START.match(line):
                cur = [m[1], int(m[2]), m[3], []]
            continue
        if line == "<!-- /FIGURE -->":
            out[cur[0]] = (cur[1], cur[2], "\n".join(cur[3] + extra.get(cur[0], [])))
            cur = None
        else:
            cur[3].append(raw)
    return out


def coverage(gold, crop):
    ix = max(0, min(gold[2], crop[2]) - max(gold[0], crop[0]))
    iy = max(0, min(gold[3], crop[3]) - max(gold[1], crop[1]))
    area = (gold[2] - gold[0]) * (gold[3] - gold[1])
    return ix * iy / area if area else 0.0


def evaluate(root, iou_min, cover_min):
    figref = json.loads(FIG_REF.read_text(encoding="utf-8"))
    pageref = json.loads(PAGE_REF.read_text(encoding="utf-8"))
    pages = {p["source_page"]: p for p in pageref["pages"]}
    manifest = (json.loads((root / "figures" / "raw_manifest.json").read_text(encoding="utf-8"))
                if (root / "figures" / "raw_manifest.json").is_file() else {}).get("figures", {})
    stems = [p["stem"] for p in pageref["parts"]]
    blocks = {s: figure_blocks(root / "md" / f"{s}.md") for s in stems}
    chapters = {s: read_chapter(root / "md" / f"{s}.md") for s in stems}
    tables = {t["id"]: t for t in score_tables(pageref["tables"], pages, chapters)}

    matched, rows = set(), []
    for g in figref["figures"]:
        page = pages[g["source_page"]]
        stem, local = page["part"], page["part_page"]
        chap = int(stem.split("_")[0])
        cands = []
        for fid, m in manifest.items():
            if m.get("chapter") != chap or m.get("page") != local:
                continue
            det = m.get("bbox_xyxy_original") or m.get("bbox_xyxy")
            cands.append((iou(g["bbox_xyxy"], det), fid, m))
        best_iou, fid, m = max(cands, key=lambda c: c[0], default=(0.0, None, {}))
        detected = best_iou >= iou_min
        if detected:
            matched.add(fid)
        crop = m.get("bbox_xyxy") if m else None
        cover = coverage(g["bbox_xyxy"], crop) if crop else 0.0
        page_no, cls, text = blocks[stem].get(fid, (None, None, ""))
        strict = detected and cls == g["route_class"]
        lenient = detected and cls in g["acceptable_route_classes"]
        caption = None
        if g.get("caption_key"):
            caption = detected and contains(text, g["caption_key"])
        anchors = None
        if g.get("flowchart_anchors") and g["route_class"] == "flowchart-kept":
            hit = [a for a in g["flowchart_anchors"] if cls == "flowchart-kept" and contains(text, a)]
            anchors = dict(found=len(hit), total=len(g["flowchart_anchors"]),
                           missing=[a for a in g["flowchart_anchors"] if a not in hit])
        table = None
        if g.get("table_ref"):
            t = tables.get(g["table_ref"], {})
            cells = [c for c in t.get("checks", []) if c["kind"] == "cell"]
            table = dict(ref=g["table_ref"], observed_id=t.get("observed_id"),
                         cells_correct=sum(c["correct"] for c in cells), cells_total=len(cells),
                         wrong=[c for c in cells if not c["correct"]])
        rows.append(dict(id=g["id"], source_page=g["source_page"], observed_id=fid,
                         iou=round(best_iou, 4), detected=detected,
                         crop_coverage=round(cover, 4), crop_complete=detected and cover >= cover_min,
                         expected_class=g["route_class"], observed_class=cls,
                         route_strict=strict, route_lenient=lenient,
                         ambiguous=bool(g.get("ambiguous")), caption_found=caption,
                         anchors=anchors, table=table))

    extras = []
    for fid, m in sorted(manifest.items()):
        if fid in matched or m.get("duplicate_of"):
            continue
        stem = next((s for s in stems if int(s.split("_")[0]) == m.get("chapter")), None)
        cls = blocks.get(stem, {}).get(fid, (None, None, ""))[1]
        extras.append(dict(id=fid, chapter=m.get("chapter"), page=m.get("page"), observed_class=cls,
                           false_keep=cls in ("flowchart-kept", "table-from-image")))
    return dict(dataset=figref["dataset"], iou_threshold=iou_min, cover_threshold=cover_min,
                figures=rows, unmatched_detections=extras)


def summary(rep):
    f = rep["figures"]
    def n(key):
        vals = [r[key] for r in f if r[key] is not None]
        return f"{sum(bool(v) for v in vals)}/{len(vals)}"
    anchors = [r["anchors"] for r in f if r["anchors"]]
    cells = [r["table"] for r in f if r["table"]]
    a_found = sum(a["found"] for a in anchors); a_total = sum(a["total"] for a in anchors)
    c_ok = sum(c["cells_correct"] or 0 for c in cells); c_tot = sum(c["cells_total"] or 0 for c in cells)
    fk = sum(e["false_keep"] for e in rep["unmatched_detections"])
    return [
        ("Detected (IoU ≥ %.2f)" % rep["iou_threshold"], n("detected")),
        ("Crop contains whole figure (≥ %.0f%%)" % (rep["cover_threshold"] * 100), n("crop_complete")),
        ("Route class, strict", n("route_strict")),
        ("Route class, lenient (ambiguous accepted)", n("route_lenient")),
        ("Caption in FIGURE block", n("caption_found")),
        ("Flowchart anchors in logic summary", f"{a_found}/{a_total}"),
        ("Table-from-image cells", f"{c_ok}/{c_tot}"),
        ("Unmatched detections kept as flowchart/table", f"{fk}/{len(rep['unmatched_detections'])}"),
    ]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--source", type=Path, help="verify source PDF by SHA-256")
    ap.add_argument("--report", type=Path, help="write every check as JSON")
    ap.add_argument("--iou", type=float, default=0.5)
    ap.add_argument("--cover", type=float, default=0.98,
                    help="min share of the gold box inside the crop (0.98 tolerates rounding of measured boxes)")
    a = ap.parse_args()
    if a.source:
        want = json.loads(FIG_REF.read_text(encoding="utf-8"))["source"]["sha256"]
        got = hashlib.sha256(a.source.read_bytes()).hexdigest()
        if got != want:
            print(f"source SHA-256 mismatch: {got} != {want}", file=sys.stderr)
            return 1
    rep = evaluate(a.root, a.iou, a.cover)
    for label, score in summary(rep):
        print(f"{label:<48} {score:>7}")
    issues = [r for r in rep["figures"] if not (r["detected"] and r["crop_complete"] and r["route_strict"]
              and r["caption_found"] is not False
              and (not r["anchors"] or not r["anchors"]["missing"]))]
    if issues:
        print("\nDiscrepancies:")
        for r in issues:
            bits = []
            if not r["detected"]:
                bits.append(f"not detected (best IoU {r['iou']})")
            elif not r["crop_complete"]:
                bits.append(f"crop covers {r['crop_coverage']:.0%} of figure")
            if r["detected"] and not r["route_strict"]:
                bits.append(f"route {r['observed_class']} != {r['expected_class']}"
                            + (" (ambiguous)" if r["ambiguous"] else ""))
            if r["caption_found"] is False:
                bits.append("caption missing")
            if r["anchors"] and r["anchors"]["missing"]:
                bits.append("anchors missing: " + ", ".join(r["anchors"]["missing"]))
            print(f"  p{r['source_page']:<3} {r['id']:<28} {r['observed_id'] or '-':<12} " + "; ".join(bits))
    for e in rep["unmatched_detections"]:
        print(f"  extra detection {e['id']} (ch{e['chapter']} p{e['page']}) routed {e['observed_class']}"
              + ("  <-- kept as content" if e["false_keep"] else ""))
    if a.report:
        a.report.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
