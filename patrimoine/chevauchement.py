"""Nouveau locataire entré avant la fin du préavis de l'ancien : le loyer de l'ancien s'arrête la veille.

Loi du 6 juillet 1989, art. 15 : pendant le préavis, le locataire sortant ne doit le loyer que tant que le logement n'est
pas occupé par un autre locataire (« reloué »). Quand un nouveau bail du même logement commence avant la date de sortie
de l'ancien, le loyer de l'ancien s'arrête la veille de l'entrée du nouveau : ce qu'il a déjà payé au-delà (loyer CC ×
jours en trop / jours du mois) est un trop-perçu à lui rendre, avec le dépôt de garantie ou par un virement à part.

« Arrêter le loyer » : la date de sortie de l'ancien bail passe à la veille de l'entrée, son dernier loyer est recalculé
au prorata, les loyers des mois suivants sont retirés. Les parts de paiement en trop sont détachées des loyers : elles
restent sur le paiement reçu comme avance (plus une recette), puis « rendues » (remboursement au locataire).
"""
from datetime import timedelta
from decimal import Decimal

from .models import Bail, Echeance, Versement

ZERO = Decimal(0)


def bail_suivant(bail):
    """Bail du même logement qui commence avant la date de sortie de ce bail (préavis pas fini), ou None."""
    if not (bail.pk and bail.lot_id and bail.date_fin):
        return None
    return (Bail.objects.filter(lot_id=bail.lot_id, date_debut__gt=bail.date_debut, date_debut__lte=bail.date_fin)
            .exclude(pk=bail.pk).order_by("date_debut").first())


def conserver_permis():
    """Bouton « Conserver » disponible (réglage OPTION_CONSERVER_LOYER_PREAVIS, à couper dans la version commercialisable)."""
    from django.conf import settings

    return getattr(settings, "OPTION_CONSERVER_LOYER_PREAVIS", False)


def conserver(bail, oui=True):
    """« Conserver » : le loyer reste dû jusqu'à la date de fin du bail malgré l'entrée du locataire suivant (plus de
    trop-perçu proposé). oui=False revient sur ce choix."""
    Bail.objects.filter(pk=bail.pk).update(loyer_conserve_preavis=oui)
    bail.loyer_conserve_preavis = oui


def calcul(bail):
    """Ce que change l'arrêt du loyer la veille de l'entrée du locataire suivant, sans rien enregistrer ; None si les deux
    baux ne se chevauchent pas. Dict : suivant, fin_loyer, ancienne_fin, jours, lignes [(loyer, dû avant, dû après, payé,
    trop-perçu)], trop_percu (total déjà payé en trop, à rendre)."""
    suivant = bail_suivant(bail)
    if not suivant or (bail.loyer_conserve_preavis and conserver_permis()):
        return None
    fin_loyer = suivant.date_debut - timedelta(days=1)
    ancienne_fin = bail.date_fin
    lignes = []
    bail.date_fin = fin_loyer  # le temps du calcul seulement : montants du mois avec la nouvelle sortie
    try:
        for e in bail.echeances.filter(nature=Echeance.Nature.LOYER, periode__gte=fin_loyer.replace(day=1)).order_by("periode"):
            if e.periode > fin_loyer:
                apres = ZERO
            else:
                loyer, charges = bail.montants_du_mois(e.periode)
                apres = loyer + charges
            paye = e.montant_paye
            lignes.append({"loyer": e, "avant": e.total, "apres": apres, "paye": paye, "trop": max(paye - apres, ZERO)})
    finally:
        bail.date_fin = ancienne_fin
    # année déjà déclarée ou bloquée pour ce bien (mois du départ, ou paiements à réduire) : on n'y touche plus
    from .models import DeclarationFaite

    verrous = DeclarationFaite.verrous()
    annees = {fin_loyer.year} | {p.date.year for l in lignes if l["trop"] for p in l["loyer"].paiements.all()}
    if any(verrous.get(a, {}).get(bail.lot.bien_id) for a in annees):
        return None
    return {"suivant": suivant, "fin_loyer": fin_loyer, "ancienne_fin": ancienne_fin, "jours": (ancienne_fin - fin_loyer).days,
            "lignes": lignes, "trop_percu": sum((l["trop"] for l in lignes), ZERO)}


def _reduire_paiements(echeance, trop, note):
    """Retire « trop » des parts de paiement du loyer, la plus récente d'abord ; la somme reste sur le paiement reçu (avance)."""
    for p in echeance.paiements.order_by("-date", "-pk"):
        if trop <= 0:
            break
        part = min(p.montant, trop)
        trop -= part
        if part == p.montant:
            p.delete()
        else:
            p.montant -= part
            p.notes = f"{p.notes} · {note}"[:255] if p.notes else note[:255]
            p.save(update_fields=["montant", "notes"])
    echeance.mettre_a_jour_statut()


def appliquer(bail, rembourser_le=None):
    """Arrête le loyer du bail la veille de l'entrée du locataire suivant (voir calcul). Avec rembourser_le, le trop-perçu
    est noté rendu au locataire à cette date ; sinon il reste en avance sur ses paiements reçus (à rendre plus tard par
    « Rembourser l'avance »). Renvoie le calcul, ou None s'il n'y a pas de chevauchement."""
    c = calcul(bail)
    if not c:
        return None
    note = f"loyer arrêté le {c['fin_loyer']:%d/%m/%Y} (entrée du locataire suivant)"
    versements = set()
    for l in c["lignes"]:
        e = l["loyer"]
        versements.update(e.paiements.values_list("versement_id", flat=True))
        if l["trop"]:
            _reduire_paiements(e, l["trop"], note)
        if l["apres"] == ZERO:
            if not e.paiements.exists():
                e.delete()
            continue
        bail.date_fin = c["fin_loyer"]
        loyer, charges = bail.montants_du_mois(e.periode)
        bail.date_fin = c["ancienne_fin"]
        e.loyer_hc, e.charges = loyer, charges
        e.save(update_fields=["loyer_hc", "charges"])
        e.mettre_a_jour_statut()
    # sans passer par Bail.save : le rangement « après départ » rattacherait au bail suivant des loyers que l'ancien a payés
    Bail.objects.filter(pk=bail.pk).update(date_fin=c["fin_loyer"], actif=False)
    bail.date_fin, bail.actif = c["fin_loyer"], False
    if rembourser_le and c["trop_percu"]:
        rembourser(bail, rembourser_le, plafond=c["trop_percu"], versements=versements)
    return c


def avance_a_rendre(bail):
    """Trop-perçu des paiements reçus du bail pas encore utilisé ni rendu (avances)."""
    return sum((max(v.avance, ZERO) for v in Versement.objects.filter(bail=bail, annule=False)), ZERO)


def rembourser(bail, le, plafond=None, versements=None):
    """Note comme rendu au locataire le trop-perçu (avance) de ses paiements reçus, le plus récent d'abord, jusqu'au
    plafond. Renvoie le montant rendu."""
    qs = Versement.objects.filter(bail=bail, annule=False)
    if versements is not None:
        qs = qs.filter(pk__in=versements)
    reste = avance_a_rendre(bail) if plafond is None else plafond
    rendu = ZERO
    for v in qs.order_by("-date", "-pk"):
        if reste <= 0:
            break
        part = min(max(v.avance, ZERO), reste)
        if part <= 0:
            continue
        v.rembourse = (v.rembourse or ZERO) + part
        v.date_remboursement = le
        v.save(update_fields=["rembourse", "date_remboursement"])
        reste -= part
        rendu += part
    return rendu
