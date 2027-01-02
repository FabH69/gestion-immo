"""Contenu des fiches bien, lot, bail et locataire : titre, pastilles, cartes d'accès aux fiches liées, actions,
résumé de chaque rubrique pliable et points à traiter."""
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
TYPES_MEUBLES = ("meuble", "etudiant", "mobilite")


class Fiche:
    """Contenu de l'en-tête et des rubriques d'une fiche (affiché par admin/fiche_change_form.html)."""

    def __init__(self, titre):
        self.titre = titre
        self.badges, self.sous_titre, self.liens, self.actions, self.menu, self.bref, self.contenus = [], [], [], [], [], [], []
        self.pastilles = {}  # {code de rubrique: nombre}
        self.resumes = {}  # {code de rubrique: {"texte", "manque"}} : ce qu'affiche la rubrique repliée
        self.vignette = None  # photo en tête de fiche (url)

    def badge(self, texte, classe="", url=None):
        self.badges.append({"texte": texte, "classe": classe, "url": url})

    def lien(self, icone, libelle, url, sur=""):
        """Carte d'accès rapide de l'en-tête : `sur` = petite ligne au-dessus du libellé (ex. « Bail en cours · 840 € CC »)."""
        self.liens.append({"icone": icone, "libelle": libelle, "url": url, "sur": sur})

    def resume(self, code, texte, manque=False):
        """Résumé d'une rubrique repliée ; `manque` : pastille « À compléter »."""
        self.resumes[code] = {"texte": texte, "manque": manque}

    def action(self, icone, libelle, url=None, nouvel_onglet=False, point=False, principale=False, sous=None, titre=""):
        """Bouton de la barre d'actions ; `sous` = [(libellé, url, nouvel onglet)] pour un bouton à menu."""
        self.actions.append({"icone": icone, "libelle": libelle, "url": url, "nouvel_onglet": nouvel_onglet, "point": point,
                             "principale": principale, "titre": titre,
                             "sous": [{"libelle": l, "url": u, "nouvel_onglet": n} for l, u, n in sous] if sous else None})

    def dans_menu(self, libelle, url, nouvel_onglet=False):
        """Action rare, rangée dans le menu « ⋯ »."""
        self.menu.append({"libelle": libelle, "url": url, "nouvel_onglet": nouvel_onglet})

    def info(self, etiquette, valeur, detail="", classe="", bouton=None, envoi=None):
        """Information sur la fiche ; seules celles qui ont une `classe` (orange, rouge) s'affichent, en « points à traiter »
        au-dessus des rubriques. `bouton` = (libellé, url) ; `envoi` = (libellé, url en POST, confirmation, info-bulle)."""
        self.bref.append({"etiquette": etiquette, "valeur": valeur, "detail": detail, "classe": classe,
                          "bouton": {"libelle": bouton[0], "url": bouton[1]} if bouton else None,
                          "envoi": dict(zip(("libelle", "url", "confirmation", "titre"), envoi)) if envoi else None})

    def contenu(self, onglet, html):
        """Bloc en lecture ajouté en bas d'un onglet."""
        self.contenus.append({"code": onglet, "html": html})


def eur(montant):
    """« 560 € », « 570,50 € » (espace fine insécable pour les milliers)."""
    montant = Decimal(montant or 0)
    texte = f"{montant:,.0f}" if montant == montant.to_integral_value() else f"{montant:,.2f}"
    return texte.replace(",", " ").replace(".", ",") + " €"


def m2(surface):
    """« 32 m² », « 45,5 m² »."""
    return f"{Decimal(surface).normalize():f}".replace(".", ",") + "\u00a0m²"


def _a(modele, pk):
    return reverse(f"admin:patrimoine_{modele}_change", args=[pk])


def nom_lot(lot):
    """« Pontch 1 » plutôt que « Pontch – Pontch 1 » quand la désignation reprend déjà le nom du bien."""
    return lot.designation if lot.bien.nom.strip().lower() in lot.designation.lower() else str(lot)


def impayes(bail, aujourdhui=None):
    """Loyers exigibles pas (entièrement) réglés, du plus ancien au plus récent."""
    aujourdhui = aujourdhui or timezone.localdate()
    return [e for e in bail.echeances.filter(date_exigibilite__lte=aujourdhui).exclude(statut="paye").prefetch_related("paiements")
            .order_by("periode") if e.reste_du > 0]


def badge_impayes(fiche, baux, url):
    lignes = [e for b in baux for e in impayes(b)]
    if not lignes:
        return lignes
    reste = sum((e.reste_du for e in lignes), Decimal(0))
    if len(lignes) == 1:
        texte = f"{MOIS[lignes[0].periode.month - 1].capitalize()} non réglé · {eur(reste)}"
    else:
        texte = f"{len(lignes)} loyers non réglés · {eur(reste)}"
    fiche.badge(texte, "rouge", url)
    return lignes


