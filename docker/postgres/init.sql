-- =============================================================================
-- AchatClair - Script d'Initialisation PostgreSQL 16
-- Architecture à Deux Schémas :
--   1. Schema 'prod'  : Runtime opérationnel PME (ingestion, extraction, contrôle, audit)
--   2. Schema 'bench' : Banc d'évaluation et vérité terrain (mesure OCR & moteur de règles)
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- =============================================================================
-- CRÉATION DES SCHÉMAS
-- =============================================================================
CREATE SCHEMA IF NOT EXISTS prod;
CREATE SCHEMA IF NOT EXISTS bench;

-- Permet la résolution par défaut sur prod
SET search_path TO prod, bench, public;

-- =============================================================================
-- 1. SCHÉMA PROD : SYSTÈME OPÉRATIONNEL PME (10 TABLES)
-- =============================================================================

-- 1.1 Table des Entreprises (Tiers : Fournisseurs et Acheteur Atlas Tech)
CREATE TABLE IF NOT EXISTS prod.entreprise (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    code_interne VARCHAR(50) UNIQUE,
    raison_sociale VARCHAR(255) NOT NULL,
    ice VARCHAR(15) UNIQUE NOT NULL, -- 15 chiffres marocains
    if_fiscal VARCHAR(15),           -- 7 à 8 chiffres
    rc VARCHAR(50),                  -- Registre du Commerce
    patente VARCHAR(20),
    cnss VARCHAR(20),
    type_tiers VARCHAR(20) CHECK (type_tiers IN ('fournisseur', 'acheteur')),
    rib VARCHAR(35),                 -- 24 chiffres normalisés
    adresse TEXT,
    ville VARCHAR(100),
    telephone VARCHAR(30),
    email VARCHAR(100),
    capital VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 1.2 Référentiel des Règles Déterministes de Rapprochement
CREATE TABLE IF NOT EXISTS prod.regle (
    code VARCHAR(10) PRIMARY KEY, -- R01, R02, R03, R04, R05, R06, R07, F06
    libelle VARCHAR(150) NOT NULL,
    description_metier TEXT NOT NULL,
    severite_defaut VARCHAR(20) DEFAULT 'warning' CHECK (severite_defaut IN ('info', 'warning', 'critical'))
);

-- 1.3 Table des Dossiers d'Achat (Dossier Pivot de 3-Way Matching)
CREATE TABLE IF NOT EXISTS prod.dossier_achat (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    reference_dossier VARCHAR(100) UNIQUE NOT NULL, -- ex: CMD-2026-089 (ou dossier-001 en test)
    fournisseur_id UUID REFERENCES prod.entreprise(id),
    acheteur_id UUID REFERENCES prod.entreprise(id),
    devise VARCHAR(5) DEFAULT 'MAD',
    statut_global VARCHAR(30) DEFAULT 'aucun_ecart_detecte' 
        CHECK (statut_global IN ('aucun_ecart_detecte', 'ecart_detecte', 'pieces_manquantes', 'extraction_a_verifier')),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 1.4 Table des Documents d'Achat (BC, BR, Facture)
CREATE TABLE IF NOT EXISTS prod.document (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    dossier_id UUID NOT NULL REFERENCES prod.dossier_achat(id) ON DELETE CASCADE,
    fichier_nom VARCHAR(255) NOT NULL, -- ex: bc.pdf, facture.pdf, facture_import_doublon.pdf
    type_document VARCHAR(20) NOT NULL CHECK (type_document IN ('bon_commande', 'bon_reception', 'facture')),
    numero_piece VARCHAR(100) NOT NULL,
    date_piece DATE NOT NULL,
    reference_commande VARCHAR(100), -- Numéro de BC cité
    reference_bl VARCHAR(100),       -- Numéro de BL cité
    sha256 VARCHAR(64) NOT NULL,     -- Non unique pour permettre la détection R06
    source_format VARCHAR(30) DEFAULT 'pdf_numerique' CHECK (source_format IN ('pdf_numerique', 'pdf_scan', 'docx')),
    s3_chemin TEXT,                  -- Chemin de stockage objet MinIO / S3
    statut_traitement VARCHAR(30) DEFAULT 'en_attente' 
        CHECK (statut_traitement IN ('en_attente', 'en_cours', 'extrait', 'echec_ocr', 'a_relire')),
    total_ht NUMERIC(15,2),
    total_tva NUMERIC(15,2),
    total_ttc NUMERIC(15,2),
    moteur_extraction VARCHAR(50),          -- ex: mineru_basic, vlm_qwen2_vl
    version_moteur_extraction VARCHAR(30),  -- ex: 4.2.0
    json_brut_extraction JSONB,             -- Sortie brute OCR/VLM pour rejeu sans ré-extraction
    date_extraction TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_br_sans_prix CHECK (
        (type_document = 'bon_reception' AND total_ht IS NULL AND total_ttc IS NULL) OR
        (type_document IN ('bon_commande', 'facture'))
    )
);

CREATE INDEX IF NOT EXISTS idx_prod_doc_dossier ON prod.document(dossier_id);
CREATE INDEX IF NOT EXISTS idx_prod_doc_sha256 ON prod.document(sha256);
CREATE INDEX IF NOT EXISTS idx_prod_doc_ref_cmd ON prod.document(reference_commande);

-- 1.5 Table des Lignes de Document
CREATE TABLE IF NOT EXISTS prod.ligne_document (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id UUID NOT NULL REFERENCES prod.document(id) ON DELETE CASCADE,
    numero_ligne INT,
    reference_produit VARCHAR(50), -- NULL pour prestations de service
    designation TEXT NOT NULL,
    unite VARCHAR(30) DEFAULT 'piece',
    quantite_commandee NUMERIC(12,2), -- Sur BC, et sur BR si imprimée
    quantite_facturee NUMERIC(12,2),  -- Sur Facture
    quantite_recue NUMERIC(12,2),     -- Sur BR : valeur typographique imprimée lue
    quantite_acceptee NUMERIC(12,2),  -- Sur BR : quantité conforme après contrôle
    restant_a_livrer NUMERIC(12,2),   -- Sur BR : solde dû (clé pour réceptions partielles S10)
    prix_unitaire_ht NUMERIC(15,2),   -- Strictement NULL sur BR
    remise_pct NUMERIC(5,2),
    taux_tva NUMERIC(5,2),
    montant_ligne_ht NUMERIC(15,2),   -- Strictement NULL sur BR
    page_source INT DEFAULT 1,
    bbox_normalisee JSONB,            -- [x0, y0, x1, y1] normalisé dans [0, 1]
    score_confiance_ia NUMERIC(4,3),  -- Score 0.000 à 1.000 par ligne pour l'IHM
    corrige_manuellement BOOLEAN DEFAULT FALSE,
    audit_correction_manuelle JSONB   -- {anciennes_valeurs, auteur, date}
);

CREATE INDEX IF NOT EXISTS idx_prod_ligne_doc ON prod.ligne_document(document_id);
CREATE INDEX IF NOT EXISTS idx_prod_ligne_ref ON prod.ligne_document(reference_produit);

-- 1.6 Table des Traces Manuscrites et Tampons
CREATE TABLE IF NOT EXISTS prod.trace_manuscrite (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id UUID NOT NULL REFERENCES prod.document(id) ON DELETE CASCADE,
    ligne_document_id UUID REFERENCES prod.ligne_document(id) ON DELETE SET NULL,
    trace_id VARCHAR(50),
    type_trace VARCHAR(30) CHECK (type_trace IN ('signature', 'tampon', 'note', 'correction', 'date_fill', 'checkbox')),
    effet VARCHAR(30) NOT NULL CHECK (effet IN ('none', 'occludes_value', 'value_changed', 'reserve_note', 'proof_of_receipt', 'no_proof_of_receipt', 'injection_text')),
    champ_cible VARCHAR(50),       -- quantite_recue, total_ttc, date_reception
    valeur_imprimee VARCHAR(50),   -- Valeur imprimée d'origine (ex: 60)
    valeur_manuscrite VARCHAR(50), -- Valeur manuscrite lue (ex: 55)
    texte_lu TEXT,                 -- Transcription brute de la trace
    couleur_encre VARCHAR(20),     -- blue, red, black
    page INT DEFAULT 1,
    bbox_normalisee JSONB          -- [x0, y0, x1, y1]
);

CREATE INDEX IF NOT EXISTS idx_prod_trace_doc ON prod.trace_manuscrite(document_id);
CREATE INDEX IF NOT EXISTS idx_prod_trace_ligne ON prod.trace_manuscrite(ligne_document_id);

-- 1.7 Table des Exécutions du Moteur de Rapprochement (Auditabilité)
CREATE TABLE IF NOT EXISTS prod.rapprochement_execution (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    dossier_id UUID NOT NULL REFERENCES prod.dossier_achat(id) ON DELETE CASCADE,
    date_execution TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    version_moteur VARCHAR(20) DEFAULT '1.0',
    version_regles VARCHAR(20) DEFAULT '2026.11',
    politique_correction VARCHAR(50) DEFAULT 'A_priorite_terrain', -- A_priorite_terrain vs B_priorite_imprime
    statut_resultat VARCHAR(30) NOT NULL 
        CHECK (statut_resultat IN ('aucun_ecart_detecte', 'ecart_detecte', 'pieces_manquantes', 'extraction_a_verifier')),
    delta_total_ttc NUMERIC(15,2) DEFAULT 0.00,
    nb_alertes INT DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_prod_rapp_dossier ON prod.rapprochement_execution(dossier_id);

-- 1.8 Table des Alertes Détectées par le Moteur
CREATE TABLE IF NOT EXISTS prod.alerte_controle (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    execution_id UUID NOT NULL REFERENCES prod.rapprochement_execution(id) ON DELETE CASCADE,
    code_regle VARCHAR(10) NOT NULL REFERENCES prod.regle(code),
    severite VARCHAR(20) DEFAULT 'warning' CHECK (severite IN ('info', 'warning', 'critical')),
    message_anomalie TEXT NOT NULL,
    ecart_valeur NUMERIC(15,2),
    unite_ecart VARCHAR(30), -- MAD, piece, document
    valeurs_comparees JSONB NOT NULL, -- {bc: ..., facture: ..., reception: ..., retenu: ...}
    action_recommandee TEXT
);

CREATE INDEX IF NOT EXISTS idx_prod_alerte_exec ON prod.alerte_controle(execution_id);

-- 1.9 Table de Jonction N:M : Alerte <-> Lignes et Documents Concernés
CREATE TABLE IF NOT EXISTS prod.alerte_ligne (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    alerte_id UUID NOT NULL REFERENCES prod.alerte_controle(id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES prod.document(id) ON DELETE CASCADE,
    ligne_document_id UUID REFERENCES prod.ligne_document(id) ON DELETE SET NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('bc', 'br', 'facture'))
);

CREATE INDEX IF NOT EXISTS idx_prod_al_alerte ON prod.alerte_ligne(alerte_id);
CREATE INDEX IF NOT EXISTS idx_prod_al_doc ON prod.alerte_ligne(document_id);
CREATE INDEX IF NOT EXISTS idx_prod_al_ligne ON prod.alerte_ligne(ligne_document_id);

-- 1.10 Table de Validation Humaine (Journal d'Ordonnancement)
CREATE TABLE IF NOT EXISTS prod.validation_humaine (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    execution_id UUID UNIQUE NOT NULL REFERENCES prod.rapprochement_execution(id) ON DELETE CASCADE,
    decision VARCHAR(30) NOT NULL CHECK (decision IN ('approuve_pour_paiement', 'bloque_pour_avoir', 'rejet')),
    validateur_nom VARCHAR(100) NOT NULL,
    date_validation TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    commentaire TEXT
);

-- =============================================================================
-- 2. SCHÉMA BENCH : BANC D'ÉVALUATION ET VÉRITÉ TERRAIN (5 TABLES)
-- =============================================================================

-- 2.1 Table de Vérité Terrain du Dossier (truth.json racine)
CREATE TABLE IF NOT EXISTS bench.dossier_verite (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    reference_dossier VARCHAR(100) UNIQUE NOT NULL REFERENCES prod.dossier_achat(reference_dossier) ON DELETE CASCADE,
    scenario VARCHAR(100) NOT NULL,
    split VARCHAR(20) DEFAULT 'dev' CHECK (split IN ('dev', 'eval_final')),
    statut_attendu VARCHAR(30) NOT NULL,
    politique_retenue VARCHAR(50) DEFAULT 'A_priorite_terrain',
    decision_politique VARCHAR(100) DEFAULT 'décidée par l''équipe projet, 14/11/2026',
    seed INT,
    cumuls_attendus JSONB -- {quantite_recue_totale, total_ht_facture...}
);

-- 2.2 Table de Vérité des Pièces Documentaires (truth.json -> documents)
CREATE TABLE IF NOT EXISTS bench.piece_verite (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    verite_id UUID NOT NULL REFERENCES bench.dossier_verite(id) ON DELETE CASCADE,
    fichier VARCHAR(255) NOT NULL, -- Clé univoque de liaison avec prod.document.fichier_nom
    type_document VARCHAR(20) NOT NULL CHECK (type_document IN ('bon_commande', 'bon_reception', 'facture')),
    numero_attendu VARCHAR(100) NOT NULL,
    date_attendue DATE NOT NULL,
    reference_commande_attendue VARCHAR(100),
    reference_bl_attendue VARCHAR(100),
    niveau_degradation VARCHAR(30) CHECK (niveau_degradation IN ('original', 'scan_light', 'scan_medium', 'photo_hard', 'mixed', 'original_docx')),
    template VARCHAR(50),
    total_ht_attendu NUMERIC(15,2),
    total_tva_attendu NUMERIC(15,2),
    total_ttc_attendu NUMERIC(15,2),
    CONSTRAINT uq_bench_piece_fichier UNIQUE (verite_id, fichier)
);

CREATE INDEX IF NOT EXISTS idx_bench_piece_verite ON bench.piece_verite(verite_id);
CREATE INDEX IF NOT EXISTS idx_bench_piece_fichier ON bench.piece_verite(fichier);

-- 2.3 Table de Vérité des Lignes d'Articles (truth.json -> documents -> lignes)
CREATE TABLE IF NOT EXISTS bench.ligne_verite (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    piece_id UUID NOT NULL REFERENCES bench.piece_verite(id) ON DELETE CASCADE,
    numero_ligne INT,
    reference_produit VARCHAR(50),
    designation_attendue TEXT NOT NULL,
    unite_attendue VARCHAR(30) DEFAULT 'piece',
    quantite_commandee_attendue NUMERIC(12,2),
    quantite_facturee_attendue NUMERIC(12,2),
    quantite_recue_attendue NUMERIC(12,2),     -- Valeur imprimée attendue (ex: 60)
    quantite_acceptee_attendue NUMERIC(12,2),
    restant_a_livrer_attendu NUMERIC(12,2),
    prix_unitaire_ht_attendu NUMERIC(15,2),
    taux_tva_attendu NUMERIC(5,2),
    montant_ligne_ht_attendu NUMERIC(15,2),
    page_attendue INT DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_bench_ligne_piece ON bench.ligne_verite(piece_id);

-- 2.4 Table de Vérité des Traces Manuscrites et Tampons (truth.json -> hand_traces)
CREATE TABLE IF NOT EXISTS bench.trace_verite (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    piece_id UUID NOT NULL REFERENCES bench.piece_verite(id) ON DELETE CASCADE,
    ligne_verite_id UUID REFERENCES bench.ligne_verite(id) ON DELETE SET NULL,
    trace_id VARCHAR(50) NOT NULL,
    type_trace VARCHAR(30),
    effet_attendu VARCHAR(30) NOT NULL,
    champ_cible VARCHAR(50),
    valeur_imprimee_attendue VARCHAR(50),   -- ex: 60
    valeur_manuscrite_attendue VARCHAR(50), -- ex: 55
    texte_attendu TEXT,
    page_attendue INT DEFAULT 1,
    bbox_attendue JSONB                     -- [x0, y0, x1, y1] normalisé
);

CREATE INDEX IF NOT EXISTS idx_bench_trace_piece ON bench.trace_verite(piece_id);

-- 2.5 Table des Alertes Attendues (truth.json -> expected_alerts)
CREATE TABLE IF NOT EXISTS bench.alerte_attendue (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    verite_id UUID NOT NULL REFERENCES bench.dossier_verite(id) ON DELETE CASCADE,
    code_regle VARCHAR(10) NOT NULL REFERENCES prod.regle(code),
    ligne_ref VARCHAR(50), -- NULL si anomalie de document
    delta_attendu NUMERIC(15,2),
    unite_attendue VARCHAR(30),
    valeurs_attendues JSONB, -- {bc: ..., facture: ...}
    documents_cibles JSONB,  -- ['facture.pdf', 'facture_import_doublon.pdf']
    note_attendue TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_bench_alerte_verite ON bench.alerte_attendue(verite_id);
CREATE INDEX IF NOT EXISTS idx_bench_alerte_regle ON bench.alerte_attendue(code_regle);

-- =============================================================================
-- 3. JEU DE DONNÉES INITIAL (RÉFÉRENTIELS ET TIERS MAROCAINS)
-- =============================================================================

-- 3.1 Initialisation du Référentiel des Règles
INSERT INTO prod.regle (code, libelle, description_metier, severite_defaut) VALUES
    ('R01', 'Écart de Prix Unitaire', 'Le prix unitaire HT facturé diffère du prix unitaire convenu sur le bon de commande.', 'warning'),
    ('R02', 'Écart de Quantité Facturée', 'Le cumul de quantité facturé est strictement supérieur au cumul réceptionné et accepté.', 'critical'),
    ('R03', 'Réception Supérieure à Commande', 'La quantité livrée et acceptée excède la quantité commandée sur le bon de commande.', 'warning'),
    ('R04', 'Ligne Facturée Non Commandée', 'Un article ou prestation facturé ne figure sur aucun bon de commande rattaché.', 'critical'),
    ('R05', 'Incohérence Interne de Calcul', 'Erreur arithmétique interne : somme des lignes != total HT ou total HT + TVA != total TTC.', 'critical'),
    ('R06', 'Doublon de Facturation', 'Facture déjà traitée : même numéro chez le fournisseur ou empreinte binaire SHA-256 identique.', 'critical'),
    ('R07', 'Pièce Documentaire Manquante', 'Dossier d''achat incomplet : absence du bon de commande, de la réception ou de la facture.', 'critical'),
    ('F06', 'Ambiguïté Référence Commande', 'La facture ne mentionne aucune référence de commande ou cite une référence inexistante.', 'info')
ON CONFLICT (code) DO NOTHING;

-- 3.2 Initialisation des Entreprises Marocaines Fictives
INSERT INTO prod.entreprise (code_interne, raison_sociale, ice, if_fiscal, rc, type_tiers, ville, rib, capital) VALUES 
    ('BUYER-01', 'ATLAS TECH SOLUTIONS SARL AU', '002456789000012', '40215890', 'RC Casablanca 412089', 'acheteur', 'Casablanca', '007 780 0001234567890123 45', '1 000 000,00 MAD'),
    ('SUP-01', 'MAGHREB DATA SYSTEMS SARL', '001892345000078', '31289045', 'RC Casablanca 329841', 'fournisseur', 'Casablanca', '007 780 0001234567890123 45', '500 000,00 MAD'),
    ('SUP-02', 'PAPETERIE DU CENTRE SARL', '002134567000034', '25489012', 'RC Rabat 198450', 'fournisseur', 'Rabat', '101 810 2111122233344455 66', '300 000,00 MAD'),
    ('SUP-03', 'COMPTOIR MAROCAIN DE MOBILIER SA', '001567890000056', '48920134', 'RC Casablanca 512034', 'fournisseur', 'Casablanca', '011 780 0000987654321098 77', '2 000 000,00 MAD'),
    ('SUP-04', 'GLOBAL HYGIENE & SERVICES SARL', '003012456000089', '18904567', 'RC Tanger 84512', 'fournisseur', 'Tanger', '022 780 0004561237890123 11', '150 000,00 MAD'),
    ('SUP-05', 'TELECOM & RESEAUX SOLUTIONS SARL', '002876543000021', '52147890', 'RC Casablanca 489120', 'fournisseur', 'Casablanca', '230 780 0008529631470123 99', '800 000,00 MAD'),
    ('SUP-06', 'EXPRESS LOGISTIQUE TRANSIT SARL', '001945678000043', '36789012', 'RC Marrakech 71203', 'fournisseur', 'Marrakech', '021 780 0001472583690123 88', '400 000,00 MAD'),
    ('SUP-07', 'INGENIERIE CONSEIL ET SERVICES SARL AU', '002678901000099', '61234567', 'RC Rabat 215480', 'fournisseur', 'Rabat', '007 810 0009638527410123 55', '100 000,00 MAD')
ON CONFLICT (ice) DO NOTHING;
