"""Envois automatiques (Paramètres › Envois et automatisations › Envois automatiques), à la manière de Qalimo : vous
choisissez ce qui part seul, ce que l'appli prépare pour vous (« Me demander » : à valider dans À faire) et ce qui reste
éteint.

- Quittance : dès que le loyer est entièrement encaissé, ou le jour choisi du mois suivant (PDF joint).
- Avis d'échéance : quelques jours avant la date de paiement du bail (montant et date, sans pièce jointe).
- Relances d'impayé en 3 paliers : rappel courtois, relance ferme (garant informé si coché), mise en demeure (lettre
  jointe), cette dernière toujours préparée et jamais envoyée sans validation. Un palier n'est pas sauté : le suivant
  attend que le précédent soit parti (ou ignoré) et respecte l'écart de jours entre les deux paliers.
- Attestation d'assurance : à la date anniversaire, puis relancée tant qu'elle n'est pas notée reçue sur le bail.

Chaque envoi se règle bail par bail (fiche du bail, bloc « Envois automatiques », tout éteint par défaut) ; Paramètres ›
Envois automatiques garde les délais, les textes et la copie, communs à tous les baux.

Garde-fous : une clé par envoi (jamais deux fois la même quittance ou le même palier), rien d'antérieur à l'activation
de l'envoi sur le bail (pas de quittances de l'an dernier, pas de relance automatique d'un vieil impayé suivi à la main),
aucun envoi pour un bien géré par une agence. Tout passe par la tâche quotidienne."""
import logging
from datetime import datetime, timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from .models import Bail, Echeance, EnvoiAutomatique, ReglagesEnvois, Relance

journal = logging.getLogger(__name__)
T = EnvoiAutomatique.Type
S = EnvoiAutomatique.Statut
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

TEXTES = {
    "quittance": "{bonjour}\n\nVeuillez trouver ci-joint la quittance de loyer {du_mois} pour {logement}.\n\n"
                 "Je vous remercie pour votre règlement.\n\nBien cordialement,\n{signature}",
    "avis": "{bonjour}\n\nPour rappel, le loyer {du_mois} pour {logement}, soit {montant}, est à régler au plus tard "
            "le {date_paiement}.\n\nSi votre virement est déjà programmé, merci de ne pas tenir compte de ce message.\n\n"
            "Bien cordialement,\n{signature}",
    "rappel": "{bonjour}\n\nSauf erreur de ma part, je n'ai pas encore reçu le règlement de {loyers_concernes} pour "
              "{logement}, soit {montant}.\n\nIl s'agit sans doute d'un simple oubli. Je vous remercie de bien vouloir "
              "effectuer ce règlement dans les meilleurs délais.\n\nSi vous l'avez déjà fait, merci de ne pas tenir compte "
              "de ce message.\n\nBien cordialement,\n{signature}",
    "assurance": "{bonjour}\n\nComme chaque année, je vous remercie de bien vouloir me transmettre l'attestation "
                 "d'assurance habitation pour {logement}, comme le prévoit votre bail.\n\nIl vous suffit de répondre à ce "
                 "message en joignant l'attestation.\n\nBien cordialement,\n{signature}",
}
VARIABLES = {
    "quittance": "{bonjour} {du_mois} {logement} {montant} {signature}",
    "avis": "{bonjour} {du_mois} {logement} {montant} {date_paiement} {signature}",
    "rappel": "{bonjour} {loyers_concernes} {logement} {montant} {signature}",
    "assurance": "{bonjour} {logement} {signature}",
}
ATTENTE_ANCIENS_JOURS = 31  # impayé ou anniversaire plus ancien que l'activation − 31 jours : reste suivi à la main


def texte_modele(reglages, code):
    return (getattr(reglages, f"texte_{code}") or "").strip() or TEXTES[code]


class _Variables(dict):
    def __missing__(self, cle):
        return "{" + cle + "}"


def remplir(modele, **valeurs):
    """Remplace les {variables} ; une accolade mal fermée dans un texte modifié ne bloque pas l'envoi."""
    try:
        return modele.format_map(_Variables(valeurs))
    except (ValueError, IndexError):
        for cle, valeur in valeurs.items():
            modele = modele.replace("{" + cle + "}", str(valeur))
        return modele


def _euros(montant):
    return f"{montant:,.2f}".replace(",", " ").replace(".", ",") + " €"