CONFIRMER_NE_PAS_REVISER = "Ne pas réviser le loyer cette année ? Le rappel reviendra à la prochaine date anniversaire."
CONFIRMER_NON_DISPONIBLE = "Ne pas demander l'attestation d'assurance cette année ? Elle sera redemandée à la prochaine date anniversaire."


def revision_en_attente(bail):
    """Date anniversaire de la révision à faire (pas encore calculée), sinon None."""
    if not bail.actif or not bail.revision_annuelle or not bail.rappel_revision:
        return None
    return next((l["anniversaire"] for l in bail.historique_revisions() if l["statut"] == "a_faire"), None)


def _assurance(fiche, bail, locataire=None):
    """Ligne « Assurance habitation » de l'encart, avec « Demander » quand l'attestation manque, ou « Non disponible »
    pour ne pas la demander à cette échéance."""
    from .rappels import _ajouter_mois, assurance_non_disponible, echeance_assurance

    d = bail.date_attestation_assurance
    demander = None
    locataire = locataire or next(iter(bail.locataires.all()), None)
    if locataire and locataire.email:
        demander = ("Demander", reverse("admin:patrimoine_locataire_contacter", args=[locataire.pk])
                    + f"?motif=assurance&retour={_a('bail', bail.pk)}")
    aujourdhui = timezone.localdate()
    manquante = not d or d < aujourdhui - timedelta(days=365)
    echeance = echeance_assurance(bail, aujourdhui)
    if manquante and assurance_non_disponible(bail, echeance):
        fiche.info("Assurance habitation", "Non disponible cette année",
                   f"pas demandée pour l'échéance du {echeance:%d/%m/%Y} · redemandée le {_ajouter_mois(echeance, 12):%d/%m/%Y}")
        return
    non_disponible = (("Non disponible", reverse("assurance_non_disponible", args=[bail.pk]), CONFIRMER_NON_DISPONIBLE,
                       "Ne pas demander l'attestation cette année : elle revient à la prochaine échéance")
                      if bail.actif and bail.rappel_assurance else None)
    if not d:
        fiche.info("Assurance habitation", "Attestation non reçue", "rappel annuel activé" if bail.rappel_assurance else "",
                   "orange", demander, envoi=non_disponible)
    elif manquante:
        fiche.info("Assurance habitation", "Attestation à renouveler", f"dernière reçue le {d:%d/%m/%Y}", "orange", demander,
                   envoi=non_disponible)
    else:
        fiche.info("Assurance habitation", f"Reçue le {d:%d/%m/%Y}", "rappel annuel activé" if bail.rappel_assurance else "")


def _etat_assurance(fiche):
    """« Assurance : Reçue le … » pour le résumé de la rubrique (l'attestation manquante est déjà un point à traiter)."""
    ligne = next((i for i in fiche.bref if i["etiquette"] == "Assurance habitation" and not i["classe"]), None)
    return f"Assurance : {ligne['valeur']}" if ligne else ""


def _depot(fiche, bail):
    detenu = bail.depot_detenu
    mouvements = list(bail.mouvements_depot.all())
    if not mouvements:
        detail = "aucun mouvement enregistré" + (f" · {eur(bail.depot_garantie)} prévu au bail" if bail.depot_garantie else "")
    else:
        dernier = max(mouvements, key=lambda m: m.date)
        detail = f"{dernier.get_type_display().split(' (')[0].lower()} le {dernier.date:%d/%m/%Y}"
    bouton = None
    if bail.actif and detenu < bail.depot_garantie:
        bouton = ("Encaisser", reverse("depot_bail", args=[bail.pk, "encaisser"]))
    elif detenu > 0 and not bail.actif:
        bouton = ("Restituer", reverse("depot_bail", args=[bail.pk, "restituer"]))
    alerte = False
    if detenu < 0:
        detail += " · plus rendu qu'encaissé : un encaissement est sans doute sur un autre bail"
        alerte = True
    elif bail.depot_garantie and detenu > bail.depot_garantie:
        detail += f" · plus que les {eur(bail.depot_garantie)} prévus au bail : vérifiez les mouvements"
        alerte = True
    fiche.info("Dépôt de garantie", f"{eur(detenu)} détenu{'s' if detenu >= 2 else ''}", detail,
               "orange" if bouton or alerte else "", bouton)


