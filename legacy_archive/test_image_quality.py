"""
=============================================================================
Module de Qualification et Contrôle Qualité d'Image en Amont (AchatClair)
=============================================================================
Ce script évalue la "complexité physique" d'un document avant l'OCR :
1. Test de Résolution & Dimensions (DPI / Mégapixels)
2. Test de Flou (Blur Detection via la Variance du Laplacien)
3. Test d'Inclinaison (Skew Angle / Rotation)
4. Test de Contraste et Exposition (Lisibilité des caractères)
5. Test de Mise en Page Légère (LiteParse / Layout Region Detection)

Conforme à la Section 3.1 & 5.1 du Cahier des Charges :
Permet au routeur de décider automatiquement :
-> Document NET et DROIT  => OCR local (Docling / MinerU) suffisant (0 MAD)
-> Document FLOU, BIAIS ou COMPLEXE => Routage vers VLM
=============================================================================
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
from PIL import Image

# Import conditionnel d'OpenCV
try:
    import cv2
    OPENCV_AVAILABLE = True
except ImportError:
    OPENCV_AVAILABLE = False

# Import conditionnel de LiteParse (LlamaIndex)
try:
    from liteparse import LiteParse
    LITEPARSE_AVAILABLE = True
except ImportError:
    LITEPARSE_AVAILABLE = False


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


# =============================================================================
# TEST 1 : RÉSOLUTION ET DIMENSIONS (DPI / MÉGAPIXELS)
# =============================================================================
def test_resolution(image_path: Path) -> Dict[str, Any]:
    """
    Explication du Test 1 :
    -----------------------
    Pour qu'un OCR lise correctement des petits caractères comptables (prix en police 8pt,
    virgules, zéros), l'image doit avoir une densité de pixels suffisante :
    - Idéal : 300 DPI ou au moins 1500 x 2000 pixels (~3 Mégapixels).
    - Critique : < 800 x 600 pixels (< 0.5 Mégapixel). Les zéros et les huit se confondent.
    """
    with Image.open(image_path) as img:
        width, height = img.size
        dpi = img.info.get("dpi", (None, None))
        dpi_val = int(dpi[0]) if dpi and dpi[0] else None

    megapixels = round((width * height) / 1_000_000, 2)

    if width < 800 or height < 600 or megapixels < 0.5:
        verdict = "CRITIQUE (Trop petite pour OCR fin)"
        est_suffisant = False
    elif megapixels < 1.2:
        verdict = "MOYEN (Risque sur les petites polices)"
        est_suffisant = True
    else:
        verdict = "OPTIMAL (Résolution idéale pour OCR)"
        est_suffisant = True

    return {
        "dimensions": f"{width}x{height}",
        "megapixels": megapixels,
        "dpi": dpi_val if dpi_val else "Non spécifié",
        "verdict_resolution": verdict,
        "resolution_suffisante": est_suffisant,
    }


# =============================================================================
# TEST 2 : DÉTECTION DU FLOU (VARIANCE DU LAPLACIEN)
# =============================================================================
def test_flou(image_path: Path, seuil_flou: float = 100.0) -> Dict[str, Any]:
    """
    Explication du Test 2 :
    -----------------------
    Le filtre Laplacien calcule les dérivées secondes de l'intensité lumineuse.
    - Une image NETTE présente des contours très marqués (passage brutal du noir au blanc)
      => La variance des valeurs du Laplacien est ÉLEVÉE (> 200).
    - Une image FLOUE (flou de bougé smartphone, mauvais focus) a des transitions douces
      => La variance est FAIBLE (< 100).
    Conséquence : Si l'image est floue, l'OCR va rater des chiffres -> Le VLM est obligatoire.
    """
    if OPENCV_AVAILABLE:
        img_gray = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
        laplacian = cv2.Laplacian(img_gray, cv2.CV_64F)
        score_variance = float(laplacian.var())
    else:
        img_pil = Image.open(image_path).convert("L")
        arr = np.array(img_pil, dtype=np.float64)
        kernel = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float64)
        from scipy.signal import convolve2d
        lap = convolve2d(arr, kernel, mode="valid")
        score_variance = float(lap.var())

    score_arrondi = round(score_variance, 2)

    if score_variance < seuil_flou:
        verdict = "FLOU ⚠️ (Contraste de contours insuffisant -> VLM requis)"
        est_net = False
    elif score_variance < 250.0:
        verdict = "ACCEPTABLE (Légèrement doux mais lisible)"
        est_net = True
    else:
        verdict = "TRÈS NET ✅ (Contours nets, parfait pour OCR)"
        est_net = True

    return {
        "score_variance_laplacien": score_arrondi,
        "seuil_utilise": seuil_flou,
        "est_net": est_net,
        "verdict_flou": verdict,
    }


# =============================================================================
# TEST 3 : DÉTECTION DE L'INCLINAISON (SKEW ANGLE / ROTATION)
# =============================================================================
def test_inclinaison(image_path: Path, seuil_angle_degres: float = 5.0) -> Dict[str, Any]:
    """
    Explication du Test 3 :
    -----------------------
    Un document scanné ou photographié en biais (angle > 5°) pose problème :
    les cases d'un tableau ne sont plus horizontales, ce qui peut mélanger
    les lignes lors du découpage par TableFormer.
    
    Méthode :
    1. On binarise l'image pour isoler le texte (noir sur blanc).
    2. On extrait les coordonnées de tous les pixels de texte non nuls.
    3. On calcule le rectangle orienté minimum (minAreaRect) qui englobe le texte.
    4. L'angle de ce rectangle indique le degré de rotation du document.
    """
    angle = 0.0

    if OPENCV_AVAILABLE:
        img_gray = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
        _, thresh = cv2.threshold(img_gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        pts = cv2.findNonZero(thresh)
        if pts is not None:
            rect = cv2.minAreaRect(pts)
            raw_angle = rect[-1]
            if raw_angle < -45:
                angle = -(90 + raw_angle)
            elif raw_angle > 45:
                angle = 90 - raw_angle
            else:
                angle = -raw_angle
    else:
        angle = 0.0

    angle_arrondi = round(float(angle), 2)
    est_droit = abs(angle_arrondi) <= seuil_angle_degres

    if abs(angle_arrondi) <= 1.5:
        verdict = "PARFAITEMENT DROIT ✅ (Angle < 1.5°)"
    elif abs(angle_arrondi) <= seuil_angle_degres:
        verdict = "LÉGÈREMENT EN BIAIS (Acceptable pour l'OCR)"
    else:
        verdict = f"TRÈS INCLINÉ ⚠️ (Angle {angle_arrondi}° > {seuil_angle_degres}° -> Redressement ou VLM)"

    return {
        "angle_inclinaison_degres": angle_arrondi,
        "est_droit": est_droit,
        "verdict_inclinaison": verdict,
    }


# =============================================================================
# TEST 4 : CONTRASTE ET EXPOSITION (LUMINOSITÉ)
# =============================================================================
def test_contraste(image_path: Path) -> Dict[str, Any]:
    """
    Explication du Test 4 :
    -----------------------
    Mesure si le document a un bon contraste entre le texte et le fond :
    - Écart-type élevé (> 40) : Bon contraste noir/blanc.
    - Écart-type faible (< 25) : Document grisâtre, sous-exposé ou délavé.
    """
    with Image.open(image_path).convert("L") as img:
        stat_arr = np.array(img, dtype=np.float32)
        mean_lum = float(np.mean(stat_arr))
        std_lum = float(np.std(stat_arr))

    if std_lum < 25.0:
        verdict = "CONTRASTE FAIBLE ⚠️ (Document gris ou délavé)"
        bon_contraste = False
    elif mean_lum < 80.0:
        verdict = "TROP SOMBRE ⚠️ (Photo sous-exposée avec ombres)"
        bon_contraste = False
    else:
        verdict = "BON CONTRASTE ✅ (Texte bien détaché du fond)"
        bon_contraste = True

    return {
        "luminosite_moyenne": round(mean_lum, 1),
        "ecart_type_contraste": round(std_lum, 1),
        "bon_contraste": bon_contraste,
        "verdict_contraste": verdict,
    }


# =============================================================================
# TEST 5 : ANALYSE DE MISE EN PAGE & ZONES (LITEPARSE / LAYOUT DETECTION)
# =============================================================================
def test_liteparse_layout(image_path: Path) -> Dict[str, Any]:
    """
    Explication du Test 5 (LiteParse & Layout Detection) :
    -------------------------------------------------------
    Ce test détecte le nombre de zones de texte indépendantes et la complexité spatiale.
    - Document simple : mise en page linéaire (en-tête en haut, tableau au centre, totaux en bas).
    - Document complexe : multiples zones éclatées, encarts latéraux, tampons, annotations manuscrites.

    Méthode :
    1. Si LiteParse (LlamaIndex) est installé, il extrait la grille spatiale des blocs.
    2. Sinon, le script utilise une analyse morphologique OpenCV (dilatation + contours de blocs)
       pour segmenter la page en macro-zones sans alourdir le système.
    """
    nb_zones = 0
    moteur_utilise = "OpenCV Morphologie (Fallback)"
    zones_fragmentees = False

    if LITEPARSE_AVAILABLE:
        try:
            moteur_utilise = "LiteParse (LlamaIndex)"
            parser = LiteParse()
            parsed = parser.parse(str(image_path))
            if parsed.pages:
                nb_zones = len(parsed.pages[0].text_items)
            else:
                nb_zones = 1
        except Exception as e:
            logging.warning("LiteParse a échoué sur %s : %s. Utilisation du fallback OpenCV.", image_path.name, e)
            nb_zones = 0

    if nb_zones == 0 and OPENCV_AVAILABLE:
        # Analyse morphologique rapide : fusionner les lettres proches en gros blocs de paragraphes
        img_gray = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
        _, thresh = cv2.threshold(img_gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        
        # Dilatation rectangulaire horizontale pour lier les mots d'une même ligne
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 9))
        dilated = cv2.dilate(thresh, kernel, iterations=2)
        
        # Trouver les contours des gros blocs
        contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        # Filtrer les petits bruits de poussière (< 100 pixels)
        blocs_valides = [c for c in contours if cv2.contourArea(c) > 400]
        nb_zones = len(blocs_valides)
        moteur_utilise = "OpenCV Morphologie (Détection de Blocs)"

    # Interprétation de la complexité de mise en page :
    # Une facture standard a généralement entre 4 et 12 zones (titre, vendeur, client, tableau, totaux, pied).
    # Si > 18 zones : texte très éparpillé, tampons, notes manuscrites -> Complexe
    if nb_zones > 20:
        verdict = f"MISE EN PAGE TRÈS FRAGMENTÉE ⚠️ ({nb_zones} blocs détectés -> Risque de perte de contexte)"
        zones_fragmentees = True
    elif nb_zones < 3:
        verdict = f"MISE EN PAGE TRÈS PAUVRE ({nb_zones} bloc(s) -> Possible scan illisible ou un seul bloc compact)"
        zones_fragmentees = False
    else:
        verdict = f"MISE EN PAGE STANDARD ✅ ({nb_zones} blocs détectés, flux linéaire standard)"
        zones_fragmentees = False

    return {
        "moteur_analyse": moteur_utilise,
        "nombre_zones_detectees": nb_zones,
        "est_fragmentee": zones_fragmentees,
        "verdict_layout": verdict,
    }


# =============================================================================
# SYNTHÈSE GLOBALE & DÉCISION DU ROUTEUR
# =============================================================================
def evaluer_complexite_document(image_path: Path) -> Dict[str, Any]:
    """Exécute tous les 5 tests amont et détermine la décision du routeur."""
    res_resolution = test_resolution(image_path)
    res_flou = test_flou(image_path)
    res_inclinaison = test_inclinaison(image_path)
    res_contraste = test_contraste(image_path)
    res_layout = test_liteparse_layout(image_path)

    # Liste des anomalies détectées
    points_defaillance = []
    if not res_resolution["resolution_suffisante"]:
        points_defaillance.append("Résolution trop faible")
    if not res_flou["est_net"]:
        points_defaillance.append("Image floue")
    if not res_inclinaison["est_droit"]:
        points_defaillance.append("Inclinaison trop forte")
    if not res_contraste["bon_contraste"]:
        points_defaillance.append("Contraste insuffisant")
    if res_layout["est_fragmentee"]:
        points_defaillance.append("Mise en page trop complexe/fragmentée")

    est_complexe = len(points_defaillance) > 0

    if not est_complexe:
        classification = "DOCUMENT SIMPLE / NET"
        recommandation_routage = "🟢 OCR LOCAL DIRECT (Docling / MinerU) - Coût = 0 MAD"
    elif len(points_defaillance) == 1 and "Résolution" not in points_defaillance[0] and "floue" not in points_defaillance[0]:
        classification = "DOCUMENT MOYEN (Tolérable)"
        recommandation_routage = "🟡 Tenter OCR Docling d'abord -> Fallback VLM si calculs faux"
    else:
        classification = "DOCUMENT COMPLEXE / DÉGRADÉ"
        recommandation_routage = "🔴 ROUTAGE DIRECT VLM (Ollama Qwen-VL) recommandé"

    return {
        "filename": image_path.name,
        "classification": classification,
        "recommandation_routage": recommandation_routage,
        "est_complexe": est_complexe,
        "defauts_detectes": points_defaillance if points_defaillance else ["Aucun (Image saine)"],
        "details_tests": {
            "resolution": res_resolution,
            "flou": res_flou,
            "inclinaison": res_inclinaison,
            "contraste": res_contraste,
            "layout_liteparse": res_layout,
        },
    }


def run_all_tests(input_dir: Path = Path("image_test"), output_file: Path = Path("rapport_qualite_images.json")) -> None:
    supported_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
    images = sorted([f for f in input_dir.iterdir() if f.is_file() and f.suffix.lower() in supported_exts])

    if not images:
        print(f"[!] Aucune image trouvée dans {input_dir}")
        return

    print("\n" + "=" * 105)
    print("TESTS DE QUALITÉ ET DE COMPLEXITÉ D'IMAGE EN AMONT (ROUTAGE ACHATCLAIR)")
    print("=" * 105)
    print(f"{'Image':<20} | {'Résolution':<11} | {'Flou (Var)':<11} | {'Angle':<7} | {'Zones':<7} | {'Diagnostic Global'}")
    print("-" * 105)

    results = []
    for img_path in images:
        res = evaluer_complexite_document(img_path)
        results.append(res)
        
        details = res["details_tests"]
        dim = details["resolution"]["dimensions"]
        var_lap = details["flou"]["score_variance_laplacien"]
        angle = f"{details['inclinaison']['angle_inclinaison_degres']}°"
        zones = str(details["layout_liteparse"]["nombre_zones_detectees"])
        diag = res["classification"]
        
        print(f"{img_path.name:<20} | {dim:<11} | {var_lap:<11} | {angle:<7} | {zones:<7} | {diag}")

    print("=" * 105)

    # Sauvegarde du rapport JSON
    output_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRapport détaillé enregistré dans : {output_file}")

    # Affichage des recommandations détaillées par document
    print("\n" + "=" * 105)
    print("DÉCISIONS D'AIGUILLAGE DU ROUTEUR PAR DOCUMENT :")
    print("=" * 105)
    for r in results:
        details = r["details_tests"]
        moteur_lay = details["layout_liteparse"]["moteur_analyse"]
        print(f"📄 {r['filename']} :")
        print(f"   • Classification : {r['classification']}")
        print(f"   • Décision       : {r['recommandation_routage']}")
        print(f"   • Analyse Layout : {details['layout_liteparse']['verdict_layout']} (via {moteur_lay})")
        print(f"   • Défauts        : {', '.join(r['defauts_detectes'])}\n")
    print("=" * 105 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Évalue la complexité des images en amont pour le routage OCR vs VLM.")
    parser.add_argument("-i", "--input-dir", type=Path, default=Path("image_test"), help="Dossier des images")
    parser.add_argument("-o", "--output-file", type=Path, default=Path("rapport_qualite_images.json"), help="Fichier de sortie JSON")
    parser.add_argument("-v", "--verbose", action="store_true", help="Mode verbeux")
    args = parser.parse_args()

    setup_logging(args.verbose)
    run_all_tests(input_dir=args.input_dir, output_file=args.output_file)


if __name__ == "__main__":
    main()
