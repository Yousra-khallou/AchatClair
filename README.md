# AchatClair - Automatisation Documentaire & Rapprochement 3-Way Matching

Système intelligent de contrôle, d'audit et de rapprochement à trois voies (3-Way Matching) entre **Bons de Commande (BC)**, **Bons de Réception (BR)** et **Factures Fournisseurs**.

> **Principe directeur du projet :**  
> *"L'IA extrait, le code contrôle, l'humain valide."*

---

## 🏛️ Architecture du Système

```
                              Pièces d'Achat Entrantes
                    (PDF Numériques, Scans dégradés, Photos)
                                       │
                                       ▼
                     [1. Routeur & Détecteur Autonome]
                         (scripts/vlm/detector.py)
                                       │
            ┌──────────────────────────┴──────────────────────────┐
            ▼                                                     ▼
    🟢 PDF Natif Vectoriel                                🔴 Scan Pur / Mixte
  (65 pièces du corpus)                                 (29 pièces du corpus)
            │                                                     │
            ▼                                                     ▼
  Ingestion Native Rapide                               Extraction Multimodale
    (PyMuPDF / pdfplumber)                               (Gemini VLM Structuré)
            │                                                     │
           LLM                                                    │
            │                                                     │
            └──────────────────────────┬──────────────────────────┘
                                       │
                                       ▼
                       [2. Schéma PostgreSQL Découplé]
                          (docker/postgres/init.sql)
                       ├── Schéma prod  (10 tables de production)
                       └── Schéma bench (5 tables de vérité terrain)
                                       │
                                       ▼
                    [3. Moteur Déterministe 3-Way Matching]
                     (achatclair/reconciliation/engine.py)
                    Contrôle des règles : R01 à R07 + F06
                                       │
                                       ▼
                     [4. Interface de Contrôle & Audit]
                                (ui/app.py)
                   Visualisation côte-à-côte & validation humaine
```

---

## 📁 Structure du Répertoire

```
AchatClair/
├── achatclair/                         # Cœur applicatif (Logique Métier & Modèles)
│   ├── models/                         # Modèles de données Pydantic v2 (BC, BR, Facture, Dossier)
│   └── reconciliation/                 # Moteur déterministe 3-Way Matching (R01-R07, F06)
│       └── engine.py                   # Implémentation stricte des règles arithmétiques
│
├── corpus_final/                       # Corpus synthétique officiel d'évaluation
│   ├── cases/                          # 30 dossiers d'achats (dossier-001 à dossier-030)
│   │   └── dossier-XXX/                # Pièces PDF + truth.json
│   ├── manifest.csv                    # Inventaire complet des 94 pièces (versions, empreintes SHA-256)
│   ├── splits.json                     # Répartition train / dev / test
│   └── README.md                       # Documentation détaillée du corpus
│
├── docker/                             # Infrastructure et conteneurisation
│   ├── postgres/                       # Base relationnelle PostgreSQL 16
│   │   └── init.sql                    # Initialisation complète des schémas prod & bench
│   ├── minio/                          # Stockage objet S3 pour pièces archivées
│   └── streamlit/                      # Image de l'IHM
│
├── scripts/                            # Scripts de production et utilitaires
│   ├── extract_vlm.py                  # Script principal d'ingestion VLM avec auto-détection
│   ├── test_vlm_pipeline.py            # Tests unitaires et d'intégrité du pipeline VLM
│   ├── prompts/                        # Prompts d'extraction spécialisés
│   │   └── extraction_system_prompt.txt # Consignes comptables et gestion des ratures manuscrites
│   └── vlm/                            # Module multimodal Python
│       ├── detector.py                 # Détecteur automatique de scans / documents mixtes
│       ├── schemas.py                  # Schémas de sortie typés (Structured Outputs Pydantic)
│       ├── extractor.py                # Client Gemini VLM avec retry exponentiel (503/429)
│       └── converter.py                # Rendu PDF vers images matricielles (PyMuPDF)
│
├── ui/                                 # Interface utilisateur de validation humaine
│   └── app.py                          # Application Streamlit (comparaison visuelle & alertes)
│
├── vlm_output/                         # Résultats d'ingestion structurés prêts pour la base
│   └── dossier-XXX/                    # Sorties JSON d'extraction et d'audit
│
├── legacy_archive/                     # Archives des prototypes initiaux (MinerU, Docling, Ollama)
├── docker-compose.yml                  # Orchestration multi-services (Postgres, MinIO, Streamlit)
├── requirements.txt                    # Dépendances Python
├── .env.example                        # Modèle de variables d'environnement
├── README.md                           # Documentation générale du projet
└── AchatClair_Rapport_Modele_Donnees.pdf # Rapport complet d'architecture de données
```

---

## 🗄️ Modèle de Données PostgreSQL

Le système s'appuie sur une séparation stricte entre **Production** et **Banc de Test (Bench)** :

