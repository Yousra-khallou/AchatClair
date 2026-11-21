"""
load_bench.py - Chargement des 30 fichiers truth.json dans le schéma bench.* (PostgreSQL).

Alimente les tables du banc d'évaluation :
  - bench.dossier_verite (métadonnées, scénario, statut attendu)
  - bench.piece_verite   (pièces attendues, totaux financiers, niveau de dégradation)
  - bench.ligne_verite   (lignes attendues, quantités imprimées et acceptées)
  - bench.trace_verite   (traces manuscrites, ratures, tampons, visas)
  - bench.alerte_attendue (alertes déterministes attendues R01-R07, F06)

Usage :
  # Mode validation/simulation locale (vérifie les 30 truth.json sans DB)
  python scripts/load_bench.py --dry-run

  # Chargement complet dans PostgreSQL
  python scripts/load_bench.py
"""

import os
import sys
import json
import argparse
from pathlib import Path
from decimal import Decimal
from typing import Dict, Any, List, Optional
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Chargement des vérités terrain (truth.json) dans le schéma PostgreSQL bench.*"
    )
    parser.add_argument(
        "--cases-dir",
        type=Path,
        default=PROJECT_ROOT / "corpus_final" / "cases",
        help="Répertoire des 30 cas (défaut : corpus_final/cases)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Vérifier et valider les 30 truth.json sans se connecter à PostgreSQL"
    )
    parser.add_argument(
        "--dossier",
        type=str,
        default=None,
        help="Charger uniquement un dossier précis (ex: dossier-011)"
    )
    # Paramètres de connexion PostgreSQL
    parser.add_argument("--host", default=os.getenv("POSTGRES_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.getenv("POSTGRES_PORT", 5432)))
    parser.add_argument("--dbname", default=os.getenv("POSTGRES_DB", "achatclair"))
    parser.add_argument("--user", default=os.getenv("POSTGRES_USER", "achatclair_user"))
    parser.add_argument("--password", default=os.getenv("POSTGRES_PASSWORD", "achatclair_secret_pass"))
    return parser.parse_args()


def to_decimal(val) -> Optional[Decimal]:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def load_truth_file(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_doc_id_to_file_map(truth_data: Dict[str, Any]) -> Dict[str, str]:
    """Associe chaque document_id (ex: doc-001) au nom physique du fichier (ex: facture.pdf)."""
    mapping = {}
    for doc in truth_data.get("documents", []):
        mapping[doc["document_id"]] = doc["file"]
    return mapping


def validate_case_integrity(case_id: str, data: Dict[str, Any]) -> Dict[str, int]:
    """Valide la cohérence interne du fichier truth.json avant insertion."""
    doc_map = build_doc_id_to_file_map(data)
    nb_docs = len(data.get("documents", []))
    nb_lines = sum(len(d.get("lignes", [])) for d in data.get("documents", []))
    nb_traces = len(data.get("hand_traces", []))
    nb_alerts = len(data.get("expected_alerts", []))

    # Vérifier que les alertes citent des documents existants
    for alert in data.get("expected_alerts", []):
        for doc_ref in alert.get("documents", []):
            if doc_ref not in doc_map and not doc_ref.endswith(".pdf"):
                raise ValueError(f"[{case_id}] Document cité '{doc_ref}' introuvable dans documents")

    return {
        "docs": nb_docs,
        "lines": nb_lines,
        "traces": nb_traces,
        "alerts": nb_alerts
    }


def insert_case_into_db(cursor, data: Dict[str, Any]):
    """Insère un dossier complet et sa vérité terrain dans PostgreSQL de façon idempotente."""
    case_id = data["case_id"]
    scenario = data.get("scenario", "inconnu")
    split = data.get("split", "dev")
    statut_attendu = data.get("expected_status", "aucun_ecart_detecte")
    politique = data.get("policy", "A_priorite_terrain")
    seed = data.get("seed")
    supplier_ice = data.get("supplier", {}).get("ice")
    buyer_ice = data.get("buyer", {}).get("ice")
    doc_map = build_doc_id_to_file_map(data)

    # 1. Assurer l'existence du dossier pivot dans prod.dossier_achat
    cursor.execute("""
        INSERT INTO prod.dossier_achat (reference_dossier, fournisseur_id, acheteur_id, devise, statut_global)
        VALUES (
            %s,
            (SELECT id FROM prod.entreprise WHERE ice = %s LIMIT 1),
            (SELECT id FROM prod.entreprise WHERE ice = %s LIMIT 1),
            'MAD',
            %s
        )
        ON CONFLICT (reference_dossier) DO UPDATE SET
            statut_global = EXCLUDED.statut_global,
            updated_at = CURRENT_TIMESTAMP;
    """, (case_id, supplier_ice, buyer_ice, statut_attendu))

    # 2. Insertion dans bench.dossier_verite
    cursor.execute("""
        INSERT INTO bench.dossier_verite (
            reference_dossier, scenario, split, statut_attendu, politique_retenue, seed, cumuls_attendus
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (reference_dossier) DO UPDATE SET
            scenario = EXCLUDED.scenario,
            split = EXCLUDED.split,
            statut_attendu = EXCLUDED.statut_attendu,
            politique_retenue = EXCLUDED.politique_retenue,
            seed = EXCLUDED.seed
        RETURNING id;
    """, (
        case_id,
        scenario,
        split,
        statut_attendu,
        politique,
        seed,
        json.dumps(data.get("cumuls_attendus", {}))
    ))
    verite_id = cursor.fetchone()[0]

    # Dictionnaire de correspondance (verite_id, fichier) -> piece_id
    piece_id_map = {}
    ligne_id_map = {} # (piece_id, reference_produit) -> ligne_id

    # 3. Insertion des pièces dans bench.piece_verite
    for doc in data.get("documents", []):
        fichier = doc["file"]
        totaux = doc.get("totaux") or {}

        cursor.execute("""
            INSERT INTO bench.piece_verite (
                verite_id, fichier, type_document, numero_attendu, date_attendue,
                reference_commande_attendue, reference_bl_attendue, niveau_degradation,
                template, total_ht_attendu, total_tva_attendu, total_ttc_attendu
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (verite_id, fichier) DO UPDATE SET
                numero_attendu = EXCLUDED.numero_attendu,
                total_ttc_attendu = EXCLUDED.total_ttc_attendu
            RETURNING id;
        """, (
            verite_id,
            fichier,
            doc["type_document"],
            doc["numero"],
            doc["date"],
            doc.get("reference_commande"),
            doc.get("reference_bl"),
            doc.get("version", "original"),
            doc.get("template"),
            to_decimal(totaux.get("total_ht")),
            to_decimal(totaux.get("total_tva")),
            to_decimal(totaux.get("total_ttc"))
        ))
        piece_id = cursor.fetchone()[0]
        piece_id_map[fichier] = piece_id

        # 4. Insertion des lignes dans bench.ligne_verite
        for idx, l in enumerate(doc.get("lignes", [])):
            num_ligne = idx + 1
            ref_prod = l.get("reference_produit")
            designation = l["designation"]

            cursor.execute("""
                INSERT INTO bench.ligne_verite (
                    piece_id, numero_ligne, reference_produit, designation_attendue,
                    unite_attendue, quantite_commandee_attendue, quantite_facturee_attendue,
                    quantite_recue_attendue, quantite_acceptee_attendue, restant_a_livrer_attendu,
                    prix_unitaire_ht_attendu, taux_tva_attendu, montant_ligne_ht_attendu, page_attendue
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
            """, (
                piece_id,
                num_ligne,
                ref_prod,
                designation,
                l.get("unite", "piece"),
                to_decimal(l.get("quantite_commandee") or (l.get("quantite") if doc["type_document"] == "bon_commande" else None)),
                to_decimal(l.get("quantite") if doc["type_document"] == "facture" else None),
                to_decimal(l.get("quantite_recue")), # Valeur imprimée lue
                to_decimal(l.get("quantite_acceptee")),
                to_decimal(l.get("restant_a_livrer")),
                to_decimal(l.get("prix_unitaire_ht")),
                to_decimal(l.get("taux_tva")),
                to_decimal(l.get("montant_ligne_ht")),
                l.get("page_source", 1)
            ))
            ligne_id = cursor.fetchone()[0]
            if ref_prod:
                ligne_id_map[(piece_id, ref_prod)] = ligne_id

    # 5. Insertion des traces dans bench.trace_verite
    for trace in data.get("hand_traces", []):
        trace_file = trace.get("file")
        piece_id = piece_id_map.get(trace_file)
        if not piece_id:
            continue

        # Lier à la ligne si c'est une correction de quantité
        ligne_id = None
        target_ref = trace.get("target_reference")
        if target_ref:
            ligne_id = ligne_id_map.get((piece_id, target_ref))

        cursor.execute("""
            INSERT INTO bench.trace_verite (
                piece_id, ligne_verite_id, trace_id, type_trace, effet_attendu,
                champ_cible, valeur_imprimee_attendue, valeur_manuscrite_attendue,
                texte_attendu, page_attendue, bbox_attendue
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
        """, (
            piece_id,
            ligne_id,
            trace.get("trace_id", "trace-001"),
            trace.get("type", "correction"),
            trace.get("effect", "none"),
            trace.get("field"),
            trace.get("old_value"),
            trace.get("new_value"),
            trace.get("text"),
            trace.get("page", 1),
            json.dumps(trace.get("bbox_norm")) if trace.get("bbox_norm") else None
        ))

    # 6. Insertion des alertes attendues dans bench.alerte_attendue
    for alert in data.get("expected_alerts", []):
        code_regle = alert["rule"]
        target_files = []
        for dref in alert.get("documents", []):
            if dref in doc_map:
                target_files.append(doc_map[dref])
            else:
                target_files.append(dref)

        cursor.execute("""
            INSERT INTO bench.alerte_attendue (
                verite_id, code_regle, ligne_ref, delta_attendu, unite_attendue,
                valeurs_attendues, documents_cibles, note_attendue
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
        """, (
            verite_id,
            code_regle,
            alert.get("line_ref"),
            to_decimal(alert.get("delta")),
            alert.get("unit"),
            json.dumps(alert.get("values", {})),
            json.dumps(target_files),
            alert.get("note", "")
        ))


def main():
    args = parse_args()

    print("=" * 75)
    print(" AchatClair - Chargement du Référentiel Bench & Vérité Terrain")
    print("=" * 75)
    print(f"Répertoire des cas : {args.cases_dir}")
    print(f"Mode simulation    : {args.dry_run}")
    if args.dossier:
        print(f"Filtre dossier     : {args.dossier}")
    print("-" * 75)

    truth_files = sorted(list(args.cases_dir.glob("dossier-*/truth.json")))
    if args.dossier:
        truth_files = [f for f in truth_files if f.parent.name == args.dossier]

    if not truth_files:
        print("❌ Aucun fichier truth.json trouvé.")
        sys.exit(1)

    print(f"Fichiers truth.json détectés : {len(truth_files)}\n")

    # Phase 1 : Validation de l'intégrité de tous les fichiers
    total_docs = 0
    total_lines = 0
    total_traces = 0
    total_alerts = 0

    print("🔍 [PHASE 1] Validation de l'intégrité structurelle des 30 dossiers...")
    for f in truth_files:
        case_id = f.parent.name
        data = load_truth_file(f)
        try:
            stats = validate_case_integrity(case_id, data)
            total_docs += stats["docs"]
            total_lines += stats["lines"]
            total_traces += stats["traces"]
            total_alerts += stats["alerts"]
        except Exception as e:
            print(f"❌ Erreur d'intégrité sur {case_id} : {e}")
            sys.exit(1)

    print(f"✅ Intégrité validée avec succès sur les {len(truth_files)} dossiers :")
    print(f"    - Pièces attendues        : {total_docs}")
    print(f"    - Lignes d'articles       : {total_lines}")
    print(f"    - Traces manuscrites      : {total_traces}")
    print(f"    - Alertes de contrôle     : {total_alerts}")
    print("-" * 75)

    if args.dry_run:
        print("\n🎉 Mode simulation terminé avec succès (aucun enregistrement modifié en base).")
        return

    # Phase 2 : Connexion et insertion dans PostgreSQL
    print("\n🚀 [PHASE 2] Insertion des données dans PostgreSQL...")
    try:
        import psycopg2
    except ImportError:
        print("❌ Bibliothèque psycopg2 manquante. Installez-la via pip install psycopg2-binary")
        sys.exit(1)

    try:
        conn = psycopg2.connect(
            host=args.host,
            port=args.port,
            dbname=args.dbname,
            user=args.user,
            password=args.password
        )
        conn.autocommit = False
    except Exception as e:
        print(f"❌ Échec de connexion à PostgreSQL ({args.host}:{args.port}) : {e}")
        print("\nConseil : Pour tester la validation sans base active, lancez :")
        print("  python scripts/load_bench.py --dry-run")
        sys.exit(1)

    cursor = conn.cursor()
    success_count = 0

    try:
        for idx, f in enumerate(truth_files, 1):
            case_id = f.parent.name
            data = load_truth_file(f)
            insert_case_into_db(cursor, data)
            print(f"  [{idx:02d}/{len(truth_files):02d}] Dossier {case_id} inséré.")
            success_count += 1

        conn.commit()
        print("\n" + "=" * 75)
        print(" BILAN DU CHARGEMENT BENCH")
        print("=" * 75)
        print(f"Dossiers insérés dans PostgreSQL : {success_count}/{len(truth_files)}")
        print("Schémas alimentés                 : prod.dossier_achat, bench.*")
        print("Statut                            : SUCCÈS COMPLET ✅")
        print("=" * 75)

    except Exception as e:
        conn.rollback()
        print(f"\n❌ ERREUR LORS DE L'INSERTION : {e}")
        sys.exit(1)
    finally:
        cursor.close()
        conn.close()


if __name__ == "__main__":
    main()