def _historique_loyers(bail):
    """Tableau des 24 derniers loyers du bail, pour l'onglet « Historique »."""
    lignes = list(bail.echeances.prefetch_related("paiements").order_by("-periode")[:24])
    if not lignes:
        return format_html('<h2>Loyers</h2><p class="help">Aucun loyer enregistré pour ce bail.</p>')
    statuts = {"paye": ("Payé", "ok"), "partiel": ("Partiel", "orange"), "a_payer": ("À payer", "gris")}
    aujourdhui = timezone.localdate()
    corps = []
    for e in lignes:
        libelle, classe = statuts.get(e.statut, (e.get_statut_display(), "gris"))
        if e.statut != "paye" and e.date_exigibilite <= aujourdhui:
            libelle, classe = ("Non réglé" if e.statut == "a_payer" else "Partiel"), "rouge"
        paye_le = max((p.date for p in e.paiements.all()), default=None)
        corps.append((_a("echeance", e.pk), f"{MOIS[e.periode.month - 1]} {e.periode.year}", eur(e.total), eur(e.montant_paye),
                      f"{paye_le:%d/%m/%Y}" if paye_le else "–", classe, libelle))
    return format_html(
        '<h2>Loyers</h2><div class="tableau-defilant"><table class="historique-loyers"><thead><tr><th>Mois</th><th>Dû</th><th>Payé</th>'
        '<th>Le</th><th>Statut</th></tr></thead><tbody>{}</tbody></table></div><p class="help">Les 24 derniers mois. <a href="{}">Tous les loyers de ce bail</a></p>',
        format_html_join("", '<tr><td><a href="{}">{}</a></td><td>{}</td><td>{}</td><td>{}</td><td><span class="pill {}">{}</span></td></tr>', corps),
        reverse("admin:patrimoine_echeance_changelist") + f"?bail={bail.pk}")


def _documents_bail(bail):
    """Menus « État des lieux » et « Modèles Word »."""
    from .models import ModeleDocument

    tous = list(bail.etats_des_lieux.order_by("date", "pk"))
    signes = {t for t in ("entree", "sortie") if any(e.type == t and e.signe_le for e in tous)}
    edl = []
    # en tête du menu : les états des lieux signés (terminés), avec ✓
    for e in tous:
        if e.signe_le:
            edl.append((f"✓ État des lieux d'{'entrée' if e.type == 'entree' else 'sortie'} du {e.date:%d/%m/%Y}", reverse("document_edl", args=[e.pk]), True))
    # puis la saisie sur téléphone ou PC, avec les photos, tant que l'état des lieux n'est pas signé
    for type_edl, libelle in (("entree", "d'entrée"), ("sortie", "de sortie")):
        en_cours = max((e for e in tous if e.type == type_edl and e.signe_le is None), key=lambda e: e.pk, default=None)
        if en_cours and en_cours.date:
            edl.append((f"Reprendre l'état des lieux {libelle} du {en_cours.date:%d/%m/%Y}", reverse("edl_commencer", args=[bail.pk, type_edl]), False))
        elif en_cours or type_edl not in signes:
            edl.append((f"Faire l'état des lieux {libelle} (pièce par pièce, photos)", reverse("edl_commencer", args=[bail.pk, type_edl]), False))
    # fiches vierges : inutiles une fois l'état des lieux signé
    for type_edl, libelle in (("entree", "d'entrée"), ("sortie", "de sortie")):
        if type_edl not in signes:
            edl.append((f"Fiche d'état des lieux {libelle} (PDF)", reverse("document_edl_vierge", args=[bail.pk, type_edl]), True))
    if bail.lot.meuble or bail.type in TYPES_MEUBLES:
        edl += [("Inventaire du mobilier – entrée (PDF)", reverse("document_inventaire", args=[bail.pk, "entree"]), True),
                ("Inventaire du mobilier – sortie (PDF)", reverse("document_inventaire", args=[bail.pk, "sortie"]), True)]
    for e in tous:
        if not e.signe_le:
            edl.append((f"État des lieux d'{'entrée' if e.type == 'entree' else 'sortie'} du {e.date:%d/%m/%Y}", reverse("document_edl", args=[e.pk]), True))
    word = []
    for m in ModeleDocument.objects.filter(actif=True):
        if not m.convient(bail) or (m.type == ModeleDocument.Type.CAUTION and not bail.garants.exists()):
            continue
        url = reverse("remplir_modele", args=[m.pk, bail.pk])
        if m.type == ModeleDocument.Type.EDL:
            word += [(f"{m.nom} – entrée", url + "?edl=entree", False), (f"{m.nom} – sortie", url + "?edl=sortie", False)]
        else:
            word.append((m.nom, url, False))
    from .annexes_bail import annexes_cochees, pieces_dpe_du_lot

    avec_fichier = [a for a in annexes_cochees(bail) if a.a_un_fichier]
    word += [(f"Annexe : {a.nom}", reverse("annexe_bail", args=[a.pk]), True) for a in avec_fichier]
    dpe = pieces_dpe_du_lot(bail)
    word += [(f"Annexe : {libelle}", reverse("lot_fichier_dpe", args=[bail.lot_id, champ]), True) for champ, libelle in dpe]
    if avec_fichier or dpe:
        word.append(("Toutes les annexes (zip)", reverse("annexes_du_bail_zip", args=[bail.pk]), False))
    return edl, word


