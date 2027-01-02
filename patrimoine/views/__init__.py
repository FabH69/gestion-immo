"""Pages de l'application hors listes et fiches de l'administration.

Rangé par métier : communs.py, loyers.py, documents.py, relocation.py, courte_duree.py, finances.py, compta.py, outils.py."""
from .communs import _contexte_bail, _etat_csv, _pdf, _reponse_docx, annees_disponibles  # noqa: F401
from .envois import envois_a_valider, envois_automatiques  # noqa: F401
from .notifications import notifications_abonner, notifications_reglages, service_worker  # noqa: F401
from .loyers import (  # noqa: F401
    _dernier_irl_publie,
    _mail_revision,
    _niveau_relance,
    _noms_locataires,
    _pdf_relance,
    document_echeance,
    envoyer_quittance,
    lettre_relance,
    lettre_revision,
    loyer_non_recouvrable,
    MOIS_FR,
    pdf_echeance,
    preparer_mail_quittance,
    preparer_mail_relance,
    relances_impayes,
    solder_impayes,
    revision_loyer,
)
from .documents import (  # noqa: F401
    annexe_bail,
    annexes_du_bail_zip,
    lot_fichier_dpe,
    _montant_fr,
    _recu_depot_word,
    _rendu_edl,
    acte_cautionnement,
    CIVILITES_LONGUES,
    document_bail,
    document_etat_des_lieux,
    document_etat_des_lieux_vierge,
    document_inventaire,
    document_recu_depot,
    envoyer_recu_depot,
    liste_champs,
    recu_depot_bail,
    recu_depot_mouvement,
    remplir_modele,
)
from .relocation import (  # noqa: F401
    _verifier_pieces,
    annonce_pdf,
    bail_signe_candidature,
    candidature_bail,
    candidature_publique,
    creer_bail_candidature,
    envoyer_lien_candidature,
    lien_candidature_envoye,
    lot_dpe_ademe,
    photos_zip,
    preparer_mail_candidature,
)
from .courte_duree import _comparaison_lcd, facture_sejour_pdf, lcd_versements, suivi_lcd  # noqa: F401
from .finances import (  # noqa: F401
    _decimal_saisi,
    annexe_2072,
    bloquer_saisie_bien,
    biens_lmnp,
    document_amortissement,
    etat_endettement,
    etat_loyers_detail,
    etat_loyers_encaisses,
    plus_value,
    suivi_encaissements,
)
from .compta import a_traiter, compta_accueil, dossier_archive, dossier_cloture, dossier_declaration, compta_recap, conciergerie_ajouter, controle_conciergerie, declaration_revenus, declaration_revenus_detail, declarations, dossier_compta, evolution_depenses, evolution_depenses_detail, revue_comptes_corriger, recap_2044, regimes_fiscaux  # noqa: F401
from .outils import (  # noqa: F401
    modes_emploi,
    _lieu,
    a_faire,
    assurance_non_disponible,
    agenda_abonnement,
    agenda_flux,
    enregistrer_note,
    personnaliser_accueil,
    basculer_mode_simple,
    guide_premiers_pas,
    fichier_prive,
    ne_plus_rappeler,
    ne_pas_reviser,
    rappel_agenda,
    rappel_fait,
    recherche,
    sauvegardes,
    tache_faite,
    visale_faite,
    telecharger_sauvegarde,
    tester_mail,
    toutes_les_tables,
)
from .controles import controle_ignorer, controles  # noqa: F401
from .depot import arreter_loyer_bail, conserver_loyer_bail, depot_bail  # noqa: F401
from .immobilisations import decomposer as decomposer_bien, en_cours as immos_en_cours, immobilisations, reprise as reprise_immobilisations  # noqa: F401
from .fnp import compte_exploitant, factures_non_parvenues  # noqa: F401
from .plaquette import plaquette, plaquette_edition, plaquette_efi  # noqa: F401
from .juridique import juridique, juridique_document  # noqa: F401
from .export_fec import export_fec  # noqa: F401
from .reprise_fec import bilan_ouverture, reprise_fec, reprise_fec_annuler, reprise_fec_detail  # noqa: F401
from .comparatif import comparatif_lcd  # noqa: F401
from .signature import signature_action, signature_document, signature_fichier, signature_preparer, signature_publique, signature_reglages, signature_suivi  # noqa: F401,E501
from .edl import edl_commencer, edl_envoyer, edl_notes, edl_resume, edl_saisie  # noqa: F401
from .gerer_lcd import lcd_accueil, lcd_calendrier, lcd_calendriers  # noqa: F401
from .essai import essai_demo, essai_entrer, essai_reinitialiser, essai_sortir  # noqa: F401
from .import_excel import import_excel_page, modele_import_excel  # noqa: F401
from .maison import ma_maison, maison_entretien_fait, maison_fiche, maison_fiches  # noqa: F401,E402
from .banque import banque_tresorerie, comptes_courants, controle_solde, encaisser_mois, modes_comptes, releve, tresorerie_prevision  # noqa: F401
from .synchro_banque import connexion_bancaire, retour_banque, synchro_compte  # noqa: F401
from .plateforme import facture_electronique, factures_recues  # noqa: F401,E402
from .agence import recap_agence  # noqa: F401,E402
from .tva import tva_dossier  # noqa: F401