def _du_mois(periode):
    mois = f"{MOIS[periode.month - 1]} {periode.year}"
    return f"du mois d'{mois}" if mois[:1] in "aeiouéèêâ" else f"du mois de {mois}"


def _logement(bail):
    ville = bail.lot.bien.ville or ""
    if not ville:
        return f"le logement {bail.lot.designation}"
    return f"le logement d'{ville}" if ville[:1].lower() in "aeiouyéèêâh" else f"le logement de {ville}"


def _signature():
    from . import mails

    return mails._signature()


def _valeurs(bail, personnes=None):
    from . import mails

    personnes = list(bail.locataires.all()) if personnes is None else personnes
    return {"bonjour": mails._bonjour_locataires(personnes), "logement": _logement(bail), "signature": _signature()}


def _emails(personnes):
    return ", ".join(dict.fromkeys(p.email for p in personnes if p.email))


CHAMP_BAIL = {T.QUITTANCE: "quittance", T.AVIS: "avis", T.RAPPEL: "relance", T.RELANCE: "relance", T.GARANT: "relance",
              T.MISE_EN_DEMEURE: "relance", T.ASSURANCE: "assurance"}


def mode_du_bail(bail, type_envoi):
    """« seul », « demander » ou « eteint », réglé sur la fiche du bail. Un bien géré par une agence ne reçoit rien."""
    if bail.lot.bien.agence_id:
        return "eteint"
    return getattr(bail, f"{CHAMP_BAIL[type_envoi]}_auto")


def _preparer(reglages, mode, type_envoi, cle, bail, objet, texte, destinataires, echeance=None, toujours_valider=False):
    """Crée l'envoi (sauf s'il existe déjà) puis l'envoie, ou le laisse « à valider ». Renvoie l'envoi créé ou None."""
    existant = EnvoiAutomatique.objects.filter(cle=cle).first()
    if existant and existant.statut != S.ERREUR:
        return None
    statut = S.A_VALIDER if destinataires else S.SANS_ADRESSE  # « Envoyer seul » : devient « envoyé » juste après
    valeurs = {"type": type_envoi, "bail": bail, "echeance": echeance, "statut": statut, "destinataires": destinataires,
               "objet": objet[:255], "texte": texte}
    if existant:
        for champ, valeur in valeurs.items():
            setattr(existant, champ, valeur)
        existant.save()
        envoi = existant
    else:
        envoi = EnvoiAutomatique.objects.create(cle=cle, **valeurs)
    if destinataires and mode == "seul" and not toujours_valider:
        expedier(envoi, reglages)
    return envoi


def _pieces(envoi):
    """Pièces jointes, recalculées au moment de l'envoi : quittance PDF, lettre de mise en demeure."""
    if envoi.type == T.QUITTANCE and envoi.echeance_id:
        from django.utils.text import slugify

        from .views.loyers import pdf_echeance

        contenu, _, _ = pdf_echeance(envoi.echeance)
        nom = f"quittance-{envoi.echeance.periode:%Y-%m}-{slugify(envoi.bail.lot.bien.ville or 'loyer')}.pdf"
        return [(nom, contenu, "application/pdf")]
    if envoi.type == T.MISE_EN_DEMEURE:
        from . import relances
        from .views.loyers import _pdf_relance

        contenu, nom = _pdf_relance(envoi.bail, Relance.Niveau.MISE_EN_DEMEURE, relances.impayes(envoi.bail))
        return [(nom, contenu, "application/pdf")]
    return []


NIVEAUX = {T.RAPPEL: Relance.Niveau.RAPPEL, T.RELANCE: Relance.Niveau.RELANCE, T.GARANT: Relance.Niveau.GARANT,
           T.MISE_EN_DEMEURE: Relance.Niveau.MISE_EN_DEMEURE}


def encore_utile(envoi):
    """Ce qui a été réglé entre la préparation et l'envoi ne part plus (loyer payé, attestation reçue…)."""
    from . import relances

    if envoi.type == T.QUITTANCE:
        e = envoi.echeance
        return e is not None and e.statut == Echeance.Statut.PAYE and e.montant_paye >= e.total
    if envoi.type == T.AVIS:
        return not (envoi.echeance_id and envoi.echeance.statut != Echeance.Statut.A_PAYER)
    if envoi.type in NIVEAUX:
        return bool(relances.impayes(envoi.bail))
    if envoi.type == T.ASSURANCE:
        recue = envoi.bail.date_attestation_assurance
        if recue and recue >= timezone.localtime(envoi.cree_le).date():
            return False
        # marquée « Non disponible » pour l'échéance de cet envoi (clé « assurance:<bail>:<AAAAMMJJ>:<n> »)
        from .rappels import assurance_non_disponible
        try:
            anniversaire = datetime.strptime(envoi.cle.split(":")[2], "%Y%m%d").date()
        except (IndexError, ValueError):
            return True
        return not assurance_non_disponible(envoi.bail, anniversaire)
    return True