def fiche_bail(bail):
    locataires = list(bail.locataires.all())
    noms = ", ".join(str(l) for l in locataires)
    f = Fiche(f"Bail de {nom_lot(bail.lot)}" + (f" · {noms}" if noms else ""))
    if bail.actif:
        f.badge("En cours", "ok")
    else:
        f.badge("Terminé" + (f" le {bail.date_fin:%d/%m/%Y}" if bail.date_fin else ""), "gris")
    url_loyers = reverse("admin:patrimoine_echeance_changelist") + f"?bail={bail.pk}"
    retard = badge_impayes(f, [bail], url_loyers)
    f.sous_titre = [bail.get_type_display(), f"depuis le {bail.date_debut:%d/%m/%Y}"
                    + (f" jusqu'au {bail.date_fin:%d/%m/%Y}" if bail.date_fin else ""),
                    f"{eur(bail.loyer_cc)} charges comprises ({eur(bail.loyer_hc)} + {eur(bail.charges)})" if bail.charges
                    else f"{eur(bail.loyer_hc)} hors charges", bail.lot.bien.proprietaire.nom]
    f.lien("biens", nom_lot(bail.lot), _a("lot", bail.lot_id), sur="Lot")
    for l in locataires:
        f.lien("personne", str(l), _a("locataire", l.pk), sur="Locataire")
    f.lien("loyers", "Loyers de ce bail", url_loyers, sur=f"{len(retard)} non réglé{'s' if len(retard) > 1 else ''}" if retard else "Loyers")

    edl, word = _documents_bail(bail)
    attente = revision_en_attente(bail)
    from .models import ModeleDocument

    # le bail se fait d'abord avec le modèle Word de l'utilisateur (bail complet) ; le PDF de l'appli n'est qu'un résumé
    modeles_bail = [m for m in ModeleDocument.objects.filter(actif=True, type__in=["bail_nu", "bail_meuble", "bail_garage", "bail_societe"]) if m.convient(bail)]
    baux_word = []
    for m in modeles_bail:
        url = reverse("remplir_modele", args=[m.pk, bail.pk])
        nom = "" if len(modeles_bail) == 1 else f" – {m.nom}"
        baux_word += [(f"Bail en Word{nom}", url, False), (f"Bail en PDF{nom}", url + "?format=pdf", True)]
    if baux_word:
        f.action("word", "Bail", sous=baux_word, titre="Bail rempli avec votre modèle Word, en Word ou en PDF")
    garant = bail.garants.first()
    if garant:
        url = reverse("acte_cautionnement", args=[garant.pk])
        f.action("word", "Acte de caution", sous=[("Acte de caution en Word", url, False),
                                                  ("Acte de caution en PDF", url + "?format=pdf", True)])
    if baux_word:
        f.dans_menu("Résumé du bail (PDF de l'appli)", reverse("document_bail", args=[bail.pk]), nouvel_onglet=True)
    else:
        f.action("pdf", "Bail PDF", reverse("document_bail", args=[bail.pk]), nouvel_onglet=True,
                 titre="Résumé du bail fait par l'appli : ajoutez votre modèle Word de bail dans Modèles location pour le bail complet")
    f.action("edl", "État des lieux", sous=edl)
    f.action("quittance", "Quittance", reverse("envoyer_quittance") + f"?bail={bail.pk}")
    f.action("reviser", "Réviser le loyer", reverse("revision_loyer", args=[bail.pk]), point=bool(attente),
             titre=f"Révision en attente depuis le {attente:%d/%m/%Y}" if attente else "")
    if retard:
        f.action("mail", "Relancer", reverse("relances_impayes") + f"?bail={bail.pk}")
    if bail.depot_garantie:
        recu = reverse("recu_depot_bail", args=[bail.pk])
        f.action("depot", "Reçu de dépôt", sous=[("Envoyer au locataire (PDF)", reverse("envoyer_recu_depot", args=[bail.pk]), False),
                                                 ("Reçu en Word", recu, False), ("Reçu en PDF", recu + "?format=pdf", True)])
    if word:
        f.action("word", "Modèles Word", sous=word)
    if bail.actif:
        f.action("depart", "Déclarer un départ", reverse("admin:patrimoine_changementlocataire_add")
                 + f"?lot={bail.lot_id}&bail_sortant={bail.pk}")
    if not retard:
        f.dans_menu("Relancer un impayé", reverse("relances_impayes") + f"?bail={bail.pk}")
    if attente:
        f.pastilles["revisions"] = 1

    # En bref
    charges = f" + {eur(bail.charges)} de charges" if bail.charges else " hors charges"
    detail = [bail.get_mode_charges_display().split(" avec")[0].lower() if bail.charges else "",
              f"payé le {bail.jour_echeance}{'er' if bail.jour_echeance == 1 else ''}, {'d’avance' if bail.paiement_a_echoir else 'à terme échu'}"]
    aujourdhui = timezone.localdate()
    if bail.reduction_montant and bail.reduction_debut and bail.reduction_debut <= aujourdhui and (not bail.reduction_fin or aujourdhui <= bail.reduction_fin):
        detail.append(f"réduction de {eur(bail.reduction_montant)}" + (f" jusqu'au {bail.reduction_fin:%d/%m/%Y}" if bail.reduction_fin else ""))
    f.info("Loyer actuel", eur(bail.loyer_hc) + charges, " · ".join(d for d in detail if d))
    if not bail.revision_annuelle:
        f.info("Révision", "Pas de révision prévue au bail")
    else:
        irl = f"IRL de référence {bail.irl_trimestre} : {bail.irl_valeur}".replace(".", ",") if bail.irl_trimestre and bail.irl_valeur \
            else "IRL de référence à compléter"
        if bail.irl_trimestre and bail.irl_valeur and bail.irl_date_parution:
            irl += f", publié le {bail.irl_date_parution:%d/%m/%Y}"
        if attente:
            f.info("Prochaine révision", f"En attente depuis le {attente:%d/%m/%Y}", irl, "orange",
                   ("Réviser", reverse("revision_loyer", args=[bail.pk])),
                   envoi=("Ne pas réviser", reverse("ne_pas_reviser", args=[bail.pk]), CONFIRMER_NE_PAS_REVISER,
                          "Garder le loyer actuel : la révision repart pour un an"))
        elif bail.actif and bail.prochaine_revision():
            f.info("Prochaine révision", f"Le {bail.prochaine_revision():%d/%m/%Y}", irl)
    _depot(f, bail)
    if bail.type not in ("commercial", "professionnel", "parking"):
        _assurance(f, bail)
    garants = list(bail.garants.all())
    if garants:
        f.info("Garantie", f"{len(garants)} garant{'s' if len(garants) > 1 else ''}",
               ", ".join(dict.fromkeys(g.get_type_caution_display().lower() for g in garants)), bouton=("Voir", "#garants"))
    elif bail.type_garantie:
        f.info("Garantie", bail.get_type_garantie_display().split(" (")[0], bail.detail_garantie)
    f.contenu("historique", _historique_loyers(bail))

    # résumés des rubriques repliées
    f.resume("general", _joindre(bail.get_type_display(), f"depuis le {bail.date_debut:%d/%m/%Y}"
                                 + (f" jusqu'au {bail.date_fin:%d/%m/%Y}" if bail.date_fin else ""), noms, _etat_assurance(f)))
    f.resume("argent", _joindre(eur(bail.loyer_hc) + charges, f"dépôt {eur(bail.depot_detenu)} détenu",
                                f"{len(garants)} garant{'s' if len(garants) > 1 else ''}" if garants
                                else (bail.type_garantie and bail.get_type_garantie_display().split(" (")[0])))
    f.resume("compteurs", "Relevés des compteurs à l'entrée et à la sortie")
    if not bail.revision_annuelle:
        f.resume("revisions", "Pas de révision prévue au bail")
    elif attente:
        f.resume("revisions", f"Révision en attente depuis le {attente:%d/%m/%Y}", manque=True)
    else:
        prochaine = bail.actif and bail.prochaine_revision()
        f.resume("revisions", _joindre(prochaine and f"Prochaine révision le {prochaine:%d/%m/%Y}",
                                       bail.irl_trimestre and f"IRL {bail.irl_trimestre}") or "Révision annuelle",
                 manque=not (bail.irl_trimestre and bail.irl_valeur))
    f.resume("garants", _joindre(", ".join(dict.fromkeys(str(g) for g in garants)) if garants else "Aucun garant",
                                 "pièces annexées et documents pré-remplis"))
    f.resume("historique", f"{len(retard)} loyer{'s' if len(retard) > 1 else ''} non réglé{'s' if len(retard) > 1 else ''}"
             if retard else "Les 24 derniers loyers", manque=bool(retard))
    return f


