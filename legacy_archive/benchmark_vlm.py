"""Run the current VLM prompt on all reference images and compare to gold data.

The current VLM prompt returns free transcription and tables, not the same
normalized schema as ground_truth.json. Therefore this reports textual
reference-value coverage, not a semantic field-accuracy or hallucination score.
"""

from __future__ import annotations

import csv
import json
import os
import re
import statistics
import sys
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from test_vlm import ROOT, extract, get_processor_info, load_env

GROUND_TRUTH_PATH = ROOT / "ground_truth" / "ground_truth.json"
OUTPUT_DIR = ROOT / "benchmark_output"
SUPPORTED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
NUMBER_PATTERN = re.compile(
    r"(?<![\w])[-+]?\d(?:[\d\u00a0\u202f ]*\d)?(?:[.,]\d+)?(?!\w)",
    flags=re.UNICODE,
)


def normalized_text(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value).casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9]+", text))


def canonical_document_type(value: Any) -> str | None:
    text = normalized_text(value)
    if not text:
        return None
    if "bon de commande" in text or "purchase order" in text:
        return "bon_de_commande"
    if "bon de reception" in text or "goods receipt" in text:
        return "bon_de_reception"
    if "bon de livraison" in text or "delivery note" in text:
        return "bon_de_livraison"
    if "devis" in text or "quotation" in text or "estimate" in text:
        return "devis"
    if "facture acompte" in text or "facture d acompte" in text or "deposit invoice" in text:
        return "facture_acompte"
    if "facture" in text or "invoice" in text:
        return "facture"
    return text.replace(" ", "_")


def decimal_interpretations(token: str) -> set[Decimal]:
    """Parse common French/English amount formats, keeping ambiguous readings."""
    compact = token.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    if not compact or compact in {"+", "-"}:
        return set()

    sign = ""
    if compact[0] in "+-":
        sign, compact = compact[0], compact[1:]
    candidates: set[str] = set()

    if "," in compact and "." in compact:
        if compact.rfind(",") > compact.rfind("."):
            candidates.add(compact.replace(".", "").replace(",", "."))
        else:
            candidates.add(compact.replace(",", ""))
    elif "," in compact:
        candidates.add(compact.replace(",", "."))
        if compact.count(",") == 1 and len(compact.rsplit(",", 1)[1]) == 3:
            candidates.add(compact.replace(",", ""))
    elif "." in compact:
        candidates.add(compact)
        if compact.count(".") == 1 and len(compact.rsplit(".", 1)[1]) == 3:
            candidates.add(compact.replace(".", ""))
        elif compact.count(".") > 1:
            candidates.add(compact.replace(".", ""))
    else:
        candidates.add(compact)

    parsed: set[Decimal] = set()
    for candidate in candidates:
        try:
            parsed.add(Decimal(sign + candidate).normalize())
        except InvalidOperation:
            continue
    return parsed


def value_appears(value: Any, output_text: str, field_path: str) -> bool:
    if isinstance(value, bool) or value is None:
        return False

    key = field_path.rsplit(".", 1)[-1]
    if key == "currency" and str(value).upper() == "EUR":
        output_norm = normalized_text(output_text)
        return "eur" in output_norm or "euro" in output_norm or "€" in output_text

    if isinstance(value, (int, float, Decimal)):
        expected = Decimal(str(value)).normalize()
        for match in NUMBER_PATTERN.finditer(output_text):
            if expected in decimal_interpretations(match.group(0)):
                return True
        return False

    expected_text = normalized_text(value)
    actual_text = normalized_text(output_text)
    if not expected_text:
        return False
    if len(expected_text) <= 2:
        return re.search(rf"(?<![a-z0-9]){re.escape(expected_text)}(?![a-z0-9])", actual_text) is not None
    return expected_text in actual_text


def collect_reference_values(
    value: Any,
    prefix: str = "",
    excluded_paths: set[str] | None = None,
) -> list[dict[str, Any]]:
    excluded_paths = excluded_paths or set()
    if isinstance(value, dict):
        found: list[dict[str, Any]] = []
        for key, child in value.items():
            if key in {"image", "document_type", "fields_not_scored", "annotation_notes"}:
                continue
            if key.endswith("_iso"):
                continue
            path = f"{prefix}.{key}" if prefix else key
            if any(path == excluded or path.startswith(excluded + ".") for excluded in excluded_paths):
                continue
            found.extend(collect_reference_values(child, path, excluded_paths))
        return found
    if isinstance(value, list):
        found = []
        for index, child in enumerate(value):
            path = f"{prefix}.{index}" if prefix else str(index)
            found.extend(collect_reference_values(child, path, excluded_paths))
        return found
    if value is None or isinstance(value, bool):
        return []
    return [{"field": prefix, "expected": value}]


