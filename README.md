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
├── requirements.txt         # Dépendances du projet
├── test_mineru_ocr.py       # Script d'exécution et de test du moteur OCR
└── README.md
```

---

## 🛠️ Utilisation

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

## 📊 Résultats des tests d'extraction — Tier `basic` (SLANet+)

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

