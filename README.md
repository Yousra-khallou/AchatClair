# AchatClair

> **Automated 3-Way Matching Platform** · Purchase Order (`BC`) × Goods Receipt (`BR`) × Supplier Invoice  
> Bimodal AI Extraction (Gemini Text LLM & Gemini Vision VLM) · MinIO S3 · Apache Airflow · PostgreSQL 16 · Streamlit Human-in-the-Loop UI

[![Python](https://img.shields.io/badge/Python-3.11-blue.svg)](https://python.org)
[![Gemini](https://img.shields.io/badge/Google-Gemini_LLM_%26_VLM-orange.svg)](https://ai.google.dev)
[![Airflow](https://img.shields.io/badge/Apache_Airflow-3.1.8-017CEE.svg)](https://airflow.apache.org)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791.svg)](https://postgresql.org)
[![MinIO](https://img.shields.io/badge/MinIO-S3_Storage-C72C48.svg)](https://min.io)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED.svg)](https://docker.com)

> **Core Design Principle:**  
> *"AI extracts. Code verifies. Human validates."*

---

## Architecture Overview

![AchatClair Enterprise Architecture](docs/achatclair_architecture.png)

### How the Pipeline Works
1. **Object Storage Landing Zone (`MinIO S3`)**: Incoming purchase dossiers (`bc.pdf`/`bc.docx`, `br.pdf`, `facture.pdf`, images) land in the `achats-raw` bucket. Ground-truth files (`truth.json`) are strictly excluded at ingestion time.
2. **Event-Driven Orchestration (`Apache Airflow`)**: The `achatclair_minio_trigger` DAG monitors `achats-raw`, enforces a configurable quiet period (`QUIET_SECONDS=120`) so incomplete uploads are never processed prematurely, guarantees SHA-256 idempotency, and tracks latency/token/cost metrics in PostgreSQL (`metrics.*`).
3. **Autonomous Physical Routing (`PyMuPDF`)**: `scripts/vlm/detector.py` inspects every incoming document deterministically (text character count + embedded raster image count) without relying on `manifest.csv`:
   - **Native Path (`NATIF_PUR`, `DOCX` — 69% of corpus)**: Converts clean vector PDFs/DOCX to Markdown and extracts structured JSON via a fast text LLM (`gemini-3.1-flash-lite` by default, or local Ollama via `NATIVE_LLM_PROVIDER=ollama`).
   - **Vision Path (`SCAN_PUR`, `MIXTE`, `IMAGE_BRUTE` — 31% of corpus)**: Rasterizes pages at `200 DPI`, computes binary `SHA-256` digests, and runs multimodal extraction via **Gemini Vision (`gemini-3.5-flash`)** with Pydantic Structured Outputs—capturing Moroccan fiscal IDs (`ICE`, `IF`, `RC`), stamps, signatures, and crossed-out handwritten corrections (`printed` vs. `handwritten`), while enforcing zero prices on Goods Receipts.
4. **Deterministic 3-Way Matching (`Decimal` Arithmetic)**: `achatclair/reconciliation/engine.py` evaluates rules `R01`–`R07` and `F06` with zero probabilistic guessing, including cross-dossier duplicate detection (`R06`) against PostgreSQL.
5. **Two-Schema PostgreSQL Storage (`prod.*` vs `bench.*`)**:
   - `prod.*` (**10 tables**): Stores companies, dossiers, extracted documents (`SHA-256` + raw JSONB), line items, handwritten traces, reconciliation runs, alerts, and human validation decisions.
   - `bench.*` (**5 tables**): Stores isolated ground truth (`truth.json`) for quantitative evaluation (`scripts/compare_bench_prod.py`).
6. **Human Review & Notifications**: **Streamlit** (`ui/app.py`) provides side-by-side document inspection, alert review, and human validation (`prod.validation_humaine`), while `scripts/email_notifications.py` dispatches SMTP alerts for new warning/critical findings.

---

## Corpus & Evaluation Dataset

- **30 purchase dossiers** (`94` documents total) tailored to Moroccan SME purchasing workflows (`MAD` currency, 20% VAT, `ICE` / `IF` / `RC` identifiers):
  - **Splits**: `dev` (`18` dossiers / `54` documents) and `eval_final` (`12` dossiers / `40` documents).
  - **Document Types**: `30` Purchase Orders (`bon_commande`), `31` Goods Receipts (`bon_reception`), `33` Supplier Invoices (`facture`).
  - **Physical Degradation Mix**: `61` digital vector PDFs (`original`), `4` Word files (`original_docx`), `8` `scan_light`, `7` `scan_medium`, `7` `photo_hard`, and `7` `mixed` PDFs (vector text overlaid with bitmap stamps, signatures, or handwritten ink).
  - **15 Realistic Business Scenarios (`S01`–`S14`)**: Nominal cases, unit price discrepancies, overbilling, over-delivery, missing receipts/invoices, duplicate invoices, unordered items, calculation errors, partial deliveries, and missing product references.

---

## Deterministic Reconciliation Rules

| Code | Rule | Severity | Verification Logic |
|---|---|---|---|
| **R01** | Unit Price Discrepancy | `WARNING` | Invoiced unit price differs from Purchase Order unit price (`0.00 MAD` tolerance). |
| **R02** | Quantity Overbilling | `CRITICAL` | Cumulative invoiced quantity exceeds cumulative accepted quantity on Goods Receipts. |
| **R03** | Logistics Over-delivery | `WARNING` | Received quantity on Goods Receipt exceeds ordered quantity on Purchase Order. |
| **R04** | Unordered Item | `CRITICAL` | Item billed or received does not exist on any attached Purchase Order. |
| **R05** | Internal Arithmetic Error | `CRITICAL` | Sum of line amounts $\neq$ Net Total, or Net + VAT $\neq$ Gross Total (`0.05 MAD` tolerance). |
| **R06** | Duplicate Invoice | `CRITICAL` | Matching invoice number + supplier ICE, or identical binary `SHA-256` hash across dossiers. |
| **R07** | Missing Mandatory Document | `CRITICAL` | Missing Purchase Order, Goods Receipt, or Supplier Invoice. |
| **F06** | Missing Product Reference | `INFO` | Document line item has no catalog SKU/reference code. |

---

## Repository Structure

```text
AchatClair/
├── achatclair/                     # Core domain models, 3-way matching engine & MinIO S3 client
│   ├── models/                     # Pydantic v2 domain models (DossierAchat, Document, ReconciliationResult)
│   ├── reconciliation/engine.py    # Deterministic Decimal implementation of R01-R07 & F06
│   └── storage/s3.py               # MinIO Python SDK wrapper (raw & processed buckets)
├── airflow/                        # Event-driven MinIO orchestration
│   ├── dags/
│   │   ├── achatclair_minio_trigger.py # Airflow 3 DAG polling MinIO & running the pipeline
│   │   ├── minio_logic.py          # Quiet period, truth.json exclusion & SHA-256 fingerprint logic
│   │   └── metrics_store.py        # Stores run duration, token usage & API cost in metrics.*
│   └── tests/test_minio_logic.py   # Unit tests for trigger & idempotency logic
├── corpus_final/                   # Evaluation metadata (manifest.csv, splits.json, sample cases)
├── docker/                         # Dockerfiles & PostgreSQL schema initialization
│   ├── airflow/                    # Airflow 3.1.8 image + isolated pipeline virtualenv
│   ├── app/                        # FastAPI service Dockerfile
│   ├── postgres/init.sql           # Initializes prod.* (10 tables) and bench.* (5 tables)
│   └── streamlit/                  # Streamlit dashboard Dockerfile
├── docs/                           # Architecture diagram & documentation screenshots
├── scripts/
│   ├── pipeline_orchestrator.py    # End-to-end orchestrator (MinIO -> Router -> AI -> Matching -> DB)
│   ├── db.py                       # Transactional PostgreSQL persistence helpers
│   ├── run_pipeline.py             # Reconciliation & persistence runner
│   ├── load_bench.py               # Loads ground truth (truth.json) into bench.*
│   ├── compare_bench_prod.py       # P3 SQL benchmark evaluator (prod.* vs bench.*)
│   ├── email_notifications.py      # SMTP alert notifications for new warning/critical alerts
│   ├── sync_minio.py               # CLI helper to push/list/pull dossiers in MinIO
│   ├── upload_test_dossier.py      # Simulates dossier upload to test Airflow triggers
│   ├── LLM/                        # Markdown conversion & Gemini/Ollama text extraction
│   └── vlm/                        # PyMuPDF detector, 200 DPI rasterizer & Gemini VLM extractor
├── ui/app.py                       # Streamlit dashboard (PostgreSQL-backed inspection & validation)
├── docker-compose.yml              # 9-service stack (Postgres, MinIO, API, Streamlit, Airflow 3)
├── .env.example                    # Environment configuration template
└── requirements.txt                # Core Python dependencies
```

---

## Quick Start

### 1. Clone & Configure Environment

```powershell
git clone https://github.com/Yousra-khallou/AchatClair.git
cd AchatClair
cp .env.example .env
```

Edit `.env` and fill in at minimum:
```env
POSTGRES_PASSWORD=your_local_password
MINIO_ROOT_PASSWORD=your_local_password
AIRFLOW_SECRET_KEY=your_long_random_secret
GEMINI_API_KEY=your_google_ai_studio_api_key
GEMINI_MODEL=gemini-3.5-flash

# Native path LLM (Markdown -> JSON)
NATIVE_ENGINE=local
NATIVE_LLM_PROVIDER=gemini
NATIVE_LLM_MODEL=gemini-3.1-flash-lite
```

*(Optional: set `PIPELINE_DRY_RUN=false` in `.env` when ready for Airflow to persist to `prod.*`, and configure `SMTP_*` / `ALERT_EMAIL_RECIPIENTS` for automated alert emails.)*

### 2. Build & Start the Docker Stack

Build the Airflow image first so `achatclair-airflow:local` is available locally for all Airflow services, then start the stack:

```powershell
docker compose build airflow-init
docker compose build api streamlit
docker compose up -d
```

Verify running services:
```powershell
docker compose ps
```

| Service | URL / Port | Credentials / Notes |
|---|---|---|
| **Streamlit Dashboard** | `http://localhost:8501` | Side-by-side document & alert audit UI |
| **Airflow UI** | `http://localhost:8081` | User `admin` (generated password in `/opt/airflow/logs/simple_auth_passwords.json`) |
| **MinIO Console / S3 API** | `http://localhost:9001` / `:9000` | `minioadmin` / `$MINIO_ROOT_PASSWORD` (`achats-raw`, `achats-processed`, `achats-reports`) |
| **FastAPI Docs** | `http://localhost:8000/docs` | Core API endpoints |
| **PostgreSQL 16** | `localhost:5432` | Schemas `prod.*`, `bench.*`, and `metrics.*` |

### 3. Populate MinIO & Load Ground Truth (`bench.*`)

```powershell
# Push dossiers to MinIO 'achats-raw'
python scripts/sync_minio.py push
python scripts/sync_minio.py list

# Load ground truth into PostgreSQL bench.*
python scripts/load_bench.py --host localhost
```

### 4. Run the Pipeline Directly (CLI)

To run `scripts/pipeline_orchestrator.py` using the pre-configured container virtualenv:

```powershell
# Simulation mode (no DB/MinIO writes)
docker run --rm --network achatclair_network --entrypoint=/home/airflow/pipeline-venv/bin/python --env-file .env -v "${PWD}:/opt/airflow/project" -w /opt/airflow/project achatclair-airflow:local -u scripts/pipeline_orchestrator.py --dossier dossier-002 --source minio --host postgres --dry-run

# Production mode (persists JSON to achats-processed and records to PostgreSQL prod.*)
docker run --rm --network achatclair_network --entrypoint=/home/airflow/pipeline-venv/bin/python --env-file .env -v "${PWD}:/opt/airflow/project" -w /opt/airflow/project achatclair-airflow:local -u scripts/pipeline_orchestrator.py --dossier dossier-002 --source minio --host postgres
```

*(If running directly on your host Python environment after `pip install -r docker/airflow/requirements-pipeline.txt`, pass `--host localhost` and set `MINIO_ENDPOINT=localhost:9000`.)*

### 5. Run Benchmark Evaluation (P3: `prod.*` vs `bench.*`)

Compare extracted production records against ground truth and generate `benchmark_db_summary.json` and CSV reports:

```powershell
python scripts/compare_bench_prod.py
```

### 6. Run Tests

```powershell
# Airflow MinIO trigger logic unit tests
python -m pytest airflow/tests/test_minio_logic.py -v

# VLM schema, rasterization & trace handling tests
python scripts/test_vlm_pipeline.py
```
