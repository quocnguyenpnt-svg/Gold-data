#!/usr/bin/env python3
"""Score the sampled gold checks against a pdf-to-markdown output root."""

import argparse
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import unicodedata

REFERENCE = Path(__file__).with_name("reference.json")
PAGE = re.compile(r"^<!-- page (\d+)(?: \| printed (.+?))? -->$")
TABLE = re.compile(r"^<!-- TABLE_START:\s*(\S+)\s*\|\s*page:(\d+)\b")
TABLE_END = re.compile(r"^<!-- TABLE_END:\s*(\S+)\s*-->$")
FIGURE = re.compile(r"^<!-- FIGURE:\s*(\S+)\s*\|\s*page:(\d+)\s*\|\s*class:([^\s|]+)")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
INDEX = re.compile(r"^(?P<stem>.+)\.pdf\s+pages\s+(?P<first>\d+)\s*-\s*(?P<last>\d+)\b")
TRANSLATION = str.maketrans({"−": "-", "–": "-", "—": "-", "‑": "-", "·": "."})


def tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?<=\w)[-‐]\s*\n\s*(?=\w)", "", text)
    return " ".join(re.findall(r"\w+|[<>≥≤=±]", text))


def contains(haystack, needle):
    return f" {tokens(needle)} " in f" {tokens(haystack)} "


def compact_cell(text):
    text = unicodedata.normalize("NFKC", text).translate(TRANSLATION).casefold()
    text = re.sub(r"\[\^.*?\]|<sup>.*?</sup>", "", text)
    return re.sub(r"[\s*_`†‡§]", "", text).strip(".")


def cell_matches(observed, expected):
    return compact_cell(observed) == compact_cell(expected)


@dataclass
class Section:
    page: int | None
    lines: list[str] = field(default_factory=list)

    @property
    def text(self):
        return COMMENT.sub("", "\n".join(self.lines))


@dataclass
class TableBlock:
    id: str
    page: int
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class Chapter:
    present: bool
    sections: list[Section] = field(default_factory=list)
    printed: dict[int, set[str]] = field(default_factory=dict)
    tables: list[TableBlock] = field(default_factory=list)
    routes: dict[str, tuple[int, str]] = field(default_factory=dict)


