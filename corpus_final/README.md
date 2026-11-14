# Corpus AchatClair — version finale (30 dossiers)
- 30 dossiers, une seule version par pièce (BC / BR / facture) : original numérique, original Word (.docx), ou scan simulé (scan_light, scan_medium, photo_hard, mixed).
- `manifest.csv` : version, fichier et empreinte de chaque pièce. Le niveau n'apparaît pas dans le nom du fichier.
- `cases/dossier-XXX/truth.json` : vérité terrain (valeurs, alertes attendues, politique A retenue) ; `hand_traces` ne décrit que les traces de la version présente (champ `version`, `bbox_norm` = [x0,y0,x1,y1] normalisé).
- Dossiers à 5 pièces (S10), 2 pièces (S05, S06) et 4 pièces (S07, doublon) : imposés par le scénario.
- Données synthétiques ; aucun scan physique réel.
