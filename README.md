# AchatClair - Automatisation documentaire & Rapprochement 3-Way Matching

Projet d'ingénierie des données pour le rapprochement intelligent des commandes (BC), des réceptions (BR) et des factures fournisseurs.

---

## 🚀 Moteur OCR : MinerU (OpenDataLab)

Le moteur **MinerU** (version 4.2.0) est configuré et testé sur l'ensemble des images de test fournies dans `image_test/`.

### Comprendre les modes ("tiers") de MinerU pour les tableaux

| Tier | Moteurs utilisés | Comportement sur les Tableaux | Performances CPU |
|---|---|---|---|
| **`flash`** | OCR léger + layout sans modèle dédié | **Non recommandé pour les tableaux** : Le texte est extrait sous forme de bloc de code brut ```` sans colonnes ni balises. | Ultra rapide (~5-8s) |
| **`basic`** *(Recommandé)* | ONNX + SLANet+ + PP-LCNet + UNet | **Idéal pour extraire les tableaux structurés** : Détecte les bordures, sépare les cellules `<td>` et génère de vrais tableaux Markdown / HTML `<table>`. | Rapide (~4-10s) |
| **`standard`** | Modèles légers + Vision-Language Model (VLM Qwen2-VL) | **Haute fidélité sémantique** : Reconstitution fine des tableaux complexes / sans bordure avec un VLM. | Lourd sur CPU (~35-40s) |

### 1. Structure du projet

```
AchatClair/
├── .venv/                   # Environnement virtuel Python dédié
├── image_test/              # Images de test (BC, BR, Factures)
│   ├── bon-reception1.jpg
│   ├── bon-reception2.jpg
│   ├── bon_commande1.png
│   ├── bon_commande2.jpg
│   ├── facture1.png
│   └── facture2.png
├── mineru_output/           # Résultats extraits par MinerU
│   ├── *.md                 # Texte structuré en Markdown
│   ├── *.json               # Blocs, coordonnées et métadonnées JSON
│   └── rapport_synthese.json # Rapport récapitulatif
├── docling_output/          # Résultats extraits par Docling (IBM)
│   ├── *.md                 # Texte et tableaux structurés en Markdown
│   ├── *.json               # Export JSON Docling complet
│   ├── *.csv                # Tables extraites directement en DataFrames CSV
│   └── rapport_synthese_docling.json # Rapport récapitulatif Docling
├── requirements.txt         # Dépendances du projet (mineru, docling, pandas, etc.)
├── test_mineru_ocr.py       # Script d'exécution et de test du moteur MinerU
├── test_docling_ocr.py      # Script d'exécution et de test du moteur Docling
├── compare_ocr_engines.py   # Script de benchmark comparatif MinerU vs Docling
└── README.md
```

---

## 🛠️ Utilisation

### Essai VLM local sur une facture image

Le script `test_vlm.py` envoie directement l’image à un modèle vision-langage local via Ollama ; aucune clé API n’est nécessaire. Le modèle est configurable dans `.env` (ne pas committer ce fichier). Par défaut, l’essai utilise `qwen3-vl:2b-instruct`, modèle à poids ouverts sous Apache 2.0 (environ 1,9 Go dans Ollama). Cette version du modèle nécessite Ollama 0.12.7 ou plus récent.

1. Installer ou lancer Ollama, puis télécharger le modèle une seule fois :
   ```powershell
   ollama pull qwen3-vl:2b-instruct
   ```
2. Le fichier `.env` local est déjà préparé ; s’il manque, copier `.env.example` vers `.env`. Modifier `VLM_MODEL` si besoin.
3. Lancer une image déjà présente dans `image_test/` :
   ```powershell
   python test_vlm.py image_test/facture1.png
   ```
   Pour essayer une autre image (PNG/JPG/WEBP), la placer dans `image_test/` et passer son chemin au script.

Les résultats sont écrits dans `vlm_output/` (JSON si la réponse est un JSON valide, sinon TXT), avec un fichier de métadonnées indiquant le modèle et le temps. Comparez les valeurs avec l’image à la main, surtout les montants, et notez séparément les lectures imprimées et manuscrites. Le modèle peut se tromper ; ne traitez pas sa sortie comme une validation comptable.

### Benchmark VLM sur toutes les images référencées

Lancer dans le terminal du projet :
```powershell
python benchmark_vlm.py
```

Le script utilise le même prompt que `test_vlm.py`, traite séquentiellement toutes les images de `ground_truth/ground_truth.json` et sauvegarde sa progression après chaque image. Il crée `benchmark_output/benchmark_results.json` (réponses et comparaisons détaillées), `comparison.csv` (présence de chaque valeur de référence dans la sortie) et `summary.md` (temps, types reconnus et valeurs absentes). Le traitement peut prendre plusieurs minutes.

La sortie actuelle du VLM est une transcription libre. Le pourcentage du résumé signifie donc « valeur de référence repérée quelque part dans la transcription », et ne garantit pas que la valeur est associée au bon champ ou à la bonne ligne. Le script ne détecte pas automatiquement les valeurs inventées; relisez les réponses, surtout les nombres et les lignes de tableau, avant de conclure.