def markdown_cells(line):
    if not line.startswith("|") or not line.endswith("|"):
        return None
    cells = [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", line[1:-1])]
    if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
        return None
    return cells


def read_chapter(path):
    chapter = Chapter(path.is_file())
    if not chapter.present:
        return chapter

    body = Section(None)
    chapter.sections.append(body)
    region = None
    table = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if region is not None:
            if table is not None and (end := TABLE_END.match(line)) and end[1] == table.id:
                chapter.tables.append(table)
                region = table = None
            elif table is None and line == "<!-- /FIGURE -->":
                region = None
            else:
                region.lines.append(raw)
                if table is not None and (cells := markdown_cells(line)):
                    table.rows.append(cells)
            continue
        if mark := PAGE.match(line):
            page = int(mark[1])
            if mark[2]:
                chapter.printed.setdefault(page, set()).add(mark[2])
            body = Section(page)
            chapter.sections.append(body)
        elif mark := TABLE.match(line):
            table = TableBlock(mark[1], int(mark[2]))
            region = Section(table.page)
            chapter.sections.append(region)
        elif mark := FIGURE.match(line):
            page = int(mark[2])
            chapter.routes[mark[1]] = (page, mark[3])
            region = Section(page)
            chapter.sections.append(region)
        else:
            if chapter.sections[-1] is not body:
                body = Section(body.page)
                chapter.sections.append(body)
            body.lines.append(raw)
    return chapter


def score_text(chapter, page):
    source_page = page["source_page"]
    local_page = page["part_page"]
    for anchor in page["text_anchors"]:
        hits = {section.page for section in chapter.sections if contains(section.text, anchor)}
        if local_page in hits:
            status = "correct"
        elif None in hits:
            status = "unattributed"
        elif hits:
            status = "other_page"
        else:
            status = "missing"
        yield dict(source_page=source_page, anchor=anchor, status=status,
                   observed_part_pages=sorted(hit for hit in hits if hit is not None))


def score_order(check, chapter, local_page, source_type):
    # Scan body may be between explicitly paged table blocks without a page marker.
    scope = "part_order" if source_type == "stamp_scan" else "tagged_page"
    if scope == "tagged_page":
        sections = [section for section in chapter.sections if section.page == local_page]
    else:
        sections = chapter.sections
    text = " " + tokens("\n".join(section.text for section in sections)) + " "
    cursor = 0
    for anchor in check["anchors"]:
        phrase = " " + tokens(anchor) + " "
        index = text.find(phrase, cursor)
        if index == -1:
            status = "out_of_order" if phrase in text else "missing_anchor"
            return dict(id=check["id"], scope=scope, status=status, anchor=anchor)
        cursor = index + len(phrase) - 1
    return dict(id=check["id"], scope=scope, status="correct")


def row_label_matches(row, label):
    # Class II is a complete label, distinct from Class IIa and Class IIb.
    if label.startswith("Class "):
        return tokens(row[0]) == tokens(label)
    return contains(row[0], label)


def score_tables(reference, pages, chapters):
    used = set()
    for expected in reference:
        page = pages[expected["source_page"]]
        chapter = chapters[page["part"]]
        local_page = page["part_page"]
        headers = expected["column_headers"]

        def matched_headers(block):
            header = block.rows[0] if block.rows else []
            return sum(i < len(header) and contains(header[i], value)
                       for i, value in enumerate(headers) if value is not None)

        def matched_rows(block):
            return sum(any(row_label_matches(row, target["label"]) for row in block.rows)
                       for target in expected["rows"])

        candidates = [block for block in chapter.tables
                      if block.page == local_page and (page["part"], block.id) not in used]
        best = max(candidates, key=lambda block: (matched_rows(block), matched_headers(block)), default=None)
        if best and not (matched_rows(best) or matched_headers(best)):
            best = None
        if best:
            used.add((page["part"], best.id))
        rows = best.rows if best else []
        header = rows[0] if rows else []
        checks = [
            dict(kind="header", column=i + 1, expected=value,
                 observed=header[i] if i < len(header) else None,
                 correct=i < len(header) and contains(header[i], value))
            for i, value in enumerate(headers) if value is not None
        ]
        for target in expected["rows"]:
            # An exact first-cell match wins, so "Elevated BP" is not read off "Non-elevated BP".
            row = (next((row for row in rows if row and tokens(row[0]) == tokens(target["label"])), None)
                   or next((row for row in rows if row_label_matches(row, target["label"])), []))
            checks.append(dict(kind="row_label", expected=target["label"],
                               observed=row[0] if row else None, correct=bool(row)))
            for i, value in enumerate(target["values"], start=1):
                if value is None:
                    continue
                checks.append(dict(kind="cell", row=target["label"], column=i + 1, expected=value,
                                   observed=row[i] if i < len(row) else None,
                                   correct=i < len(row) and cell_matches(row[i], value)))
        yield dict(id=expected["id"], source_page=page["source_page"],
                   observed_id=best.id if best else None,
                   expected_width=len(headers), observed_header_width=len(header) if best else None,
                   checks=checks)


def iou(a, b):
    def area(box):
        x0, y0, x1, y1 = box
        return max(0, x1 - x0) * max(0, y1 - y0)

    overlap = area([max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])])
    union = area(a) + area(b) - overlap
    return overlap / union if union else 0.0


