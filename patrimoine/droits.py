"""Droits des utilisateurs, module par module : aucun accès, consultation ou modification.

Chaque niveau se traduit en permissions Django sur les tables du module (consultation = « view », modification =
« view/add/change/delete ») : les écrans d'administration les respectent d'eux-mêmes (fiches en lecture seule…).
Le middleware ci-dessous applique les mêmes règles aux pages faites à la main (états, PDF, quittances, Balles…).
Les administrateurs (superutilisateurs) ont tout ; les Paramètres (sauvegardes, mails, utilisateurs) leur sont réservés.
"""
from django.conf import settings
from django.core.exceptions import PermissionDenied

AUCUN, CONSULTATION, MODIFICATION = "", "consultation", "modification"
NIVEAUX = [(AUCUN, "Aucun accès"), (CONSULTATION, "Consultation"), (MODIFICATION, "Modification")]

# (code, libellé, tables « app.modele », pages faites à la main (noms d'URL), pages qui modifient même en GET)
MODULES = [
    ("biens", "Biens et lots", ["patrimoine.bien", "patrimoine.lot", "patrimoine.photolot", "patrimoine.proprietaire",
                                "patrimoine.syndic"], ["import_excel", "modele_import_excel", "lot_dpe_ademe", "lot_fichier_dpe"], ["lot_dpe_ademe"]),
    ("locataires", "Locataires", ["patrimoine.locataire", "patrimoine.documentlocataire"],
     ["admin:patrimoine_locataire_contacter"], []),
    ("baux", "Baux, états des lieux et garants", ["patrimoine.bail", "patrimoine.etatdeslieux", "patrimoine.elementedl",
                                                   "patrimoine.photoedl", "patrimoine.garant", "patrimoine.demandesignature",
                                                   "patrimoine.signataire", "patrimoine.evenementsignature", "patrimoine.reglagesignature"],
     ["signature_preparer", "signature_reglages", "signature_suivi", "signature_action", "signature_fichier", "edl_commencer", "edl_saisie", "edl_resume", "document_bail", "document_edl", "document_edl_vierge", "document_inventaire", "acte_cautionnement", "remplir_modele", "annexe_bail", "annexes_du_bail_zip"], []),
    ("loyers", "Loyers, quittances, relances et dépôts", ["patrimoine.echeance", "patrimoine.paiement", "patrimoine.versement", "patrimoine.revisionloyer", "patrimoine.indiceirl",
                                                          "patrimoine.mouvementdepot", "patrimoine.relance",
                                                          "patrimoine.comptebancaire", "patrimoine.importreleve", "patrimoine.lignereleve",
                                                          "patrimoine.reglerapprochement", "patrimoine.agencegestion",
                                                          "patrimoine.recapagence", "patrimoine.lignerecapagence",
                                                          "patrimoine.chargerecapagence", "patrimoine.operationprevue", "patrimoine.envoiautomatique"],
     ["document_echeance", "envoyer_quittance", "preparer_mail_quittance", "recu_depot_mouvement", "recu_depot_bail",
      "document_recu_depot", "envoyer_recu_depot", "revision_loyer", "lettre_revision", "admin:patrimoine_echeance_generer",
      "admin:patrimoine_echeance_encaisser", "admin:patrimoine_echeance_virement", "relances_impayes", "lettre_relance", "solder_impayes", "loyer_non_recouvrable", "preparer_mail_relance", "depot_bail",
      "encaisser_mois", "releve_banque", "recap_agence", "modes_comptes", "synchro_compte", "retour_banque", "tresorerie_prevision",
      "envois_a_valider", "admin:patrimoine_indiceirl_insee"],
     ["revision_loyer", "admin:patrimoine_echeance_generer", "admin:patrimoine_echeance_encaisser", "admin:patrimoine_echeance_virement", "lettre_relance",
      "solder_impayes", "preparer_mail_relance", "depot_bail", "retour_banque", "admin:patrimoine_indiceirl_insee"]),
    ("relocation", "Location (candidatures, annonces)", ["patrimoine.candidature", "patrimoine.garantcandidature",
                                                         "patrimoine.piececandidature", "patrimoine.annonce",
                                                         "patrimoine.changementlocataire", "patrimoine.tache"],
     ["preparer_mail_candidature", "envoyer_lien_candidature", "lien_candidature_envoye", "photos_zip", "admin:patrimoine_annonce_modele_du_lot", "annonce_pdf",
      "tache_faite", "visale_faite", "admin:patrimoine_candidature_retenir", "creer_bail_candidature",
      "admin:patrimoine_candidature_confirmation"],
     ["envoyer_lien_candidature", "lien_candidature_envoye", "tache_faite", "visale_faite", "admin:patrimoine_candidature_retenir", "creer_bail_candidature",
      "admin:patrimoine_candidature_confirmation"]),
    ("lcd", "Courte durée (Airbnb / Booking)", ["patrimoine.reservationlcd", "patrimoine.chargelcd", "patrimoine.parametreslcd",
                                               "patrimoine.encaissementlcd", "patrimoine.comparatifnue", "patrimoine.lignecomparatif",
                                               "patrimoine.calendrierics", "patrimoine.evenementics",
                                               "patrimoine.facturesejour", "patrimoine.lignefacturesejour"],
     ["suivi_lcd", "comparatif_lcd", "lcd_accueil", "lcd_calendrier", "lcd_calendriers", "facture_sejour_pdf"], []),
    ("finances", "Encaissements, prêts et endettement", ["patrimoine.pret", "patrimoine.encaissementhistorique"],
     ["suivi_encaissements", "etat_endettement", "document_amortissement", "ma_maison", "maison_entretien_fait", "maison_fiches", "maison_fiche"], ["maison_entretien_fait"]),
    ("compta", "Comptabilité (revenus fonciers, LMNP, société)", ["patrimoine.piececomptable", "patrimoine.declarationfaite", "patrimoine.depenserecurrente",
                                                         "patrimoine.deficitreporte", "patrimoine.immobilisation", "patrimoine.reportamortissements"],
     ["compta_accueil", "dossier_compta", "immobilisations", "reprise_immobilisations", "decomposer_bien", "declarations", "declaration_revenus", "declaration_revenus_detail", "annexe_2072", "recap_2044", "regimes_fiscaux", "compta_lmnp", "compta_societe", "conciergerie_ajouter", "controle_conciergerie", "factures_recues",
      "admin:patrimoine_piececomptable_import"], ["admin:patrimoine_piececomptable_import", "reprise_immobilisations", "decomposer_bien"]),
    ("etats", "États, bilan LMNP et plus-value", ["patrimoine.chargelmnp"],
     ["etat_loyers_encaisses", "etat_loyers_detail", "biens_lmnp", "plus_value"], []),
    ("outils", "Rappels, contrôles, modèles (location, annonces) et sites utiles", ["patrimoine.rappel", "patrimoine.journalfait",
                                                         "patrimoine.modeledocument", "patrimoine.documentannexe", "patrimoine.modeleannonce",
                                                         "patrimoine.siteutile", "patrimoine.controleignore"],
     ["liste_champs", "rappel_fait", "ne_plus_rappeler", "controles", "controle_ignorer", "a_faire"],
     ["rappel_fait", "ne_plus_rappeler", "controle_ignorer"]),
    ("investissement", "Simulations d'investissement", ["simulateurs.simulationinvestissement"],
     ["simulateurs:mes_simulations", "simulateurs:simulation", "simulateurs:simulation_enregistrer",
      "simulateurs:simulation_dupliquer", "simulateurs:simulation_supprimer", "simulateurs:simulation_creer_bien",
      "simulateurs:simulation_devis", "simulateurs:simulation_dossier", "simulateurs:simulation_dossier_imprimer",
      "simulateurs:simulation_dossier_photo"],
     ["simulateurs:simulation_enregistrer", "simulateurs:simulation_dossier_photo", "simulateurs:simulation_devis", "simulateurs:simulation_dupliquer", "simulateurs:simulation_supprimer",
      "simulateurs:simulation_creer_bien"]),
]
LIBELLES = {code: libelle for code, libelle, *_ in MODULES}
MODULES_RESERVES_ADMIN = {"investissement"}  # en test : administrateurs seulement tant que SIMULATEUR_INVEST_RESERVE_ADMIN est actif
RESERVE_ADMIN = {"envois_automatiques", "connexion_bancaire", "facture_electronique", "sauvegardes", "telecharger_sauvegarde", "tester_mail", "essai_entrer", "essai_reinitialiser", "essai_demo"}  # Paramètres : administrateurs seulement
# pièces privées : le dossier dit à quel module elles appartiennent
DOSSIERS_PRIVES = {"factures/": ["compta"], "devis-travaux/": ["investissement"], "photos-dossier/": ["investissement"], "modeles-word/": ["outils"], "modeles-annonces/": ["outils"],
                   "pieces-identite/": ["locataires", "baux", "relocation"], "etats-des-lieux/": ["baux"]}


