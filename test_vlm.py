"""Extract invoice fields from one image using a local Ollama vision model."""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent


def load_env(path: Path = ROOT / ".env") -> None:
    """Load simple KEY=VALUE entries without requiring python-dotenv."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def extract(image_path: Path, model: str, ollama_url: str) -> tuple[str, float]:
    mime_type = mimetypes.guess_type(image_path.name)[0]
    if mime_type not in {"image/png", "image/jpeg", "image/webp"}:
        raise ValueError("Formats acceptés : PNG, JPG/JPEG ou WEBP.")

    image_b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    prompt = """Examine the entire document image and transcribe all visible information.
Do not summarize or omit secondary details. Preserve the original language,
spelling, numbers, dates, currency symbols, and decimal separators.

Return only one valid JSON object with this structure:
{
  "document_type": null,
  "full_transcription": "All visible text in reading order. Preserve line breaks where useful.",
  "tables": [
    {
      "title": null,
      "rows": [["Transcribe each table cell, keeping the original row and column order."]]
    }
  ],
  "non_text_elements": [
    "Describe meaningful visible elements such as a logo, stamp, signature, or check mark."
  ],
  "uncertain_or_unreadable": [
    "Quote unclear text and indicate where it appears. Do not guess."
  ]
}

Include printed and handwritten text, headings, labels, addresses, notes, totals,
payment terms, stamps, and signatures. If the image contains no tables or
non-text elements, return an empty array for those fields. Do not calculate
amounts or infer missing information.
"""
#     prompt = """Read this invoice image and extract its visible information.
# Return only one valid JSON object with this exact structure:
# {
#   "document_type": "invoice",
#   "invoice_number": null,
#   "invoice_date": null,
#   "supplier": null,
#   "customer": null,
#   "currency": null,
#   "subtotal_ht": null,
#   "tax_amount": null,
#   "total_ttc": null,
#   "line_items": [
#     {"description": null, "quantity": null, "unit": null,
#      "unit_price": null, "amount": null}
#   ],
#   "handwritten_text": [],
#   "uncertain_fields": []
# }
# Rules: copy values as seen; do not calculate or guess missing values. Use null when
# unreadable or absent. Include handwriting in handwritten_text and mark uncertain
# readings in uncertain_fields. Keep original decimal separators and currency symbols.
# """
    payload: dict[str, Any] = {
        "model": model,
        "stream": False,
        "format": "json",
        "messages": [{"role": "user", "content": prompt, "images": [image_b64]}],
        "options": {"temperature": 0},
    }
    request = urllib.request.Request(
        f"{ollama_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(
            "Impossible de joindre Ollama. Vérifie qu’Ollama est lancé et que "
            "le modèle indiqué dans .env a été téléchargé (ollama pull <modèle>)."
        ) from exc
    elapsed = time.perf_counter() - started
    return result["message"]["content"], elapsed

def get_processor_info(model: str, ollama_url: str) -> dict:
    url = f"{ollama_url.rstrip('/')}/api/ps"
    with urllib.request.urlopen(url, timeout=10) as response:
        data = json.loads(response.read().decode("utf-8"))

    for item in data.get("models", []):
        if item.get("name") == model or item.get("model") == model:
            size = int(item.get("size", 0) or 0)
            vram = int(item.get("size_vram", 0) or 0)

            if vram == 0:
                processor = "CPU"
            elif size and vram < size:
                processor = "GPU+CPU"
            else:
                processor = "GPU"

            return {
                "processor": processor,
                "gpu_vram_bytes": vram,
            }

    return {
        "processor": "unknown",
        "gpu_vram_bytes": 0,
    }

def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description="Extraction VLM locale d'une facture image.")
    parser.add_argument("image", type=Path, help="Chemin d’une image PNG/JPG/WEBP")
    args = parser.parse_args()

    model = os.getenv("VLM_MODEL", "qwen3-vl:2b-instruct")
    ollama_url = os.getenv("OLLAMA_URL", "http://localhost:11434")
    image_path = args.image if args.image.is_absolute() else ROOT / args.image
    if not image_path.is_file():
        print(f"Image introuvable : {image_path}", file=sys.stderr)
        return 2

    try:
        answer, elapsed = extract(image_path, model, ollama_url)
    except (ValueError, RuntimeError, KeyError, json.JSONDecodeError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1

    output_dir = ROOT / "vlm_output"
    output_dir.mkdir(exist_ok=True)
    output_path = output_dir / f"{image_path.stem}_vlm.json"
    try:
        parsed = json.loads(answer)
        output_path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    except json.JSONDecodeError:
        output_path = output_dir / f"{image_path.stem}_vlm.txt"
        output_path.write_text(answer, encoding="utf-8")

    device_info = get_processor_info(model, ollama_url)
    metadata_path = output_dir / f"{image_path.stem}_run.json"
    metadata_path.write_text(
        json.dumps(
            {"image": str(image_path.relative_to(ROOT)), 
             "model": model,
             "elapsed_seconds": round(elapsed, 2), 
             "result_file": output_path.name,
             "processor": device_info["processor"],
             "gpu_vram_bytes": device_info["gpu_vram_bytes"],},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Modèle : {model}\nTemps : {elapsed:.2f} s\nRésultat : {output_path}")
    print("\n" + answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