* **Schéma `prod` (10 tables)** : Base opérationnelle de l'entreprise.
  - `prod.entreprise` : Répertoire des tiers marocains (ICE, IF, RC).
  - `prod.dossier_achat` : Regroupement métier par affaire/commande (`reference_dossier`).
  - `prod.document` : Pièces (BC, BR, Facture), hash SHA-256, statut d'extraction et `json_brut_extraction` (JSONB) pour audit et rejeu.
  - `prod.ligne_document` : Lignes d'articles et prestations avec distinction stricte des quantités (`quantite_commandee`, `quantite_recue` imprimée, `quantite_facturee`).
  - `prod.trace_manuscrite` : Dissociation chirurgicale des ratures, tampons et visas manuscrits (`valeur_imprimee` vs `valeur_manuscrite`).
  - `prod.rapprochement_execution`, `prod.alerte_controle`, `prod.alerte_ligne`, `prod.validation_humaine`.

* **Schéma `bench` (5 tables)** : Base de mesure et vérité terrain (Ground Truth).
  - `bench.dossier_verite`, `bench.piece_verite`, `bench.ligne_verite`, `bench.trace_verite`, `bench.alerte_attendue`.
  - Jointure univoque avec la production via `reference_dossier = case_id` et le nom physique du fichier.

---

## ⚖️ Moteur de Rapprochement : Règles Déterministes

Le moteur implémente les contrôles de conformité en calculs `Decimal` stricts :

| Règle | Nom du Contrôle | Sévérité | Description |
|---|---|---|---|
| **R01** | Écart de Prix Unitaire | `WARNING` | Prix unitaire Facture $\neq$ Prix unitaire Bon de Commande. |
| **R02** | Sur-facturation de Quantité | `CRITICAL` | Quantité facturée $>$ Quantité réceptionnée et acceptée. |
| **R03** | Sur-réception Logistique | `WARNING` | Quantité livrée sur BR $>$ Quantité commandée sur BC. |
| **R04** | Produit Non Commandé | `CRITICAL` | Ligne présente sur Facture mais absente du Bon de Commande. |
| **R05** | Cohérence Interne Facture | `CRITICAL` | Total HT + TVA $\neq$ Total TTC, ou Somme des lignes $\neq$ Total HT. |
| **R06** | Suspicion de Doublon | `CRITICAL` | Même numéro de facture et même ICE fournisseur déjà enregistrés. |
| **R07** | Pièce Manquante | `CRITICAL` | Absence d'au moins un document obligatoire (BC, BR ou Facture). |
| **F06** | Ambiguïté Réf. Commande | `WARNING` | Numéro de bon de commande absent ou illisible sur la facture. |

---

## 🚀 Guide de Démarrage Rapide

### 1. Installation de l'environnement

```powershell
# Cloner le dépôt
git clone https://github.com/Yousra-khallou/AchatClair.git
cd AchatClair

# Créer et activer l'environnement virtuel
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Installer les dépendances
pip install -r requirements.txt
```

### 2. Configuration des variables d'environnement

Copiez `.env.example` en `.env` et renseignez votre clé Gemini pour le VLM :
```bash
cp .env.example .env
```
Ajoutez dans `.env` :
```env
GEMINI_API_KEY=votre_cle_api_google_ai_studio
GEMINI_MODEL=gemini-3.5-flash
```

### 3. Lancer la stack PostgreSQL & MinIO (Docker)

```powershell
docker-compose up -d postgres minio
```
* PostgreSQL s'initialise automatiquement avec les schémas `prod` et `bench` via `docker/postgres/init.sql`.

### 4. Lancer l'ingestion VLM sur les pièces non natives

Le script inspecte automatiquement les fichiers et ne traite que les scans/photos :

```powershell
# Mode simulation (vérifie l'auto-détection sans appel API)
python scripts/extract_vlm.py --dry-run

# Extraire un dossier précis (ex: dossier-002 ou dossier-011 avec rature)
python scripts/extract_vlm.py --dossier dossier-002

# Extraire un fichier PDF spécifique arbitraire
python scripts/extract_vlm.py --pdf chemin/vers/document.pdf
```

### 5. Lancer l'interface Streamlit

```powershell
streamlit run ui/app.py
```
Ouvrez votre navigateur à l'adresse `http://localhost:8501` pour auditer les dossiers et visualiser les alertes.

---

## 🧪 Tests Unitaires

Pour valider l'intégrité des modèles Pydantic, la gestion des ratures manuscrites et la conversion PDF :
```powershell
python scripts/test_vlm_pipeline.py
```

---

## 📦 Historique & Prototypes

Les explorations préliminaires d'OCR local (MinerU, Docling, Ollama) ont été archivées dans [legacy_archive/](file:///c:/Users/hp/Desktop/AchatClair/legacy_archive/) avec leur documentation dédiée.