def est_admin(user):
    """Administrateur : du site (superutilisateur), ou titulaire de l'espace séparé ouvert (tous les droits dans son
    espace, sauf les écrans communs à tout le site : voir espaces/aiguillage.py)."""
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    from espaces.aiguillage import titulaire_actif

    return titulaire_actif() is not None and titulaire_actif() == user.pk


def _tables(code):
    return next(m[2] for m in MODULES if m[0] == code)


def niveau(user, code):
    """Niveau de l'utilisateur sur un module (les administrateurs ont tout)."""
    if not user.is_authenticated or not user.is_active:
        return AUCUN
    if est_admin(user):
        return MODIFICATION
    if code in MODULES_RESERVES_ADMIN and settings.SIMULATEUR_INVEST_RESERVE_ADMIN:
        return AUCUN
    app, modele = _tables(code)[0].split(".")
    if user.has_perm(f"{app}.change_{modele}"):
        return MODIFICATION
    if user.has_perm(f"{app}.view_{modele}"):
        return CONSULTATION
    return AUCUN


def niveaux(user):
    return {code: niveau(user, code) for code, *_ in MODULES}


def contexte(request):
    """`droits` dans les gabarits : {code: niveau} ; `droits.admin` vrai pour un administrateur ;
    `droits.mode_simple` vrai quand l'utilisateur a choisi le mode simplifié (écrans experts masqués)."""
    from . import mode_simple

    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    from espaces.aiguillage import principal

    return {"droits": {**niveaux(user), "admin": est_admin(user), "site": user.is_superuser and principal(),
                       "mode_simple": mode_simple.actif(user)}}