Une image d’exemple de facture avec annotations manuscrites est disponible sur [la page de démonstration Rillion](https://www.rillion.com/finance-tools/automated-invoice-scanning-ocr-tool/). Téléchargez-la depuis votre navigateur et enregistrez-la dans `image_test/` avant le test. Vérifiez les conditions de réutilisation de l’image si vous la publiez dans le dépôt.

### Activation de l'environnement virtuel

Dans un terminal PowerShell :
```powershell
.\.venv\Scripts\Activate.ps1
```

### Lancement du test MinerU OCR

Pour exécuter l'extraction sur l'ensemble du dossier `image_test/` :
```powershell
python test_mineru_ocr.py
```

Options disponibles :
```powershell
python test_mineru_ocr.py --help
# Options :
#   -i, --input-dir    Dossier des images d'entrée (défaut : image_test)
#   -o, --output-dir   Dossier de sortie (défaut : mineru_output)
#   -t, --tier         Niveau de parsing (flash, basic, standard, advanced)
#   -v, --verbose      Mode verbeux / debug
```

---

### Lancement du test Docling OCR (IBM)

Docling extrait le texte, reconstruit la structure des tableaux avec TableFormer et exporte nativement en Markdown, JSON et DataFrames CSV.

1. Installer Docling dans votre environnement :
```powershell
pip install -r requirements.txt
```

2. Exécuter le test Docling sur `image_test/` :
```powershell
python test_docling_ocr.py
```

Options disponibles pour Docling :
```powershell
python test_docling_ocr.py --help
# Options :
#   -i, --input-dir     Dossier des documents (défaut : image_test)
#   -o, --output-dir    Dossier de sortie (défaut : docling_output)
#   --ocr-engine        Moteur OCR (rapidocr, easyocr, tesseract)
#   --fast-tables       Mode rapide pour les tableaux (défaut : accurate)
#   -v, --verbose       Mode verbeux / debug
```

---

### Lancement du Benchmark Comparatif (MinerU vs Docling)

Pour comparer automatiquement les performances des deux moteurs (temps d'exécution, tableaux détectés, structure) :
```powershell
python compare_ocr_engines.py
```

Le script génère également le rapport complet dans `comparatif_mineru_vs_docling.md`.

---

## 📊 Résultats des tests d'extraction — MinerU vs Docling

> [!TIP] Le tier **`basic`** est le meilleur compromis pour vos documents d'achats : il active les modèles ONNX `SLANet+` + `PP-LCNet` dédiés aux tableaux, tourne entièrement en local sur CPU, et génère de vrais `<table>` HTML avec cellules séparées — contrairement à `flash` qui produit du texte brut.

| Document | Type | Temps (`basic`) | Blocs | Tableau extrait ✅ |
|---|---|---|---|---|
| `bon-reception1.jpg` | Bon de Réception | ~10.9s | 1 | ✅ Tableau HTML 6 colonnes : Codes / Désignations / Qté cmd / Qté livrées / Restant / Observations — 4 lignes d'articles + totaux |
| `bon-reception2.jpg` | Bon de Réception | ~5.4s | 21 | ✅ Tableau Markdown Réf. produit / Description / Quantité / Unité + tableau récapitulatif BL (N°, Date, Client…) |
| `bon_commande1.png` | Bon de Commande | ~4.2s | 11 | ✅ Tableau HTML 8 colonnes : N° / Désignation / Qté / PU HT / Total HT / TVA / Montant TVA / TTC — Total 187,00 € |
| `bon_commande2.jpg` | Bon de Commande | ~5.5s | 23 | ✅ Tableau HTML 6 colonnes : Article / Quantité / Prix unitaire HT / TVA 20% / Total HT / TTC — Total TTC 1 320 € |
| `facture1.png` | Facture | ~4.5s | 15 | ✅ Tableau HTML 4 colonnes : Description / Prix / Quantité / Total — 6 prestations, TVA 20% (930 €), Total (5 580 €) |
| `facture2.png` | Facture | ~6.3s | 11 | ✅ Tableau HTML 5 colonnes : Descriptif / Base de calcul / Qté / Montant — 7 postes, Total HT 15 000 €, TTC 18 000 € |

### Comparaison `flash` vs `basic`

| Critère | `flash` | `basic` |
|---|---|---|
| Tableaux | ❌ Bloc de code brut sans colonnes | ✅ HTML `<table>` avec `<td>` par cellule |
| Vitesse CPU | ⚡ 5–8s/image | 🟡 4–11s/image |
| Modèles supplémentaires | Aucun | SLANet+, PP-LCNet, UNet |
| Recommandé pour AchatClair | ❌ | ✅ |



---

## 🐳 Architecture Conteneurisée (Docker Compose)

Le projet s'exécute avec une architecture multi-conteneurs conforme au cahier des charges (§ 4) :

```powershell
# 1. Vérifier le fichier d'environnement
# (Pré-configuré dans .env)

# 2. Démarrer tous les services conteneurisés
docker compose up -d

# 3. Vérifier les services actifs
docker compose ps
```

| Service | Port Local | Rôle |
|---|---|---|
| **Streamlit UI** | `8501` | Interface utilisateur de rapprochement et validation humaine |
| **API FastAPI** | `8000` | Moteur de contrôle, extraction et endpoints de rapprochement |
| **PostgreSQL 16** | `5432` | Base de données relationnelle et audit |
| **MinIO Console** | `9001` | Console web du stockage objet S3 (`achats-raw`, `achats-processed`, `achats-reports`) |
| **MinIO API** | `9000` | Endpoint S3 |
