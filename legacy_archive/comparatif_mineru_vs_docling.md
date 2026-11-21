# Benchmark Comparatif OCR : MinerU vs Docling (AchatClair)

Ce rapport compare l'efficacité de **MinerU (SLANet+)** et **Docling (TableFormer)** sur les documents d'achats du projet.

| Document | Temps MinerU (s) | Temps Docling (s) | Tableaux MinerU | Tableaux Docling | Remarques |
|---|---|---|---|---|---|
| `bon-reception1.jpg` | 10.93s | 15.88s | Oui (HTML) | 1 détecté(s) | - |
| `bon-reception2.jpg` | 5.40s | 26.35s | Oui (HTML) | 1 détecté(s) | - |
| `bon_commande1.png` | 4.19s | 12.21s | Oui (HTML) | 1 détecté(s) | - |
| `bon_commande2.jpg` | 5.46s | 18.73s | Oui (HTML) | 1 détecté(s) | - |
| `facture1.png` | 4.49s | 9.03s | Oui (HTML) | 1 détecté(s) | - |
| `facture2.png` | 6.28s | 16.71s | Oui (HTML) | 2 détecté(s) | - |

## Synthèse d'évaluation pour AchatClair

- **MinerU** : Moteur axé sur la vision des documents (ONNX SLANet+). Très performant pour convertir directement les tableaux complexes en balises HTML `<table>`.
- **Docling (IBM)** : Pipeline complet de conversion avec export natif en Markdown, JSON et DataFrames Pandas (`table.export_to_dataframe()`), idéal pour alimenter directement les modèles Pydantic et bases relationnelles.

> **Recommandation pour le Jalon J3** : Définir la politique de routage du Cahier des Charges en sélectionnant le moteur le plus rapide et le plus précis pour chaque type de document.