def fiche_locataire(locataire):
    from .models import Bail

    baux = list(locataire.baux.select_related("lot__bien__proprietaire").order_by("-actif", "-date_debut"))
    bail = next((b for b in baux if b.actif), None)
    f = Fiche(str(locataire))
    if bail:
        f.badge("Présent", "ok")
    elif baux:
        f.badge("Parti", "gris")
    else:
        f.badge("À venir (sans bail)", "bleu")
    if bail:
        badge_impayes(f, [bail], reverse("admin:patrimoine_echeance_changelist") + f"?bail={bail.pk}")
    dernier = bail or (baux[0] if baux else None)
    if dernier:
        f.sous_titre.append(f"{nom_lot(dernier.lot)} depuis le {dernier.date_debut:%d/%m/%Y}" if bail else
                            f"Parti de {nom_lot(dernier.lot)}" + (f" le {dernier.date_fin:%d/%m/%Y}" if dernier.date_fin else ""))
    if locataire.est_societe:
        f.badge("Société", "bleu")
        f.sous_titre += [x for x in (locataire.rcs_texte, locataire.representant and f"représentée par {locataire.representant}") if x]
    if locataire.email:
        f.sous_titre.append(locataire.email)
    if locataire.telephone:
        f.sous_titre.append(locataire.telephone)
    # accès rapides : ses baux (le lot s'ouvre depuis le bail) et ses loyers
    for b in baux[:3]:
        f.lien("baux", nom_lot(b.lot), _a("bail", b.pk), sur=f"Bail en cours · {eur(b.loyer_cc)} CC" if b.actif else "Ancien bail")
    if dernier:
        f.lien("loyers", "Loyers", reverse("admin:patrimoine_echeance_changelist") + f"?bail={dernier.pk}", sur=nom_lot(dernier.lot))

    if locataire.email:
        f.action("mail", "Contacter", reverse("admin:patrimoine_locataire_contacter", args=[locataire.pk]) + f"?retour={_a('locataire', locataire.pk)}")
    if dernier:
        f.action("quittance", "Quittance", reverse("envoyer_quittance") + f"?bail={dernier.pk}")
        if bail and impayes(bail):
            f.action("mail", "Relancer", reverse("relances_impayes") + f"?bail={bail.pk}")
        edl, word = _documents_bail(dernier)
        if word:
            f.action("word", "Modèles Word", sous=word)
    if bail:
        seul = "" if bail.locataires.count() < 2 else f"&locataire_sortant={locataire.pk}"  # colocation : seulement lui par défaut
        f.action("depart", "Déclarer un départ", reverse("admin:patrimoine_changementlocataire_add") + f"?lot={bail.lot_id}&bail_sortant={bail.pk}{seul}")
    elif not baux:
        f.action("nouveau", "Créer son bail", reverse("admin:patrimoine_bail_add") + f"?locataires={locataire.pk}")

    if bail:
        f.info("Logement", nom_lot(bail.lot), f"{bail.get_type_display()} · depuis le {bail.date_debut:%d/%m/%Y}",
               bouton=("Ouvrir le bail", _a("bail", bail.pk)))
        f.info("Loyer", f"{eur(bail.loyer_cc)} charges comprises" if bail.charges else f"{eur(bail.loyer_hc)} hors charges",
               f"payé le {bail.jour_echeance}{'er' if bail.jour_echeance == 1 else ''} du mois")
        retard = impayes(bail)
        if retard:
            f.info("Loyers non réglés", eur(sum((e.reste_du for e in retard), Decimal(0))),
                   ", ".join(f"{MOIS[e.periode.month - 1]} {e.periode.year}" for e in retard[:3]) + ("…" if len(retard) > 3 else ""),
                   "rouge", ("Relancer", reverse("relances_impayes") + f"?bail={bail.pk}"))
        _depot(f, bail)
        if bail.type not in (Bail.Type.COMMERCIAL, Bail.Type.PROFESSIONNEL, Bail.Type.PARKING):
            _assurance(f, bail, locataire)
    elif dernier:
        _depot(f, dernier)
    garants = list(locataire.garants.all())
    if garants:
        f.info("Garants", ", ".join(dict.fromkeys(str(g) for g in garants)), bouton=("Voir", "#garants"))
    documents = locataire.documents.count()
    f.pastilles["documents"] = documents or None
    f.resume("general", _joindre(locataire.rcs_texte if locataire.est_societe else "", locataire.email, locataire.telephone,
                                 _etat_assurance(f)) or "Coordonnées à compléter", manque=not (locataire.email or locataire.telephone))
    f.resume("documents", f"{documents} document{'s' if documents > 1 else ''}" if documents else "Aucun document")
    f.resume("garants", ", ".join(dict.fromkeys(str(g) for g in garants)) if garants else "Aucun garant")
    return f


