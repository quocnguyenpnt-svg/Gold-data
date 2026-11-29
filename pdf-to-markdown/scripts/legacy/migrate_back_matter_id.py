#!/usr/bin/env python3
"""Move legacy 99_Back_Matter output from chapter id 99 to 9999.

Older conversions used the filename prefix as the chapter id, so a real
chapter 99 and 99_Back_Matter overwrote the same provenance/ch99.json. This
migration rekeys only Back Matter Markdown and its legacy provenance, then
writes provenance/ch9999.json. It never touches the real chapter 99 files.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

BACK_MATTER_STEM = "99_Back_Matter"
OLD_CHAPTER = 99
NEW_CHAPTER = 9999
ID_RE = re.compile(r"\bch99_(?=(?:fig|tbl))")


def rekey(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: (
                NEW_CHAPTER
                if key == "chapter" and item == OLD_CHAPTER
                else rekey(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [rekey(item) for item in value]
    if isinstance(value, str):
        return ID_RE.sub(f"ch{NEW_CHAPTER}_", value)
    return value


def backup_once(path: Path) -> Path:
    backup = path.with_name(path.name + ".pre_backmatter_id_migration.bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    return backup


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply:
        args.dry_run = False

    root = Path(args.root)
    md = root / "md" / f"{BACK_MATTER_STEM}.md"
    legacy = root / "md" / f"{BACK_MATTER_STEM}.prov.json"
    unified = root / "provenance" / f"ch{NEW_CHAPTER}.json"
    if not md.exists() or not legacy.exists():
        print(f"Missing Back Matter Markdown or legacy provenance under {root}")
        return 1

    try:
        data = json.loads(legacy.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"Unreadable {legacy}: {error}")
        return 1
    source = str(data.get("source_pdf") or "")
    if source and source.casefold() != f"{BACK_MATTER_STEM}.pdf".casefold():
        print(f"Refusing migration: legacy provenance source is {source!r}")
        return 1

    text = md.read_text(encoding="utf-8", errors="replace")
    updated_text, replacements = ID_RE.subn(f"ch{NEW_CHAPTER}_", text)
    updated_data = rekey(data)
    updated_data["chapter"] = NEW_CHAPTER
    updated_data["source_pdf"] = f"{BACK_MATTER_STEM}.pdf"
    elements = updated_data.get("elements") or []
    print(
        f"Back Matter: marker/id replacements={replacements}, "
        f"elements={len(elements)}, destination={unified}"
    )
    if args.dry_run:
        return 0

    backup_once(md)
    backup_once(legacy)
    md.write_text(updated_text, encoding="utf-8")
    payload = json.dumps(updated_data, indent=2, ensure_ascii=False) + "\n"
    legacy.write_text(payload, encoding="utf-8")
    unified.parent.mkdir(parents=True, exist_ok=True)
    unified.write_text(payload, encoding="utf-8")
    print("Migration applied; real provenance/ch99.json was not modified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
