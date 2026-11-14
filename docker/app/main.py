"""
main.py - API REST FastAPI d'AchatClair pour le traitement et le rapprochement documentaire.
"""

import os
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from achatclair.models import DossierAchat, ReconciliationResult
from achatclair.reconciliation import ReconciliationEngine

app = FastAPI(
    title="AchatClair API",
    description="API de traitement OCR, gestion documentaire et rapprochement 3-Way Matching.",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

engine = ReconciliationEngine()


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "AchatClair Core API",
        "environment": os.getenv("ENVIRONMENT", "development")
    }


@app.get("/cases")
def list_available_cases():
    cases_dir = Path("corpus/cases")
    if not cases_dir.exists():
        return {"cases": []}
    cases = []
    for f in sorted(cases_dir.iterdir()):
        if f.is_dir() and (f / "truth.json").exists():
            cases.append(f.name)
    return {"total": len(cases), "cases": cases}


@app.post("/reconcile/{case_id}", response_model=ReconciliationResult)
def reconcile_case(case_id: str):
    case_path = Path("corpus/cases") / case_id / "truth.json"
    if not case_path.exists():
        raise HTTPException(status_code=404, detail=f"Dossier '{case_id}' non trouvé.")
    
    dossier = DossierAchat.from_truth_json(case_path)
    result = engine.reconcile(dossier)
    return result

