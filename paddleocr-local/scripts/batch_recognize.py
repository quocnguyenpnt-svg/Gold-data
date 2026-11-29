"""Run PaddleOCR-VL (MLX 4-bit) table recognition on a batch of images.

The model loads once for the whole batch. Called by
pdf-to-markdown/scripts/repair_tables.py, but usable on its own.

Usage:
    python scripts/batch_recognize.py jobs.json

jobs.json is a list of {"image": "<png>", "out": "<txt>", "max_tokens": 4096}.
Each result is the raw model output (OTSL tokens for "Table Recognition:").
One JSON line per job is printed to stdout: {"image", "out", "seconds", "ok"}.
"""

import argparse
import json
import sys
import time
from pathlib import Path

from mlx_vlm import generate, load
from mlx_vlm.prompt_utils import apply_chat_template

ROOT = Path(__file__).resolve().parent.parent
MODEL_PATH = ROOT / "models" / "PaddleOCR-VL-1.6-4bit"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("jobs", type=Path)
    parser.add_argument("--prompt", default="Table Recognition:")
    parser.add_argument("--model", type=Path, default=MODEL_PATH)
    args = parser.parse_args()

    jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
    if not jobs:
        return 0
    if not args.model.is_dir():
        sys.exit(f"Model not found: {args.model}")

    t0 = time.perf_counter()
    model, processor = load(str(args.model))
    formatted = apply_chat_template(processor, model.config, args.prompt, num_images=1)
    print(json.dumps({"event": "loaded", "seconds": round(time.perf_counter() - t0, 1)}),
          flush=True)

    failures = 0
    for job in jobs:
        start = time.perf_counter()
        out = Path(job["out"])
        try:
            result = generate(
                model=model,
                processor=processor,
                prompt=formatted,
                image=[str(job["image"])],
                max_tokens=int(job.get("max_tokens", 4096)),
                temperature=0.0,
            )
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(result.text, encoding="utf-8")
            ok = True
        except Exception as exc:  # keep the batch going; report the failure
            failures += 1
            ok = False
            print(json.dumps({"event": "error", "image": job["image"], "error": str(exc)}),
                  flush=True)
        print(json.dumps({"event": "done", "image": job["image"], "out": str(out),
                          "seconds": round(time.perf_counter() - start, 1), "ok": ok}),
              flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
