"""Step 1 - PURE-TEXT PDFs and DOCX -> Markdown.
Each PDF is classified first:
  pure_text : real text layer, no image on the page      -> converted
  mixed     : real text layer + image(s) (stamp, ink...)  -> skipped (needs vision, teammate's part)
  scan      : (almost) no text layer                      -> skipped (needs OCR, teammate's part)
Use --allow-mixed to also convert 'mixed' files (their image content stays invisible)."""
import argparse
import csv
import sys
import time

import fitz  # PyMuPDF
import mammoth
from markdownify import markdownify as html2md

try:
    import pymupdf4llm
except Exception as e:  # noqa - blocked DLL, missing package...
    pymupdf4llm = None
    print(f"[info] pymupdf4llm unavailable ({e}); using plain PyMuPDF text extraction instead")

from scripts.LLM.common import MD, RAW, RESULTS

MIN_CHARS_PER_PAGE = 80    # fewer characters than this per page -> scan / photo
MAX_IMAGE_RATIO = 0.002    # an image covering more than 0.2% of a page -> 'mixed'


def classify_pdf(path):
    doc = fitz.open(path)
    pages, chars, img_ratio = len(doc), 0, 0.0
    for p in doc:
        chars += len(p.get_text().strip())
        area = p.rect.width * p.rect.height
        for info in p.get_image_info():
            inter = fitz.Rect(info["bbox"]) & p.rect
            if not inter.is_empty and area:
                img_ratio = max(img_ratio, inter.get_area() / area)
    doc.close()
    if chars < MIN_CHARS_PER_PAGE * max(pages, 1):
        cat = "scan"
    elif img_ratio > MAX_IMAGE_RATIO:
        cat = "mixed"
    else:
        cat = "pure_text"
    return cat, {"pages": pages, "chars": chars, "image_ratio": round(img_ratio, 4)}


def pdf_to_md(path):
    if pymupdf4llm is not None:
        try:
            return pymupdf4llm.to_markdown(str(path), use_ocr=False)   # never OCR
        except Exception as e:  # noqa
            print(f"[info] pymupdf4llm failed on {path.name} ({e}); fallback to plain text")
    doc = fitz.open(path)
    md = "\n\n".join(p.get_text("text") for p in doc)
    doc.close()
    return md


def docx_to_md(path):
    with open(path, "rb") as f:
        html = mammoth.convert_to_html(f).value
    return html2md(html, heading_style="ATX")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-mixed", action="store_true", help="also convert text+image PDFs")
    a = ap.parse_args()

    files = sorted(p for p in RAW.rglob("*")
                   if p.suffix.lower() in (".pdf", ".docx") and not p.name.startswith("~$"))
    if not files:
        sys.exit(f"No PDF/DOCX found under {RAW}")
    RESULTS.mkdir(exist_ok=True)
    rows = []
    for path in files:
        rel = path.relative_to(RAW)
        out = MD / rel.parent / (path.name + ".md")
        row = {"file": rel.as_posix(), "kind": path.suffix.lower()[1:], "category": "",
               "status": "", "pages": "", "chars": "", "image_ratio": "", "seconds": ""}
        t0 = time.perf_counter()
        try:
            if path.suffix.lower() == ".pdf":
                cat, info = classify_pdf(path)
                row.update(category=cat, **info)
                ok = cat == "pure_text" or (cat == "mixed" and a.allow_mixed)
                md = pdf_to_md(path) if ok else None
                row["status"] = "converted" if ok else f"skipped_{cat}"
            else:
                row["category"] = "docx"
                md = docx_to_md(path)
                row.update(status="converted", chars=len(md))
        except Exception as e:  # noqa
            md, row["status"] = None, f"error: {e}"
        row["seconds"] = round(time.perf_counter() - t0, 3)
        if md is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
        elif out.exists():
            out.unlink()            # remove stale output of an earlier run
        rows.append(row)
        print(f"{row['status']:16s} {row['category']:10s} {rel}")

    with open(RESULTS / "conversion_report.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    c = {}
    for r in rows:
        c[r["status"]] = c.get(r["status"], 0) + 1
    print(f"\n{len(rows)} files: {c}. Report: results/conversion_report.csv")


if __name__ == "__main__":
    main()