def _joindre(*morceaux):
    return " · ".join(m for m in morceaux if m)


def fiche_lot(lot):
    bail = lot.bail_actif
    vendu = lot.vendu or lot.bien.vendu
    f = Fiche(nom_lot(lot) if lot.designation.strip().lower() != lot.bien.nom.strip().lower() else lot.designation)
    if vendu:
        f.badge("Vendu" + (f" le {lot.date_vente:%d/%m/%Y}" if lot.date_vente else ""), "gris")
    elif bail:
        f.badge("Loué", "ok")
    elif lot.exploitation == "courte":
        f.badge("Courte durée", "bleu")
    else:
        f.badge("Vacant", "orange")
    if lot.lmnp:
        f.badge("LMNP", "gris")
    if bail:
        badge_impayes(f, [bail], reverse("admin:patrimoine_echeance_changelist") + f"?bail={bail.pk}")
    # accès rapides : le bien et le bail en cours (un seul accès au bail, avec le nom du locataire)
    f.lien("biens", lot.bien.nom, _a("bien", lot.bien_id), sur="Bien")
    if bail:
        noms = ", ".join(str(l) for l in bail.locataires.all()) or "sans locataire"
        f.lien("baux", noms, _a("bail", bail.pk), sur=f"Bail en cours · {eur(bail.loyer_cc)} CC")
    if lot.exploitation == "courte":
        f.lien("lcd", "Suivi des séjours", reverse("suivi_lcd") + f"?lot={lot.pk}", sur="Courte durée")

    loyer = lot.loyer_propose or (bail.loyer_cc if bail else "")
    if bail:
        f.action("depart", "Déclarer un départ", reverse("admin:patrimoine_changementlocataire_add") + f"?lot={lot.pk}&bail_sortant={bail.pk}")
    elif not vendu:
        f.action("nouveau", "Nouveau bail", reverse("admin:patrimoine_bail_add") + f"?lot={lot.pk}", principale=lot.exploitation != "courte")
    if not vendu:
        f.action("annonces", "Créer une annonce", f"{reverse('admin:patrimoine_annonce_add')}?lot={lot.pk}&loyer_cc={loyer}"
                 f"&charges={bail.charges if bail else ''}&depot_garantie={bail.depot_garantie if bail else ''}")
        f.action("candidatures", "Formulaire de candidature", f"{reverse('admin:patrimoine_candidature_add')}?lot={lot.pk}")
    nb_photos = lot.photos.count()
    if nb_photos:
        f.action("photo", "Photos (zip)", reverse("photos_zip", args=[lot.pk]))

    # résumés des rubriques repliées
    logement = lot.type in ("appartement", "maison", "studio")
    f.resume("general", _joindre(lot.get_type_display() + (" meublé" if lot.meuble else ""), lot.surface and m2(lot.surface),
                                 lot.nb_pieces and f"{lot.nb_pieces} pièce{'s' if lot.nb_pieces > 1 else ''}", lot.etage),
             manque=logement and not lot.surface)
    jour = date.today()
    periodes = lot.periodes_exploitation()
    en_cours = next((p for p in periodes if (p[1] is None or p[1] <= jour) and (p[2] is None or p[2] >= jour)), None)
    depuis = en_cours[1] if en_cours else None
    a_venir = next((c for c in lot.changements_exploitation.all() if c.date and c.date > jour), None)
    f.resume("exploitation", _joindre(lot.get_exploitation_display() + (f" depuis le {depuis:%d/%m/%Y}" if depuis else ""),
                                      a_venir and f"{a_venir.get_exploitation_display()} à partir du {a_venir.date:%d/%m/%Y}",
                                      lot.lmnp and "LMNP",
                                      lot.tourisme_classe and "meublé de tourisme classé",
                                      lot.taux_tva and lot.get_taux_tva_display()))
    chaudiere = ""
    manque_chaudiere = False
    if lot.chaudiere_gaz:
        d = lot.date_entretien_chaudiere
        manque_chaudiere = not d or d < timezone.localdate() - timedelta(days=365)
        chaudiere = f"chaudière gaz entretenue le {d:%d/%m/%Y}" if d else "entretien de la chaudière à renseigner"
    f.resume("chauffage", _joindre(lot.mode_chauffage and f"Chauffage {lot.get_mode_chauffage_display().lower()}",
                                   lot.mode_eau_chaude and f"eau chaude {lot.get_mode_eau_chaude_display().lower()}",
                                   chaudiere, lot.pdl and f"PDL {lot.pdl}") or "Chauffage, eau chaude et compteur à renseigner",
             manque=(logement and not lot.mode_chauffage) or manque_chaudiere)
    alertes_dpe = lot.dpe_alertes() if logement else []
    grave = next((a for a in alertes_dpe if a["niveau"] in ("rouge", "orange")), None)
    fin_dpe = lot.dpe_fin_validite
    if lot.classe_dpe:
        dpe = _joindre(f"Classe {lot.classe_dpe}", grave["texte"] if grave else (f"valable jusqu'au {fin_dpe:%d/%m/%Y}" if fin_dpe else ""),
                       lot.fichier_dpe and "PDF joint")
    else:
        dpe = "DPE à compléter" if logement else "Pas de DPE renseigné"
    f.resume("dpe", dpe, manque=bool(grave) or (logement and not lot.classe_dpe))
    f.resume("annexes", _joindre(lot.code_porte and f"code {lot.code_porte}", lot.cave and f"cave {lot.cave}",
                                 lot.parking and f"parking {lot.parking}", lot.clause_particuliere and "clause particulière")
             or "Code porte, cave, parking, équipements et clause particulière")
    pieces = lot.liste_pieces() if (lot.configuration or lot.pieces.strip()) else []
    f.resume("configuration", ", ".join(pieces[:6]) + ("…" if len(pieces) > 6 else "") if pieces else "Pièces du logement à indiquer",
             manque=logement and not pieces)
    f.resume("relocation", _joindre(lot.loyer_propose and f"Loyer proposé {eur(lot.loyer_propose)}",
                                    f"{nb_photos} photo{'s' if nb_photos > 1 else ''}" if nb_photos else "aucune photo"))
    nb_baux = lot.baux.count()
    f.resume("baux", (f"{nb_baux} bail" if nb_baux == 1 else f"{nb_baux} baux") + (" dont 1 en cours" if bail else "") if nb_baux else "Aucun bail")
    f.resume("vente", ("Vendu" + (f" le {lot.date_vente:%d/%m/%Y}" if lot.date_vente else "")) if vendu else "Non vendu")
    f.resume("notes", (lot.notes.strip().splitlines() or [""])[0][:90] or "Aucune note")
    return f


