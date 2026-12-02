"""Local multimodal extraction through Ollama's chat API (for example Qwen3-VL)."""

from __future__ import annotations

import base64
import io
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from scripts.vlm.converter import compute_sha256, pdf_to_images
from scripts.vlm.schemas import ExtractedDocument


class OllamaVLMExtractor:
    """Extract scanned pages with a local vision-language model and validate its JSON."""

    def __init__(self, model_name: str | None = None, temperature: float = 0.0):
        self.model_name = model_name or os.getenv("VLM_MODEL", "qwen3-vl:2b-instruct")
        self.base_url = os.getenv("OLLAMA_URL", "http://host.docker.internal:11434").rstrip("/")
        self.temperature = temperature
        prompt_path = Path(__file__).parent.parent / "prompts" / "extraction_system_prompt.txt"
        self.system_prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else (
            "Extract the purchase document faithfully. Return only JSON matching the supplied schema. "
            "Do not invent unreadable values; use null where allowed."
        )

    @staticmethod
    def _image_as_base64(image) -> str:
        stream = io.BytesIO()
        image.convert("RGB").save(stream, format="JPEG", quality=88, optimize=True)
        return base64.b64encode(stream.getvalue()).decode("ascii")

    def _to_orchestrator_format(self, extracted: ExtractedDocument) -> dict[str, Any]:
        data = extracted.model_dump(mode="json")
        supplier = data.get("fournisseur") or {}
        buyer = data.get("client") or {}
        lines = []
        for line in data.get("lignes") or []:
            normalized = dict(line)
            normalized["quantite"] = (
                line.get("quantite_commandee")
                if data["type_document"] == "bon_commande"
                else line.get("quantite_facturee")
                if data["type_document"] == "facture"
                else line.get("quantite_recue")
            )
            lines.append(normalized)
        return {
            "type_document": data["type_document"],
            "numero": data.get("numero_piece"),
            "date": data.get("date_piece"),
            "reference_commande": data.get("reference_commande"),
            "reference_bl": data.get("reference_bl"),
            "fournisseur": supplier,
            "client": buyer,
            "lignes": lines,
            "totaux": data.get("totaux"),
            "traces_manuscrites": data.get("traces_manuscrites") or [],
        }

    def extract_document(self, pdf_path: Path, dpi: int = 200, context_notes: str | None = None) -> dict[str, Any]:
        pdf_path = Path(pdf_path)
        if not pdf_path.is_file():
            raise FileNotFoundError(f"Document not found: {pdf_path}")
        pages = pdf_to_images(pdf_path, dpi=dpi)
        if not pages:
            raise ValueError(f"No readable pages found in {pdf_path}")

        schema = ExtractedDocument.model_json_schema()
        user_message = "Extract this purchase document. Use the required JSON schema; do not guess missing values."
        if context_notes:
            user_message += f"\nContext: {context_notes}"
        images = [self._image_as_base64(image) for _, image in pages]
        payload = {
            "model": self.model_name,
            "stream": False,
            "format": schema,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": user_message, "images": images},
            ],
            # Previous setting kept for reference:
            # "options": {"temperature": self.temperature},
            # English: scanned pages and the JSON schema can exceed Ollama's default 4096-token context.
            "options": {
                "temperature": self.temperature,
                "num_ctx": int(os.getenv("OLLAMA_NUM_CTX", "8192")),
            },
        }

        started = time.perf_counter()
        response = requests.post(f"{self.base_url}/api/chat", json=payload, timeout=(15, 900))
        response.raise_for_status()
        content = response.json().get("message", {}).get("content", "")
        extracted = ExtractedDocument.model_validate(json.loads(content))
        normalized = self._to_orchestrator_format(extracted)
        return {
            "fichier_nom": pdf_path.name,
            "sha256": compute_sha256(pdf_path),
            "nb_pages": len(pages),
            "source_format": "pdf_scan",
            "statut_traitement": "extrait",
            "moteur_extraction": self.model_name,
            "version_moteur_extraction": "ollama-local",
            "date_extraction": datetime.now(timezone.utc).isoformat(),
            "duree_ms": int((time.perf_counter() - started) * 1000),
            "donnees_extraites": normalized,
            "json_brut_extraction": normalized,
        }