def appliquer(user, choix):
    """Remplace les permissions de l'utilisateur par celles des niveaux choisis {code: niveau}."""
    from django.contrib.auth.models import Permission

    perms = []
    for code, *_ in MODULES:
        actions = {CONSULTATION: ["view"], MODIFICATION: ["view", "add", "change", "delete"]}.get(choix.get(code), [])
        for table in _tables(code):
            app, modele = table.split(".")
            perms += list(Permission.objects.filter(content_type__app_label=app, content_type__model=modele,
                                                    codename__in=[f"{a}_{modele}" for a in actions]))
    user.user_permissions.set(perms)
    user.groups.clear()


def _module_de_vue(nom):
    for code, _, _, vues, modifient in MODULES:
        if nom in vues:
            return code, nom in modifient
    return None, False


class DroitsMiddleware:
    """Applique les droits aux pages faites à la main et aux envois de formulaires dans l'administration."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, vue, args, kwargs):
        user = getattr(request, "user", None)
        match = request.resolver_match
        if user is None or not user.is_authenticated or est_admin(user) or match is None:
            return None
        nom = f"{match.namespace}:{match.url_name}" if match.namespace else match.url_name
        ecriture = request.method not in ("GET", "HEAD", "OPTIONS")
        if match.url_name in RESERVE_ADMIN or request.path.startswith(("/admin/auth/", "/admin/patrimoine/parametresmail/", "/admin/patrimoine/tachepardefaut/")):
            raise PermissionDenied("Réservé aux administrateurs.")
        code, modifie = _module_de_vue(nom)
        if code:
            return self._verifier(user, [code], MODIFICATION if ecriture or modifie else CONSULTATION)
        if match.url_name == "fichier_prive":
            chemin = kwargs.get("chemin", "")
            if chemin.startswith("espaces/"):  # fichier d'un espace séparé : prive/espaces/<n>/<media|prive>/…
                morceaux = chemin.split("/", 3)
                if len(morceaux) < 4 or morceaux[2] == "media":
                    return None  # photos : tout membre de l'espace (contrôle de l'espace dans la vue)
                chemin = morceaux[3]
            codes = next((c for d, c in DOSSIERS_PRIVES.items() if chemin.startswith(d)), None)
            return self._verifier(user, codes, CONSULTATION) if codes else self._refuser()
        if ecriture and request.path.startswith("/admin/"):
            # listes (actions groupées, saisie dans la liste) : il faut pouvoir modifier la table
            morceaux = request.path.strip("/").split("/")
            if len(morceaux) >= 3 and morceaux[1] == "patrimoine":
                app, modele = morceaux[1], morceaux[2]
                if not any(user.has_perm(f"{app}.{a}_{modele}") for a in ("add", "change", "delete")):
                    self._refuser()
        return None

    @staticmethod
    def _refuser():
        raise PermissionDenied("Vous n'avez pas accès à cette page.")

    def _verifier(self, user, codes, exige):
        ordre = [AUCUN, CONSULTATION, MODIFICATION]
        if not any(ordre.index(niveau(user, c)) >= ordre.index(exige) for c in codes):
            self._refuser()
        return None
