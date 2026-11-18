# Références manuelles des images

`ground_truth.json` contient une référence par fichier présent dans `image_test/` au moment de l'annotation.

## Règles d'annotation

- Les valeurs sont relevées dans l'image, pas copiées depuis les sorties MinerU ou VLM.
- Les formats de date ambigus restent dans `*_raw`; `*_iso` vaut `null` si le jour/mois ne peut pas être déterminé sans hypothèse.
- Les montants absents de l'image restent `null`; les totaux ne sont pas recalculés pour remplacer une valeur affichée.
- `fields_not_scored` exclut les champs ambigus ou insuffisamment lisibles du calcul de précision.
- `facture3.jpg` est un devis manuscrit ancien. Ses lignes et montants sont laissés non annotés car ils ne sont pas assez lisibles pour servir de vérité terrain fiable.

Ce jeu contient des exemples de démonstration et ne suffit pas, à lui seul, à conclure sur les performances générales du modèle.
