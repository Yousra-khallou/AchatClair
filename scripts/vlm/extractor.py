"""
extractor.py - Document extraction engine based on Vision-Language Models (Gemini VLM).
Calls the official google-genai SDK using typed Structured Outputs guaranteed by Pydantic.
"""

import os
import time
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any, List

from google import genai
# pyrefly: ignore[missing-import]
from google.genai import types
# pyrefly: ignore[missing-import]
from dotenv import load_dotenv

from .schemas import ExtractedDocument
from .converter import pdf_to_images, compute_sha256

# Load .env environment variables if present
load_dotenv()


class VLMExtractor:
    """
    Multimodal extractor for scanned, photographed, or degraded purchase documents.
    Utilizes Google Gemini with structured Pydantic JSON guarantees.
    """

    DEFAULT_MODEL = "gemini-3.5-flash"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        system_prompt_path: Optional[Path] = None,
        temperature: float = 0.0,
        **kwargs,
    ):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.model_name = model_name or os.getenv("GEMINI_MODEL") or self.DEFAULT_MODEL
        self.temperature = temperature
        
        # Load specialized accounting system prompt
        if system_prompt_path and Path(system_prompt_path).exists():
            with open(system_prompt_path, "r", encoding="utf-8") as f:
                self.system_prompt = f.read()
        else:
            default_prompt = Path(__file__).parent.parent / "prompts" / "extraction_system_prompt.txt"
            if default_prompt.exists():
                with open(default_prompt, "r", encoding="utf-8") as f:
                    self.system_prompt = f.read()
            else:
                self.system_prompt = "You are a professional accountant. Extract purchase document data according to the JSON schema."

        self._client: Optional[genai.Client] = None

    def _get_client(self) -> genai.Client:
        if self._client is None:
            if not self.api_key:
                raise ValueError(
                    "Gemini API key not found. Please set GEMINI_API_KEY in your .env file "
                    "or pass it to the VLMExtractor constructor."
                )
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def extract_document(
        self,
        pdf_path: Path,
        dpi: int = 200,
        context_notes: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Extracts a scanned or photographed PDF document and returns a complete dictionary
        aligned with the prod.document table and Pydantic models.
        """
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"File not found: {pdf_path}")

        start_time = time.perf_counter()
        sha256 = compute_sha256(pdf_path)
        
        # 1. Render PDF pages to images
        page_images = pdf_to_images(pdf_path, dpi=dpi)
        if not page_images:
            raise ValueError(f"No readable pages found in {pdf_path}")

        # 2. Prepare multimodal content payload
        contents = [self.system_prompt]
        if context_notes:
            contents.append(f"Additional context notes: {context_notes}")

        for page_num, img in page_images:
            contents.append(f"--- Page {page_num} of document '{pdf_path.name}' ---")
            contents.append(img)

        # 3. Call Gemini Developer API with Structured Outputs schema
        client = self._get_client()
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ExtractedDocument,
            temperature=self.temperature,
        )

        max_retries = 4
        parsed_data = {}
        statut_traitement = "echec_vlm"
        erreur_message = None

        for attempt in range(1, max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=self.model_name,
                    contents=contents,
                    config=config,
                )
                raw_text = response.text
                parsed_data = json.loads(raw_text)
                statut_traitement = "extrait"
                erreur_message = None
                break
            except Exception as e:
                erreur_message = str(e)
                # In case of temporary service overload (503 / 429), retry with exponential backoff
                if ("503" in erreur_message or "UNAVAILABLE" in erreur_message or "429" in erreur_message) and attempt < max_retries:
                    wait_sec = 3 * attempt
                    time.sleep(wait_sec)
                    continue
                else:
                    statut_traitement = "echec_vlm"
                    break

        duration_ms = int((time.perf_counter() - start_time) * 1000)

        # 4. Assemble complete ingestion result
        result = {
            "fichier_nom": pdf_path.name,
            "sha256": sha256,
            "nb_pages": len(page_images),
            "source_format": "pdf_scan",
            "statut_traitement": statut_traitement,
            "erreur_message": erreur_message,
            "moteur_extraction": self.model_name,
            "version_moteur_extraction": f"google-genai-{genai.__version__}",
            "date_extraction": datetime.now(timezone.utc).isoformat(),
            "duree_ms": duration_ms,
            "donnees_extraites": parsed_data,
            "json_brut_extraction": parsed_data,
        }

        return result
