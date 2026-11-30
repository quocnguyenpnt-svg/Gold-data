#!/usr/bin/env python3
"""Step 2 (Colab) — run convert_docling.py + docling_worker.py on Google Colab via colab-cli.

Use this wrapper on macOS when Docling is not installed locally. It packages
selected chapter PDFs from <root>/pdf/ together with convert_docling.py and
docling_worker.py, uploads them to a Google Colab runtime, runs Docling there
with --timeout 0 (avoiding colab-cli's 30s silence timeout), downloads md/ and
provenance/ back into <root>/, and rewrites provenance book_root to <root>.

Usage:
  python3 scripts/convert_docling_colab.py --root "Output/Book Name"                 # plan only (default)
  python3 scripts/convert_docling_colab.py --root "Output/Book Name" --gpu T4 --apply
  python3 scripts/convert_docling_colab.py --root "Output/Book Name" --only 17,18 --force --keep-session --apply

Default is a dry run: nothing is uploaded and no Colab session (Compute Units)
is started until --apply is given, because this is the one step that sends the
user's PDFs to an external service.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CONVERT_SCRIPT = SCRIPT_DIR / "convert_docling.py"
WORKER_SCRIPT = SCRIPT_DIR / "docling_worker.py"
FAIL_MARK = "docling failed"
TABLE_MARK = "TABLE_START:"
FIGURE_MARK = "<!-- FIGURE:"
BACK_MATTER_STEM = "99_Back_Matter"
BACK_MATTER_CHAPTER = 9999


def is_back_matter(stem: str) -> bool:
    return stem.casefold() == BACK_MATTER_STEM.casefold()


def chapter_num(pdf: Path) -> int:
    if is_back_matter(pdf.stem):
        return BACK_MATTER_CHAPTER
    m = re.match(r"^(\d+)", pdf.stem)
    return int(m.group(1)) if m else 0


def find_colab_bin(explicit: str, root: Path) -> str | None:
    if explicit:
        p = Path(explicit).expanduser()
        return str(p) if p.exists() else shutil.which(explicit)
    env_bin = os.environ.get("COLAB_BIN", "").strip()
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.exists():
            return str(p)
    found = shutil.which("colab")
    if found:
        return found
    # Search upward from both root and script directory for .colab-cli-venv/bin/colab
    for base in (root.resolve(), SCRIPT_DIR.resolve(), Path.cwd().resolve()):
        for parent in (base, *base.parents):
            candidate = parent / ".colab-cli-venv" / "bin" / "colab"
            if candidate.exists():
                return str(candidate)
    return None


def local_md_ready(root: Path, pdf: Path, allow_legacy_md: bool) -> bool:
    """Quick local completeness check (without requiring pypdf locally)."""
    out_md = root / "md" / f"{pdf.stem}.md"
    if not out_md.exists():
        return False
    text = out_md.read_text(encoding="utf-8", errors="replace")
    if not text.strip() or FAIL_MARK in text:
        return False
    if allow_legacy_md:
        return True
    ch = chapter_num(pdf)
    prov = root / "provenance" / f"ch{ch:02d}.json"
    legacy = root / "md" / f"{pdf.stem}.prov.json"
    prov_file = prov if prov.exists() else legacy
    if not prov_file.exists():
        return False
    if "<!-- image -->" in text and FIGURE_MARK not in text:
        return False
    try:
        data = json.loads(prov_file.read_text(encoding="utf-8"))
    except Exception:
        return False
    if data.get("chapter") != ch:
        return False
    if data.get("tables") and TABLE_MARK not in text:
        return False
    if data.get("pictures") and not (data.get("elements") or []):
        return False
    if any(p.get("bbox") and not p.get("bbox_xyxy") for p in (data.get("pictures") or [])):
        return False
    return True


def select_pdfs(pdf_dir: Path, only: list[str]) -> list[Path]:
    pdfs = sorted(pdf_dir.glob("*.pdf"))
    if not only:
        return pdfs

    def _match(stem: str) -> bool:
        ch = chapter_num(Path(stem))
        for o in only:
            if o.isdigit() and ch == int(o):
                return True
            if not o.isdigit() and (stem.startswith(o) or o in stem):
                return True
        return False

    return [p for p in pdfs if _match(p.stem)]


def run_cmd(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    print("$", " ".join(shlex.quote(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=check)


def ensure_ca_bundle(colab_bin: str) -> None:
    """Point colab-cli at certifi's CA bundle when none is configured.

    python.org builds of Python on macOS ship without system root certificates,
    so colab-cli's kernel websocket fails with CERTIFICATE_VERIFY_FAILED and
    `colab exec` reports only "Connection is already closed".
    """
    if os.environ.get("SSL_CERT_FILE") and os.environ.get("WEBSOCKET_CLIENT_CA_BUNDLE"):
        return
    bundle = os.environ.get("SSL_CERT_FILE") or os.environ.get("WEBSOCKET_CLIENT_CA_BUNDLE")
    if not bundle:
        candidates = [Path(colab_bin).resolve().parent / "python", Path(sys.executable)]
        for py in candidates:
            if not py.exists():
                continue
            proc = subprocess.run(
                [str(py), "-c", "import certifi; print(certifi.where())"],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                bundle = proc.stdout.strip()
                break
    if not bundle:
        print("WARNING: certifi not found; colab exec may fail SSL verification.", flush=True)
        return
    os.environ.setdefault("SSL_CERT_FILE", bundle)
    os.environ.setdefault("WEBSOCKET_CLIENT_CA_BUNDLE", bundle)
    print(f"CA bundle : {bundle}", flush=True)


def rewrite_book_root(root: Path) -> int:
    """Rewrite Colab /content/... book_root paths inside downloaded provenance JSONs."""
    updated = 0
    targets = list((root / "provenance").glob("*.json")) + list((root / "md").glob("*.prov.json"))
    local_root_str = str(root.resolve())
    for jf in targets:
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("book_root") != local_root_str:
            data["book_root"] = local_root_str
            jf.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            updated += 1
    return updated


def build_remote_runner(
    remote_dir: str,
    chunk: int,
    only: str,
    force: bool,
    allow_legacy_md: bool,
) -> str:
    """Build Python code executed on Colab via `colab exec`."""
    flags = ["--root", f"{remote_dir}/book", "--chunk", str(chunk)]
    if only:
        flags += ["--only", only]
    if force:
        flags.append("--force")
    if allow_legacy_md:
        flags.append("--allow-legacy-md")

    return f"""