def expedier(envoi, reglages=None):
    """Envoie un envoi préparé (automatiquement ou sur « Envoyer » dans la liste à valider). Renvoie son statut."""
    from . import mails, relances

    reglages = reglages or ReglagesEnvois.charger()
    reglage_mail = mails.reglage()
    if not encore_utile(envoi):
        envoi.statut = S.SANS_OBJET
        envoi.save(update_fields=["statut"])
        return envoi.statut
    if not reglage_mail:
        envoi.statut = S.ERREUR
        envoi.save(update_fields=["statut"])
        return envoi.statut
    try:
        pieces = _pieces(envoi)
    except Exception:  # noqa: BLE001 — un PDF impossible ne doit pas bloquer les autres envois
        journal.exception("Envoi automatique : pièce jointe impossible (%s)", envoi.cle)
        pieces = None
    parti = pieces is not None and mails.envoyer(
        [d.strip() for d in envoi.destinataires.split(",")], envoi.objet, envoi.texte, reglage_mail, pieces_jointes=pieces,
        copie=[reglage_mail.adresse] if reglages.copie_a_moi else ())
    envoi.statut = S.ENVOYE if parti else S.ERREUR
    envoi.envoye_le = timezone.now() if parti else None
    envoi.save(update_fields=["statut", "envoye_le"])
    if parti and envoi.type in NIVEAUX:  # trace dans l'historique des relances du bail (comme une relance faite à la main)
        lignes = relances.impayes(envoi.bail)
        if lignes:
            relances.enregistrer(envoi.bail, NIVEAUX[envoi.type], lignes, Relance.Mode.MAIL)
    return envoi.statut


# --- ce qui est à envoyer aujourd'hui -------------------------------------------------------------------------------

def quittances(reglages, aujourdhui):
    deja = set(EnvoiAutomatique.objects.filter(type=T.QUITTANCE).exclude(statut=S.ERREUR).values_list("cle", flat=True))
    n = 0
    for e in (Echeance.objects.filter(nature=Echeance.Nature.LOYER, statut=Echeance.Statut.PAYE, non_recouvrable_le__isnull=True,
                                      bail__quittance_auto_depuis__isnull=False).exclude(bail__quittance_auto="eteint")
              .select_related("bail__lot__bien").prefetch_related("bail__locataires", "paiements").order_by("periode")):
        cle = f"quittance:{e.pk}"
        mode = mode_du_bail(e.bail, T.QUITTANCE)
        if cle in deja or mode == "eteint" or e.periode < e.bail.quittance_auto_depuis.replace(day=1) or e.montant_paye < e.total:
            continue  # loyer soldé en partie par une remise : c'est un reçu, pas une quittance
        if reglages.quittance_quand == "jour":
            suivant = (e.periode.replace(day=28) + timedelta(days=4)).replace(day=1)
            if aujourdhui < suivant.replace(day=min(max(reglages.quittance_jour, 1), 28)):
                continue
        locataires = list(e.bail.locataires.all())
        texte = remplir(texte_modele(reglages, "quittance"), **_valeurs(e.bail, locataires), du_mois=_du_mois(e.periode),
                        montant=_euros(e.total))
        mois = f"{MOIS[e.periode.month - 1]} {e.periode.year}"
        if _preparer(reglages, mode, T.QUITTANCE, cle, e.bail, f"Quittance de loyer – {mois}", texte,
                     _emails(locataires), echeance=e):
            n += 1
    return n


