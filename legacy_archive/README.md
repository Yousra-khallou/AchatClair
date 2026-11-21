# Archive des Tests et Prototypes Préliminaires (AchatClair)

Ce répertoire regroupe les scripts d'exploration, benchmarks initiaux et données de test réalisés au début du projet sur le jeu préliminaire de 7 images (`image_test/`).

> [!NOTE]
> **Pourquoi cette archive ?**  
> Les tests ci-dessous ont servi d'étude de faisabilité comparative (MinerU, Docling, Ollama) avant la mise en place du pipeline officiel basé sur :
> - Le **corpus complet de 30 dossiers** (`corpus_final/`, 94 pièces).
> - Le **modèle de données PostgreSQL relationnel** `prod` + `bench` (`docker/postgres/init.sql`).
> - Le **module d'ingestion multimodale structurée** (`scripts/extract_vlm.py`).

---

## Contenu de l'Archive

### 1. Scripts OCR préliminaires
- `test_mineru_ocr.py` : Premier banc d'essai d'extraction avec MinerU.
- `test_docling_ocr.py` : Premier banc d'essai avec Docling.
- `compare_ocr_engines.py` : Comparaison initiale temps/sortie entre MinerU et Docling.
- `comparatif_mineru_vs_docling.md` : Tableau synthétique des premières mesures.
- `minerua_dvanced_notes.md` : Notes sur la configuration de MinerU.

### 2. Scripts VLM & Qualité préliminaires
- `test_vlm.py` : Tests d'extraction en texte libre avec un modèle vision Ollama local.
- `benchmark_vlm.py` : Mesure de couverture textuelle sur les 7 images de test.
- `test_image_quality.py` : Analyse de qualité d'image (flou laplacien, skew, résolution).
- `rapport_qualite_images.json` : Sortie JSON de l'analyse qualité.

### 3. Jeux de données et sorties intermédiaires
- `image_test/` : Les 7 images prototypes (`bon_commande1`, `facture1`, etc.).
- `ground_truth/` : Vérité terrain textuelle pour les 7 images de test.
- `mineru_output/` & `mineru_advanced_output/` : Résultats bruts des tests MinerU.
- `docling_output/` : Résultats bruts des tests Docling.
- `vlm_output_proto/` : Résultats bruts des tests Ollama.
- `notebooks/` : Notebooks Jupyter d'expérimentation.
- `AchatClair_Rapport.pdf` : Première ébauche de rapport (10 nov. 2026).