import importlib.util, os, shutil, subprocess, sys, zipfile
from pathlib import Path

REMOTE = Path({remote_dir!r})
SCRIPTS = REMOTE / "scripts"
BOOK = REMOTE / "book"
UPLOAD_ZIP = REMOTE / "upload.zip"
RESULTS_ZIP = REMOTE / "results.zip"

# 1. Ensure dependencies are installed (skip if already present on reused session)
missing = [pkg for pkg in ("docling", "pypdf") if importlib.util.find_spec(pkg) is None]
if missing:
    print(f"[colab] Installing missing packages: {{missing}}", flush=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *missing], check=True)
else:
    print("[colab] docling and pypdf already installed.", flush=True)

# 2. Unpack scripts + selected PDFs
if BOOK.exists():
    shutil.rmtree(BOOK)
SCRIPTS.mkdir(parents=True, exist_ok=True)
(BOOK / "pdf").mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(UPLOAD_ZIP, "r") as zf:
    zf.extractall(REMOTE)

# 3. Run convert_docling.py with unbuffered output
cmd = [sys.executable, "-u", str(SCRIPTS / "convert_docling.py"), *{flags!r}]
print("[colab] Running:", " ".join(cmd), flush=True)
env = os.environ.copy()
env["PYTHONUNBUFFERED"] = "1"
proc = subprocess.run(cmd, env=env)
print(f"[colab] convert_docling.py exited with code {{proc.returncode}}", flush=True)

# 4. Pack md/ and provenance/ for download
if RESULTS_ZIP.exists():
    RESULTS_ZIP.unlink()