def score_figures(reference, pages, chapters, root, iou_threshold, stage):
    for target in reference:
        page = pages[target["source_page"]]
        stem = page["part"]
        local_page = page["part_page"]
        paths = [root / "provenance" / f"ch{stem.split('_')[0]}.json",
                 root / "md" / f"{stem}.prov.json"]
        provenance = next((path for path in paths if path.exists()), None)
        data, provenance_error = {}, None
        if provenance:
            try:
                data = json.loads(provenance.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                provenance_error = str(exc)
        else:
            provenance_error = "missing provenance"
        candidates = []
        for picture in data.get("pictures", []):
            box = picture.get("bbox_xyxy")
            if picture.get("page") == local_page and picture.get("id") and box and len(box) == 4:
                candidates.append((iou(target["bbox_xyxy"], box), picture["id"]))
        overlap, observed = max(candidates, default=(0.0, None))
        route_page, route_class = chapters[stem].routes.get(observed, (None, None))
        geometry_ok = overlap >= iou_threshold
        route_ok = geometry_ok and route_page == local_page and route_class == target["route_class"]
        yield dict(id=target["id"], source_page=page["source_page"], observed_id=observed,
                   iou=round(overlap, 4), geometry_correct=geometry_ok,
                   expected_class=target["route_class"], observed_class=route_class,
                   route_correct=route_ok if stage == "routed" else None,
                   provenance_error=provenance_error)


def score_index(parts, path):
    observed = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if match := INDEX.match(line):
                limits = [int(match["first"]), int(match["last"])]
                observed.setdefault(match["stem"], []).append(limits)
    for part in parts:
        limits = [part["first_source_page"], part["last_source_page"]]
        ranges = observed.get(part["stem"], [])
        status = "correct" if ranges == [limits] else "wrong" if ranges else "missing"
        yield dict(part=part["stem"], expected=limits, observed=ranges, status=status)


def evaluate(reference, root, iou_threshold, stage):
    pages = {page["source_page"]: page for page in reference["pages"]}
    chapters = {part["stem"]: read_chapter(root / "md" / f"{part['stem']}.md")
                for part in reference["parts"]}
    text, printed, order = [], [], []
    for page in pages.values():
        chapter = chapters[page["part"]]
        text.extend(score_text(chapter, page))
        label = page["printed_label"]
        if label is not None:
            observed = sorted(chapter.printed.get(page["part_page"], set()))
            status = "correct" if observed == [label] else "wrong" if observed else "missing"
            printed.append(dict(source_page=page["source_page"], expected=label,
                                observed=observed, status=status))

    for check in reference["reading_order"]:
        page = pages[check["source_page"]]
        order.append(score_order(check, chapters[page["part"]], page["part_page"], page["source_type"]))
    tables = list(score_tables(reference["tables"], pages, chapters))
    figures = list(score_figures(reference["figures"], pages, chapters, root, iou_threshold, stage))
    index = list(score_index(reference["parts"], root / "pdf" / "chapter_index.txt"))
    return dict(dataset=reference["dataset"], stage=stage, iou_threshold=iou_threshold,
                missing_chapters=[stem for stem, chapter in chapters.items() if not chapter.present],
                split_index=index, text=text, printed_labels=printed,
                reading_order=order, tables=tables, figures=figures)


def show(report):
    text = report["text"]
    located = sum(check["status"] == "correct" for check in text)
    found = sum(check["status"] != "missing" for check in text)
    print(f"Text anchors found in part       {found}/{len(text)}")
    print(f"Text anchors on tagged page      {located}/{len(text)}")
    for key in ("split_index", "printed_labels", "reading_order"):
        checks = report[key]
        print(f"{key.replace('_', ' ').capitalize():33}{sum(c['status'] == 'correct' for c in checks)}/{len(checks)}")
    for kind in ("header", "row_label", "cell"):
        checks = [c for t in report["tables"] for c in t["checks"] if c["kind"] == kind]
        print(f"{('Table ' + kind.replace('_', ' ')):33}{sum(c['correct'] for c in checks)}/{len(checks)}")
    tables = report["tables"]
    matching_widths = sum(t["expected_width"] == t["observed_header_width"] for t in tables)
    print(f"Table header widths              {matching_widths}/{len(tables)}")
    figures = report["figures"]
    print(f"Figure geometry (IoU ≥ {report['iou_threshold']:.2f})     {sum(f['geometry_correct'] for f in figures)}/{len(figures)}")
    if report["stage"] == "routed":
        print(f"Figure route class               {sum(f['route_correct'] for f in figures)}/{len(figures)}")
    if report["missing_chapters"]:
        print("Missing Markdown:", ", ".join(report["missing_chapters"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="candidate pipeline output")
    parser.add_argument("--stage", choices=["parsed", "routed"], default="routed")
    parser.add_argument("--source", type=Path, help="verify source PDF by SHA-256")
    parser.add_argument("--report", type=Path, help="write all checks and discrepancies as JSON")
    parser.add_argument("--iou", type=float, default=0.5, help="minimum overlapping figure bbox")
    args = parser.parse_args()
    if not 0 < args.iou <= 1:
        parser.error("--iou must be in (0, 1]")
    if not (args.root / "md").is_dir():
        parser.error(f"missing Markdown directory under {args.root}")
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    if args.source:
        try:
            actual = hashlib.sha256(args.source.read_bytes()).hexdigest()
        except OSError as exc:
            parser.error(f"could not read source {args.source}: {exc.strerror}")
        if actual != reference["source"]["sha256"]:
            parser.error(f"source SHA-256 mismatch for {args.source}")
    report = evaluate(reference, args.root, args.iou, args.stage)
    show(report)
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