def extract_document_type(model_output: Any) -> Any:
    if isinstance(model_output, dict):
        return model_output.get("document_type")
    return None


def save_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def write_comparison_csv(results: list[dict[str, Any]]) -> None:
    csv_path = OUTPUT_DIR / "comparison.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["image", "status", "field", "expected", "found_in_output"],
        )
        writer.writeheader()
        for result in results:
            if result["status"] != "ok":
                writer.writerow({"image": result["image"], "status": result["status"]})
                continue
            writer.writerow({
                "image": result["image"],
                "status": result["status"],
                "field": "document_type",
                "expected": result.get("document_type_expected"),
                "found_in_output": result.get("document_type_match"),
            })
            for item in result.get("reference_value_checks", []):
                writer.writerow({
                    "image": result["image"],
                    "status": result["status"],
                    "field": item["field"],
                    "expected": item["expected"],
                    "found_in_output": item["found_in_output"],
                })


def write_summary(results: list[dict[str, Any]], model: str, unreferenced: list[str]) -> None:
    successful = [item for item in results if item["status"] == "ok"]
    typed = [item for item in successful if item.get("document_type_match") is not None]
    type_matches = sum(bool(item["document_type_match"]) for item in typed)
    all_checks = [
        check
        for item in successful
        for check in item.get("reference_value_checks", [])
    ]
    found_values = sum(bool(check["found_in_output"]) for check in all_checks)
    elapsed_values = [item["elapsed_seconds"] for item in successful if item.get("elapsed_seconds") is not None]

    lines = [
        "# Résumé du benchmark VLM",
        "",
        f"- Modèle : `{model}`",
        f"- Images de référence : {len(results)}; traitées avec succès : {len(successful)}; erreurs : {len(results) - len(successful)}.",
        f"- Type de document reconnu : {type_matches}/{len(typed)} correspondances exactes après normalisation.",
        f"- Valeurs de référence présentes quelque part dans la sortie : {found_values}/{len(all_checks)} ({(found_values / len(all_checks) * 100):.1f}% si des champs ont été évalués)." if all_checks else "- Aucune valeur de référence disponible pour le calcul de couverture.",
    ]
    if elapsed_values:
        lines.append(
            f"- Temps par image : moyenne {statistics.mean(elapsed_values):.2f} s; médiane {statistics.median(elapsed_values):.2f} s."
        )
    lines.extend([
        "",
        "## Détail par image",
        "",
    ])
    for item in results:
        if item["status"] != "ok":
            lines.append(f"- `{item['image']}` : erreur — {item.get('error', 'erreur inconnue')}.")
            continue
        matched = sum(bool(check["found_in_output"]) for check in item["reference_value_checks"])
        total = len(item["reference_value_checks"])
        type_status = "correct" if item.get("document_type_match") else "à vérifier"
        lines.append(
            f"- `{item['image']}` : type {type_status} ({item.get('document_type_predicted') or 'absent'}); "
            f"valeurs repérées {matched}/{total}; temps {item.get('elapsed_seconds', 0):.2f} s; "
            f"processeur {item.get('processor', 'unknown')}."
        )
        missing = [check["field"] for check in item["reference_value_checks"] if not check["found_in_output"]]
        if missing:
            lines.append("  Champs de référence absents de la sortie : " + ", ".join(f"`{field}`" for field in missing))

    lines.extend([
        "",
        "## Comment interpréter ces chiffres",
        "",
        "La couverture indique seulement si la valeur de référence apparaît quelque part dans la transcription ou les tableaux. Elle ne vérifie pas que la valeur est associée au bon champ ou à la bonne ligne, et elle ne détecte pas de façon fiable les valeurs inventées. Ce n'est donc pas une mesure complète d'exactitude ni un verdict d'adoption.",
        "",
        "Les champs listés dans `fields_not_scored` et les champs canoniques `*_iso` ne sont pas notés. L'indication du processeur est une estimation basée sur les données VRAM d'Ollama; vérifiez-la avec `ollama ps`. Pour décider si le VLM convient, examinez aussi les fichiers de sortie et comparez manuellement les quantités, prix, totaux et textes manuscrits.",
    ])
    if unreferenced:
        lines.extend(["", "Images présentes sans référence : " + ", ".join(f"`{name}`" for name in unreferenced) + "."])
    (OUTPUT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    load_env()
    if not GROUND_TRUTH_PATH.is_file():
        print(f"Fichier de référence introuvable : {GROUND_TRUTH_PATH}", file=sys.stderr)
        return 2

    model = os.getenv("VLM_MODEL", "qwen3-vl:2b-instruct")
    ollama_url = os.getenv("OLLAMA_URL", "http://localhost:11434")
    reference = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    documents = reference.get("documents", [])
    if not documents:
        print("Aucune image référencée dans ground_truth.json.", file=sys.stderr)
        return 2

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    image_dir = ROOT / "image_test"
    referenced_names = {document["image"] for document in documents}
    existing_names = {
        path.name for path in image_dir.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
    }
    unreferenced = sorted(existing_names - referenced_names)

    results: list[dict[str, Any]] = []
    print(f"Modèle : {model}")
    print(f"Images à traiter : {len(documents)}. Les résultats sont enregistrés après chaque image.")

    for index, document in enumerate(documents, start=1):
        image_name = document["image"]
        image_path = image_dir / image_name
        print(f"[{index}/{len(documents)}] {image_name} ...", flush=True)
        if not image_path.is_file():
            result = {"image": image_name, "status": "error", "error": "Image introuvable dans image_test."}
            results.append(result)
            save_json(OUTPUT_DIR / "benchmark_results.json", {
                "model": model, "generated_at_utc": datetime.now(timezone.utc).isoformat(), "results": results
            })
            continue

        try:
            answer, elapsed = extract(image_path, model, ollama_url)
            try:
                model_output: Any = json.loads(answer)
            except json.JSONDecodeError:
                model_output = None

            try:
                device = get_processor_info(model, ollama_url)
            except Exception as exc:  # Keep extraction results even if device metadata is unavailable.
                device = {"processor": "unknown", "gpu_vram_bytes": None, "processor_info_error": str(exc)}

            predicted_type = extract_document_type(model_output)
            expected_type = document.get("document_type")
            type_match = None
            if expected_type is not None and predicted_type is not None:
                type_match = canonical_document_type(expected_type) == canonical_document_type(predicted_type)

            excluded = set(document.get("fields_not_scored", []))
            reference_values = collect_reference_values(document, excluded_paths=excluded)
            check_text = answer
            checks = [
                {
                    "field": item["field"],
                    "expected": item["expected"],
                    "found_in_output": value_appears(item["expected"], check_text, item["field"]),
                }
                for item in reference_values
            ]

            result = {
                "image": image_name,
                "status": "ok",
                "elapsed_seconds": round(elapsed, 2),
                "processor": device.get("processor", "unknown"),
                "gpu_vram_bytes": device.get("gpu_vram_bytes"),
                "processor_info_error": device.get("processor_info_error"),
                "document_type_expected": expected_type,
                "document_type_predicted": predicted_type,
                "document_type_match": type_match,
                "reference_value_matches": sum(bool(check["found_in_output"]) for check in checks),
                "reference_value_count": len(checks),
                "reference_value_checks": checks,
                "unscored_fields": document.get("fields_not_scored", []),
                "model_output": model_output if model_output is not None else answer,
                "json_output_valid": model_output is not None,
            }
        except Exception as exc:
            result = {"image": image_name, "status": "error", "error": str(exc)}

        results.append(result)
        save_json(OUTPUT_DIR / "benchmark_results.json", {
            "model": model,
            "ollama_url": ollama_url,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "reference_file": str(GROUND_TRUTH_PATH.relative_to(ROOT)),
            "results": results,
        })
        print(f"    terminé : {result['status']}; temps={result.get('elapsed_seconds', 'N/A')} s")

    write_comparison_csv(results)
    write_summary(results, model, unreferenced)
    print(f"\nTerminé. Résultats : {OUTPUT_DIR}")
    print("Fichiers : benchmark_results.json, comparison.csv, summary.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