with zipfile.ZipFile(RESULTS_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for sub in ("md", "provenance"):
        sub_dir = BOOK / sub
        if not sub_dir.exists():
            continue
        for f in sorted(sub_dir.rglob("*")):
            if f.is_file():
                zf.write(f, f.relative_to(BOOK).as_posix())
    zf.writestr("_exit_code.txt", str(proc.returncode))

print(f"[colab] Packed {{RESULTS_ZIP}} ({{RESULTS_ZIP.stat().st_size / 1024:.1f}} KB)", flush=True)
if proc.returncode not in (0, 2):
    raise SystemExit(proc.returncode)
""".strip()


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Run pdf-to-markdown Step 2 (Docling) on Google Colab via colab-cli."
    )
    ap.add_argument("--root", required=True, help="Local book root containing pdf/")
    ap.add_argument("--chunk", type=int, default=8, help="Pages per Docling call (default: 8)")
    ap.add_argument("--only", default="", help="Comma-separated chapter number/name filters")
    ap.add_argument("--force", action="store_true", help="Reconvert even if local md looks complete")
    ap.add_argument(
        "--allow-legacy-md",
        action="store_true",
        help="Skip chapters whose local md looks complete even without TABLE/FIGURE markers",
    )
    ap.add_argument("--session", default="docling-pdf", help="Colab session name (default: docling-pdf)")
    ap.add_argument(
        "--gpu",
        default="T4",
        help="Colab GPU type: T4, L4, A100, H100, or none for CPU (default: T4)",
    )
    ap.add_argument("--high-mem", action="store_true", help="Request high-RAM Colab machine (Pro)")
    ap.add_argument(
        "--reuse-session",
        action="store_true",
        help="Reuse an already running Colab session instead of creating a new one",
    )
    ap.add_argument(
        "--keep-session",
        action="store_true",
        help=(
            "Keep the Colab session running afterwards (default: stop it to save "
            "compute units, including a session reused via --reuse-session)"
        ),
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=0.0,
        help="colab exec silence timeout in seconds; 0 = unlimited (default: 0)",
    )
    ap.add_argument(
        "--remote-dir",
        default="/content/docling_job",
        help="Working directory on Colab VM (default: /content/docling_job)",
    )
    ap.add_argument("--colab-bin", default="", help="Path to colab CLI binary (auto-detected if omitted)")
    ap.add_argument("--dry-run", action="store_true", default=True, help="Show plan without touching Colab (default)")
    ap.add_argument("--apply", action="store_true", help="Upload PDFs to Colab and run Docling")
    args = ap.parse_args()
    if args.apply:
        args.dry_run = False

    root = Path(args.root).expanduser().resolve()
    pdf_dir = root / "pdf"
    if not pdf_dir.is_dir():
        print(f"ERROR: pdf directory not found: {pdf_dir}", file=sys.stderr)
        return 1

    if not CONVERT_SCRIPT.exists() or not WORKER_SCRIPT.exists():
        print(f"ERROR: missing convert_docling.py or docling_worker.py in {SCRIPT_DIR}", file=sys.stderr)
        return 1

    colab_bin = find_colab_bin(args.colab_bin, root)
    if not colab_bin:
        msg = ("colab CLI not found. Pass --colab-bin, set COLAB_BIN, "
               "or install colab-cli in .colab-cli-venv.")
        if not args.dry_run:
            print(f"ERROR: {msg}", file=sys.stderr)
            return 1
        print(f"WARNING: {msg} (planning anyway; --apply will need it)", file=sys.stderr)

    only_list = [s.strip() for s in args.only.split(",") if s.strip()]
    matched = select_pdfs(pdf_dir, only_list)
    if not matched:
        print(f"No matching PDFs in {pdf_dir}", file=sys.stderr)
        return 1

    to_convert = (
        matched
        if args.force
        else [p for p in matched if not local_md_ready(root, p, args.allow_legacy_md)]
    )
    skipped = len(matched) - len(to_convert)

    print(f"Book root : {root}")
    print(f"Colab CLI : {colab_bin}")
    print(f"Session   : {args.session} (gpu={args.gpu}, high_mem={args.high_mem}, reuse={args.reuse_session})")
    print(f"Selected  : {len(to_convert)} PDF(s) to convert, {skipped} already complete locally")
    for p in to_convert:
        print(f"  - {p.name} ({p.stat().st_size / 1e6:.2f} MB)")

    if not to_convert:
        print("Nothing to convert. Use --force to reconvert.")
        return 0

    if args.dry_run:
        print("\n[dry-run] No Colab session created and no files uploaded. "
              "Rerun with --apply to upload and convert.")
        return 0

    temp_dir = root / "temp_pdf"
    temp_dir.mkdir(parents=True, exist_ok=True)
    upload_zip = temp_dir / "colab_upload.zip"
    results_zip = temp_dir / "colab_results.zip"
    runner_py = temp_dir / "colab_runner.py"

    with zipfile.ZipFile(upload_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(CONVERT_SCRIPT, "scripts/convert_docling.py")
        zf.write(WORKER_SCRIPT, "scripts/docling_worker.py")
        for p in to_convert:
            zf.write(p, f"book/pdf/{p.name}")
        index = root / "pdf" / "chapter_index.txt"
        if index.is_file():  # the worker reads its "scan" tags to turn OCR on
            zf.write(index, "book/pdf/chapter_index.txt")

    runner_code = build_remote_runner(
        remote_dir=args.remote_dir,
        chunk=args.chunk,
        only=args.only,
        force=args.force,
        allow_legacy_md=args.allow_legacy_md,
    )
    runner_py.write_text(runner_code + "\n", encoding="utf-8")
    mkdir_py = temp_dir / "colab_mkdir.py"
    # The Jupyter contents API cannot create parent folders, so upload into a
    # missing remote dir fails with HTTP 500 on every fresh session.
    mkdir_py.write_text(
        f"import os\nos.makedirs({args.remote_dir!r}, exist_ok=True)\n"
        f"print('[colab] remote dir ready:', {args.remote_dir!r})\n",
        encoding="utf-8",
    )

    ensure_ca_bundle(colab_bin)
    session_started = False
    remote_exit_code = 0
    try:
        if not args.reuse_session:
            new_cmd = [colab_bin, "new", "-s", args.session]
            if args.gpu and args.gpu.lower() != "none":
                new_cmd += ["--gpu", args.gpu.upper()]
            if args.high_mem:
                new_cmd.append("--high-mem")
            session_started = True  # a half-created session must still be stopped
            run_cmd(new_cmd)
        else:
            session_started = True

        run_cmd(
            [
                colab_bin,
                "exec",
                "-s",
                args.session,
                "--timeout",
                "180",
                "-f",
                str(mkdir_py),
            ]
        )

        run_cmd(
            [
                colab_bin,
                "upload",
                "-s",
                args.session,
                str(upload_zip),
                f"{args.remote_dir}/upload.zip",
            ]
        )

        run_cmd(
            [
                colab_bin,
                "exec",
                "-s",
                args.session,
                "--timeout",
                str(args.timeout),
                "-f",
                str(runner_py),
            ]
        )

        run_cmd(
            [
                colab_bin,
                "download",
                "-s",
                args.session,
                f"{args.remote_dir}/results.zip",
                str(results_zip),
            ]
        )

        with zipfile.ZipFile(results_zip, "r") as zf:
            for member in zf.infolist():
                if member.filename == "_exit_code.txt":
                    try:
                        remote_exit_code = int(zf.read(member).decode("utf-8").strip())
                    except Exception:
                        remote_exit_code = 0
                    continue
                target = root / member.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)

        rewritten = rewrite_book_root(root)
        print(
            f"\nDownloaded md/ and provenance/ into {root} "
            f"(rewrote book_root in {rewritten} provenance file(s))."
        )
    finally:
        for tmp in (upload_zip, results_zip, runner_py, mkdir_py):
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
        if session_started and not args.keep_session:
            print(f"Stopping Colab session '{args.session}' to save compute units...", flush=True)
            run_cmd([colab_bin, "stop", "-s", args.session], check=False)

    return remote_exit_code


if __name__ == "__main__":
    raise SystemExit(main())