def fiche_bien(bien):
    from . import declarations, dossiers

    lots = list(bien.lots.all())
    f = Fiche(bien.nom)
    f.vignette = bien.photo_carte
    if bien.vendu:
        f.badge("Vendu" + (f" le {bien.date_vente:%d/%m/%Y}" if bien.date_vente else ""), "gris")
    f.badge(bien.regime_court + (" micro" if bien.micro else ""), "bleu")
    loues = sum(1 for lot in lots if lot.bail_actif or (lot.exploitation == "courte" and not lot.vendu))
    f.badge(f"{len(lots)} lot{'s' if len(lots) > 1 else ''}" + (f" · {loues} loué{'s' if loues > 1 else ''}" if lots else ""), "ok" if loues else "gris")
    f.sous_titre = [x for x in (bien.adresse, f"{bien.code_postal} {bien.ville}".strip()) if x]
    f.lien("personne", bien.proprietaire.nom, _a("proprietaire", bien.proprietaire_id), sur="Propriétaire")
    if bien.agence_id:
        f.lien("cles", str(bien.agence), _a("agencegestion", bien.agence_id), sur="Géré par l'agence")

    if not bien.vendu:
        f.action("nouveau", "Ajouter un lot", reverse("admin:patrimoine_lot_add") + f"?bien={bien.pk}", principale=True)
    dossier = dossiers.dossier_du_bien(bien.pk)
    factures = reverse("admin:patrimoine_piececomptable_changelist")
    f.action("facture", "Dépenses du bien", f"{factures}?dossier={dossier['code']}&bien={bien.pk}" if dossier else f"{factures}?bien={bien.pk}")
    if dossier:
        annee = timezone.localdate().year - 1
        url, _ = declarations._lien_formulaire(dossier["formulaire"], dossier["proprietaire"], annee, None)
        if dossier["formulaire"] == "2072":
            url += f"&bien={bien.pk}"  # seul ce bien coché
        f.action("declarations", "Déclaration fiscale", url, titre=f"Déclaration {annee} où compte ce bien")

    f.resume("general", _joindre(bien.adresse, f"{bien.code_postal} {bien.ville}".strip(), bien.syndic_id and f"syndic {bien.syndic}",
                                 f"acquis le {bien.date_acquisition:%d/%m/%Y}" if bien.date_acquisition else "date d'acquisition à saisir"),
             manque=not bien.date_acquisition)
    f.resume("lots", " · ".join(lot.designation for lot in lots[:6]) + ("…" if len(lots) > 6 else "") if lots else "Aucun lot : ajoutez-en un",
             manque=not lots)
    f.resume("fiscal", _joindre(bien.get_regime_fiscal_display(), bien.regime_fiscal in bien.REGIMES_MICRO_POSSIBLE and bien.get_option_fiscale_display(),
                                bien.residence_principale and "résidence principale"), manque=bien.regime_a_verifier)
    communs = [champ.verbose_name.lower() for champ in bien._meta.fields
               if champ.name in ("gardiennage", "ascenseur", "interphone", "local_velos", "chauffage_collectif", "eau_chaude_collective",
                                 "antenne_tv", "fibre", "vide_ordures", "espaces_verts") and getattr(bien, champ.name)]
    f.resume("immeuble", _joindre(bien.type_habitat and bien.get_type_habitat_display(), bien.regime_juridique and bien.get_regime_juridique_display(),
                                  ", ".join(communs) if communs else "aucun équipement commun coché"),
             manque=not bien.type_habitat)
    f.resume("zone", ("Zone tendue" + (" · encadrement des loyers" if bien.encadrement_loyers else "")) if bien.zone_tendue
             else ("Encadrement des loyers" if bien.encadrement_loyers else "Hors zone tendue"))
    f.resume("agence", f"{bien.agence}" + (f" depuis le {bien.agence_depuis:%d/%m/%Y}" if bien.agence_depuis else "") if bien.agence_id
             else "Géré en direct")
    f.resume("vente", _joindre("Vendu" + (f" le {bien.date_vente:%d/%m/%Y}" if bien.date_vente else ""), bien.prix_vente and eur(bien.prix_vente))
             if bien.vendu else "Non vendu")
    f.resume("notes", (bien.notes.strip().splitlines() or [""])[0][:90] or "Aucune note")
    return f