def avis(reglages, aujourdhui):
    """Avis d'échéance pour le mois en cours ou le suivant : le loyer du mois suivant n'existe pas encore dans l'appli
    (créé le 1er), le montant est donc calculé sur le bail."""
    n = 0
    courant = aujourdhui.replace(day=1)
    suivant = (courant.replace(day=28) + timedelta(days=4)).replace(day=1)
    limite = aujourdhui + timedelta(days=reglages.avis_jours)
    for bail in (Bail.objects.filter(actif=True, avis_auto_depuis__isnull=False).exclude(avis_auto="eteint")
                 .select_related("lot__bien").prefetch_related("locataires")):
        mode = mode_du_bail(bail, T.AVIS)
        if mode == "eteint":
            continue
        for periode in (courant, suivant):
            fin_mois = (periode.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            if periode < bail.avis_auto_depuis.replace(day=1) or bail.date_debut > fin_mois or (bail.date_fin and bail.date_fin < periode):
                continue
            date_paiement = bail.date_exigibilite_du_mois(periode)
            if not (aujourdhui <= date_paiement <= limite):
                continue
            e = bail.echeances.filter(periode=periode, nature=Echeance.Nature.LOYER).first()
            if e and e.statut != Echeance.Statut.A_PAYER:
                continue
            montant = e.total if e else sum(bail.montants_du_mois(periode), Decimal(0))
            locataires = list(bail.locataires.all())
            texte = remplir(texte_modele(reglages, "avis"), **_valeurs(bail, locataires), du_mois=_du_mois(periode),
                            montant=_euros(montant), date_paiement=f"{date_paiement:%d/%m/%Y}")
            mois = f"{MOIS[periode.month - 1]} {periode.year}"
            if _preparer(reglages, mode, T.AVIS, f"avis:{bail.pk}:{periode:%Y-%m}", bail,
                         f"Avis d'échéance – {mois}", texte, _emails(locataires),
                         echeance=e):
                n += 1
    return n


PALIERS = [(T.RAPPEL, "relance_j1"), (T.RELANCE, "relance_j2"), (T.MISE_EN_DEMEURE, "relance_j3")]
RANG_MANUEL = {Relance.Niveau.RAPPEL: 0, Relance.Niveau.RELANCE: 1, Relance.Niveau.MISE_EN_DEMEURE: 2}


def _palier_a_envoyer(reglages, bail, lignes, aujourdhui):
    """(type, jours) du palier à préparer aujourd'hui, ou None. Les relances faites à la main comptent comme faites."""
    from . import relances

    premier = lignes[0][0]
    retard = (aujourdhui - premier.date_exigibilite).days
    manuelle = relances.derniere_relance(bail, lignes)
    rang_manuel = RANG_MANUEL.get(manuelle.niveau, -1) if manuelle else -1
    precedent = manuelle.date if manuelle else None
    jours_precedent = getattr(reglages, PALIERS[rang_manuel][1]) if rang_manuel >= 0 else 0
    for rang, (type_envoi, champ) in enumerate(PALIERS):
        jours = getattr(reglages, champ)
        fait = EnvoiAutomatique.objects.filter(cle=f"{type_envoi}:{bail.pk}:{premier.pk}").exclude(statut=S.ERREUR).first()
        if rang <= rang_manuel and not fait:
            continue
        if fait:
            if fait.statut == S.A_VALIDER:
                return None  # on attend votre décision avant d'aller plus loin
            precedent = timezone.localtime(fait.envoye_le or fait.cree_le).date()
            jours_precedent = jours
            continue
        if retard < jours or (precedent and aujourdhui < precedent + timedelta(days=max(jours - jours_precedent, 1))):
            return None
        return type_envoi, jours
    return None  # mise en demeure déjà faite : la suite (commissaire de justice) est hors de l'appli


def relances_impayes(reglages, aujourdhui):
    from . import relances

    n = 0
    for b in relances.baux_en_impaye():
        bail, lignes = b["bail"], b["lignes"]
        mode = mode_du_bail(bail, T.RAPPEL)
        if mode == "eteint" or not bail.relance_auto_depuis or \
                lignes[0][0].date_exigibilite < bail.relance_auto_depuis - timedelta(days=ATTENTE_ANCIENS_JOURS):
            continue  # impayé antérieur à l'activation : il reste suivi à la main (Relancer un impayé)
        palier = _palier_a_envoyer(reglages, bail, lignes, aujourdhui)
        if not palier:
            continue
        type_envoi, _ = palier
        premier = lignes[0][0]
        locataires = list(bail.locataires.all())
        total = sum((r for _, r in lignes), Decimal(0))
        if type_envoi == T.RAPPEL:
            texte = remplir(texte_modele(reglages, "rappel"), **_valeurs(bail, locataires), montant=_euros(total),
                            loyers_concernes=relances._liste_mois(lignes))
        else:
            texte = f"{relances.texte_mail(bail, NIVEAUX[type_envoi], lignes)}\n{_signature()}".rstrip()
        objet = relances.OBJETS[NIVEAUX[type_envoi]]
        if _preparer(reglages, mode, type_envoi, f"{type_envoi}:{bail.pk}:{premier.pk}", bail, objet, texte,
                     _emails(locataires), echeance=premier, toujours_valider=type_envoi == T.MISE_EN_DEMEURE):
            n += 1
        if type_envoi == T.RELANCE and reglages.relance_garant:
            garants = list(bail.garants.all())
            if garants:
                texte = f"{relances.texte_mail(bail, Relance.Niveau.GARANT, lignes)}\n{_signature()}".rstrip()
                if _preparer(reglages, mode, T.GARANT, f"garant:{bail.pk}:{premier.pk}", bail,
                             relances.OBJETS[Relance.Niveau.GARANT], texte, _emails(garants), echeance=premier):
                    n += 1
    return n


def assurances(reglages, aujourdhui):
    from .rappels import _anniversaire_recent, assurance_non_disponible

    n = 0
    for bail in (Bail.objects.filter(actif=True, rappel_assurance=True, assurance_auto_depuis__isnull=False)
                 .exclude(assurance_auto="eteint").select_related("lot__bien").prefetch_related("locataires")):
        mode = mode_du_bail(bail, T.ASSURANCE)
        if mode == "eteint":
            continue
        seuil = bail.assurance_auto_depuis - timedelta(days=ATTENTE_ANCIENS_JOURS)
        recue = bail.date_attestation_assurance
        anniversaire = _anniversaire_recent(recue or bail.date_debut, aujourdhui)
        if (anniversaire > aujourdhui or anniversaire < seuil or (recue and recue >= anniversaire)
                or assurance_non_disponible(bail, anniversaire)):
            continue
        prefixe = f"assurance:{bail.pk}:{anniversaire:%Y%m%d}:"
        faits = list(EnvoiAutomatique.objects.filter(cle__startswith=prefixe).exclude(statut=S.ERREUR).order_by("-cree_le"))
        if len(faits) > reglages.assurance_max:
            continue
        if faits:
            dernier = faits[0]
            if dernier.statut == S.A_VALIDER:
                continue
            if aujourdhui < timezone.localtime(dernier.envoye_le or dernier.cree_le).date() + timedelta(days=reglages.assurance_intervalle):
                continue
        locataires = list(bail.locataires.all())
        texte = remplir(texte_modele(reglages, "assurance"), **_valeurs(bail, locataires))
        objet = ("Relance : " if faits else "") + "Attestation d'assurance habitation"
        if _preparer(reglages, mode, T.ASSURANCE, f"{prefixe}{len(faits)}", bail, objet, texte,
                     _emails(locataires)):
            n += 1
    return n


def executer(aujourdhui=None):
    """Tâche quotidienne : prépare et envoie ce qui doit partir aujourd'hui. Renvoie le compte rendu (une ligne)."""
    from . import mails

    aujourdhui = aujourdhui or timezone.localdate()
    reglages = ReglagesEnvois.charger()
    if not mails.reglage():
        return "Compte Gmail non réglé (Paramètres › Mails) : aucun envoi."
    avant = timezone.now()
    comptes = {"quittances": quittances(reglages, aujourdhui), "avis": avis(reglages, aujourdhui),
               "relances": relances_impayes(reglages, aujourdhui), "assurances": assurances(reglages, aujourdhui)}
    nouveaux = EnvoiAutomatique.objects.filter(Q(cree_le__gte=avant) | Q(envoye_le__gte=avant))
    envoyes = nouveaux.filter(statut=S.ENVOYE).count()
    a_valider = nouveaux.filter(statut=S.A_VALIDER).count()
    if not any(comptes.values()):
        return "Rien à envoyer aujourd'hui."
    return f"{envoyes} envoyé(s), {a_valider} à valider ({', '.join(f'{k} {v}' for k, v in comptes.items() if v)})."


def a_valider():
    return (EnvoiAutomatique.objects.filter(statut=S.A_VALIDER).select_related("bail__lot__bien", "echeance")
            .order_by("cree_le"))
