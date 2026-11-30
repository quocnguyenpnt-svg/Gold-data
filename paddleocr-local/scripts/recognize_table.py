"""Run PaddleOCR-VL (MLX 4-bit) table recognition on one image.

Usage:
    python scripts/recognize_table.py input/table.png [--max-tokens 2048]

Writes raw model output to output/<image-stem>_ocr.txt.
"""

import argparse
import sys
import time
from pathlib import Path

from mlx_vlm import generate, load
from mlx_vlm.prompt_utils import apply_chat_template

ROOT = Path(__file__).resolve().parent.parent
MODEL_PATH = ROOT / "models" / "PaddleOCR-VL-1.6-4bit"
OUTPUT_DIR = ROOT / "output"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--prompt", default="Table Recognition:")
    args = parser.parse_args()

    image_path = args.image.expanduser().resolve()
    if not image_path.is_file():
        sys.exit(f"Image not found: {image_path}")
    if not MODEL_PATH.is_dir():
        sys.exit(f"Model not found: {MODEL_PATH}")

    OUTPUT_DIR.mkdir(exist_ok=True)
    start = time.perf_counter()

    print("Loading PaddleOCR-VL...")
    model, processor = load(str(MODEL_PATH))

    formatted = apply_chat_template(
        processor, model.config, args.prompt, num_images=1
    )

    print("Recognizing...")
    result = generate(
        model=model,
        processor=processor,
        prompt=formatted,
        image=[str(image_path)],
        max_tokens=args.max_tokens,
        temperature=0.0,
    )

    out_file = OUTPUT_DIR / f"{image_path.stem}_ocr.txt"
    out_file.write_text(result.text, encoding="utf-8")

    print(f"Done in {time.perf_counter() - start:.1f}s")
    print(f"Saved: {out_file}")


if __name__ == "__main__":
    main()
