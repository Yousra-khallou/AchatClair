# AchatClair 🧾
> **Automated 3-Way Matching System** · Purchase Order (BC) × Goods Receipt (BR) × Supplier Invoice  
> Multimodal VLM Ingestion (Gemini 3.5 Flash) · MinIO S3 Object Storage · Decoupled PostgreSQL 16 · Streamlit Human-in-the-Loop UI

[![Python](https://img.shields.io/badge/Python-3.11-blue.svg)](https://python.org)
[![Gemini](https://img.shields.io/badge/Google-Gemini_3.5_Flash-orange.svg)](https://ai.google.dev)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED.svg)](https://docker.com)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791.svg)](https://postgresql.org)
[![MinIO](https://img.shields.io/badge/MinIO-S3_Storage-C72C48.svg)](https://min.io)

> **Core System Principle:**  
> *"AI extracts, code controls, human validates."*

---

## 🏛️ End-to-End System Architecture

```mermaid
flowchart TD
    subgraph S3_Input ["1. Document Landing Zone (MinIO S3)"]
        Raw["Bucket 'achats-raw'\n(30 purchase dossiers: bc.pdf, br.pdf, facture.pdf, docx)"]
    end

    subgraph Router ["2. Autonomous Intelligent Router (PyMuPDF)"]
        Decision{"Document Physical Nature?"}
        Raw -->|"S3 Stream Download"| Decision
        Decision -->|"NATIF_PUR / DOCX (Pure Vector Text)"| NativeExt["Fast Native Extractor\n(PyMuPDF / Vector text parsing)"]
        Decision -->|"SCAN_PUR / MIXTE / IMAGE\n(Crossed-out values, stamps, scans, photos)"| VLMExt["Multimodal VLM Extractor\n(Gemini 3.5 Flash + Accounting Prompt)"]
    end

    subgraph Pivot ["3. Normalization & Intermediate S3 Storage"]
        NativeExt --> Norm["Canonical Pivot Model (DossierAchat)"]
        VLMExt --> Norm
        Norm -->|"JSON Archival"| S3_Out[("Bucket MinIO 'achats-processed'\n(Extracted JSONs for audit & replay)")]
    end

    subgraph Matching ["4. Deterministic 3-Way Matching Engine"]
        Norm --> Engine["ReconciliationEngine\n(Rules R01 to R07 + F06)"]
        Engine --> Alerts["Detected Discrepancies\n(Price delta, quantity mismatches, crossed-out lines, duplicates, VAT)"]
    end

    subgraph DB ["5. Relational Database PostgreSQL 16"]
        Alerts --> SQL_Prod[("Schema prod.* (10 production tables)\n- prod.dossier_achat\n- prod.document & ligne_document\n- prod.rapprochement_execution\n- prod.alerte_controle & alerte_ligne")]
        Truth["Ground Truth (truth.json)"] --> SQL_Bench[("Schema bench.* (5 benchmark tables)\n- bench.dossier_verite\n- bench.piece_verite\n- bench.ligne_verite\n- bench.alerte_attendue")]
    end

    subgraph UI ["6. User Interface & Evaluation"]
        SQL_Prod --> Streamlit["Streamlit UI (Port 8501)\nSide-by-side inspection & human validation"]
        SQL_Prod -.-> Eval["Benchmark Evaluation (P3)\nprod.* vs bench.* comparison (Precision, Recall)"]
        SQL_Bench -.-> Eval
    end
```

---

## 📁 Repository Structure

```
AchatClair/
├── achatclair/                         # Core Application Package (Business Logic & Models)
│   ├── models/                         # Pydantic v2 domain models (PO, Receipt, Invoice, Dossier)
│   ├── reconciliation/                 # Deterministic 3-Way Matching Engine
│   │   └── engine.py                   # Strict arithmetic implementation of rules R01-R07 and F06
│   └── storage/                        # MinIO / S3 Object Storage Interface
│       └── s3.py                       # MinIO S3 Client (upload, download, listing)
│
├── corpus_final/                       # Official Synthetic Evaluation Corpus
│   ├── cases/                          # 30 purchase dossiers (dossier-001 to dossier-030)
│   │   └── dossier-XXX/                # Source PDF files + truth.json
│   ├── manifest.csv                    # Complete catalog of 94 documents with SHA-256 digests
│   └── splits.json                     # Train / Dev / Eval_final partition splits
│
├── docker/                             # Infrastructure and Containerization
│   ├── postgres/                       # PostgreSQL 16
│   │   └── init.sql                    # Full initialization for prod.* and bench.* schemas
│   ├── minio/                          # S3 MinIO Initializer (Python SDK)
│   │   └── create-buckets.py           # Automated creation of the 3 buckets
│   └── streamlit/                      # Streamlit UI Dockerfile
│
├── scripts/                            # Operational Pipeline & Utility Scripts
│   ├── pipeline_orchestrator.py        # 🚀 END-TO-END MASTER PIPELINE ORCHESTRATOR
│   ├── sync_minio.py                   # CLI tool to synchronize dossiers with MinIO S3
│   ├── load_bench.py                   # Ingests 30 ground truth files into bench.* schema
│   ├── extract_vlm.py                  # Standalone autonomous VLM extractor
│   ├── test_vlm_pipeline.py            # Unit & schema tests for VLM extraction
│   ├── prompts/                        # Specialized accounting prompts
│   │   └── extraction_system_prompt.txt # Prompt handling Moroccan fiscal IDs & handwritten ink
│   └── vlm/                            # Multimodal VLM Python package
│       ├── detector.py                 # Autonomous document nature classifier
│       ├── schemas.py                  # Pydantic Structured Outputs schemas
│       ├── extractor.py                # Gemini VLM client with exponential backoff
│       └── converter.py                # High-fidelity PDF rasterizer (PyMuPDF)
│
├── ui/                                 # Human-in-the-Loop Web Interface
│   └── app.py                          # Streamlit application (visual audit & alert review)
│
├── legacy_archive/                     # Archived initial prototypes (MinerU, Docling, Ollama)
├── docker-compose.yml                  # Multi-service stack (Postgres, MinIO, Streamlit)
└── requirements.txt                    # Python runtime dependencies
```

---

## ⚖️ Reconciliation Engine: Deterministic Rules

All controls are executed in strict `Decimal` arithmetic, completely immune to AI hallucinations:

| Rule Code | Control Name | Severity | Business Description |
|---|---|---|---|
| **R01** | **Unit Price Discrepancy** | `WARNING` | Invoice Unit Price $\neq$ Purchase Order Unit Price. *(e.g. dossier-002: 120 MAD vs 140 MAD)* |
| **R02** | **Quantity Overbilling** | `CRITICAL` | Invoiced Quantity $>$ Received and Accepted Quantity on Goods Receipt. |
| **R03** | **Logistics Over-delivery** | `WARNING` | Received Quantity on Receipt $>$ Ordered Quantity on Purchase Order. |
| **R04** | **Unordered Product Line** | `CRITICAL` | Item line present on Invoice or Receipt but absent from Purchase Order. |
| **R05** | **Internal Invoice Inconsistency** | `CRITICAL` | Total Net + VAT $\neq$ Gross Total, or Sum of line items $\neq$ Net Total. |
| **R06** | **Duplicate Invoice Suspicion** | `CRITICAL` | Identical invoice number and supplier ICE, or identical SHA-256 fingerprint. |
| **R07** | **Missing Mandatory Document** | `CRITICAL` | Absence of at least one required piece (PO, Goods Receipt, or Invoice). |
| **F06** | **Missing Product Reference** | `INFO` | Item line missing catalog product code. |

---

## 🚀 Step-by-Step Getting Started Guide

### 1. Clone Repository & Setup Environment

```powershell
# Clone the repository
git clone https://github.com/Yousra-khallou/AchatClair.git
cd AchatClair

# Create and activate a Python virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install project dependencies
pip install -r requirements.txt
```

### 2. Configure Environment Variables (`.env`)

Copy `.env.example` to `.env`:
```powershell
cp .env.example .env
```
Ensure your Gemini API key is provided:
```env
GEMINI_API_KEY=your_google_ai_studio_api_key
GEMINI_MODEL=gemini-3.5-flash
```

---

### 3. Start Docker Infrastructure (PostgreSQL & MinIO S3)

```powershell
# Start database, MinIO object storage, and bucket auto-initialization
docker compose up -d postgres minio minio-init
```

Verify that containers are up and healthy:
```powershell
docker compose ps
```
- **PostgreSQL**: `localhost:5432` (`prod.*` and `bench.*` schemas automatically initialized via `docker/postgres/init.sql`).
- **MinIO S3 API**: `localhost:9000`
- **MinIO Web Console**: `localhost:9001` (login: `minioadmin` / `minioadmin`)
- **Default Buckets**: `achats-raw`, `achats-processed`, `achats-reports`

---

### 4. Upload Purchase Dossiers to MinIO S3 (Landing Zone)

Populate the object storage bucket with the raw incoming documents:
```powershell
# Push all 30 purchase dossiers to MinIO 'achats-raw'
python scripts/sync_minio.py push

# Verify the list of dossiers stored in MinIO
python scripts/sync_minio.py list
```

---

### 5. Load Ground Truth into PostgreSQL (`bench.*`)

Load the 30 annotated benchmark cases into the benchmark relational schema:
```powershell
python scripts/load_bench.py --host localhost
```
*Expected output: 30 dossiers, 94 documents, 158 lines, 61 handwritten traces, and 24 expected alerts loaded.*

---

### 6. Run the End-to-End Pipeline Orchestrator

The [`scripts/pipeline_orchestrator.py`](file:///c:/Users/hp/Desktop/AchatClair/scripts/pipeline_orchestrator.py) script automates the complete pipeline: **MinIO ('achats-raw') $\rightarrow$ Router $\rightarrow$ VLM/Native $\rightarrow$ 3-Way Matching $\rightarrow$ MinIO ('achats-processed') $\rightarrow$ PostgreSQL ('prod.*')**.

#### A. In-Memory Simulation Mode (`--dry-run`):
Inspects, extracts, and computes rules in memory without modifying the database or S3:
```powershell
python scripts/pipeline_orchestrator.py --dossier dossier-002 --source minio --dry-run
```

#### B. Production Run (Full Persistence):
Streams documents from MinIO, extracts content via Gemini Vision, computes 3-way matching rules, uploads extracted JSON to MinIO, and persists relational records to PostgreSQL:
```powershell
python scripts/pipeline_orchestrator.py --dossier dossier-002 --source minio --host localhost
```

---

### 7. Launch the Streamlit Web Interface

```powershell
streamlit run ui/app.py
```
Open **[http://localhost:8501](http://localhost:8501)** in your browser to inspect documents side-by-side, review detected alerts (e.g., R01 on dossier-002), and record human audit validation decisions.

---

### 8. Run Unit & Schema Tests

Validate Pydantic models, handwritten trace handling, and PDF-to-image rasterization:
```powershell
python scripts/test_vlm_pipeline.py
```

---

## 👥 Team Responsibilities

- **Yousra Khallou**: Architecture of the Multimodal VLM Ingestion Pipeline (Google Gemini), Autonomous Scan/Mixed Document Classifier, Crossed-out Values / Handwritten Trace Extraction, MinIO S3 Integration, and Master Pipeline Orchestrator.
- **Amina Dourdi**: Document Image Quality Control (Laplacian blur score, deskewing, resolution checks).
- **Firdawss Elhaddouchi**: Initial VLM Benchmarks and Local Vision LLM Exploration (Ollama).
- **Omaima El Ghalbouni**: Markdown Text Pipeline, PostgreSQL Relational Persistence (`prod.*` / `bench.*`), and Evaluation Benchmark Metrics (P3).
