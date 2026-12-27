"""Parcours compta, lot 5 : loyers pas vus sur le relevé (À traiter, page Prévision).

- loyers_pas_vus(comptes) : loyer exigible depuis 5 jours ou plus, toujours pas payé, alors que le relevé du compte est
  arrivé au-delà de cette date (sinon on ne sait pas encore : le relevé n'est simplement pas importé).
L'ancienne page « Banque et trésorerie » (une carte par compte) est retirée depuis le 27/12/2026 : tout est sur la Prévision."""
from datetime import timedelta

from django.db.models import Max
from django.utils import timezone

JOURS_LOYER = 5       # un loyer pas vu sur le relevé 5 jours après son échéance est signalé
FENETRE_LOYER = 62    # au-delà de 2 mois, c'est un impayé : il est déjà dans Loyers et dans les relances


def _par_agence(bien, periode):
    from .tresorerie import _fin_du_mois

    return bien.agence_id and (not bien.agence_depuis or bien.agence_depuis <= _fin_du_mois(periode))


def loyers_pas_vus(comptes, aujourdhui=None):
    """[{echeance, bail, compte, reste, jours}] des loyers attendus sur ces comptes (mode relevé) et pas vus."""
    from .models import CompteBancaire, Echeance

    aujourdhui = aujourdhui or timezone.localdate()
    limite = aujourdhui - timedelta(days=JOURS_LOYER)
    res, vus = [], set()
    for compte in comptes:
        if compte.mode != CompteBancaire.Mode.RELEVE or compte.placement:
            continue
        derniere = compte.lignes.aggregate(d=Max("date"))["d"]
        if derniere is None:
            continue
        qs = (Echeance.objects.filter(bail__lot__bien__in=compte.biens_geres()).exclude(statut=Echeance.Statut.PAYE)
              .filter(date_exigibilite__lte=limite, date_exigibilite__gte=aujourdhui - timedelta(days=FENETRE_LOYER))
              .select_related("bail__lot__bien").prefetch_related("paiements", "bail__locataires").order_by("date_exigibilite"))
        for e in qs:
            if e.pk in vus or _par_agence(e.bail.lot.bien, e.periode):
                continue
            if derniere < e.date_exigibilite + timedelta(days=JOURS_LOYER):
                continue  # relevé pas encore arrivé jusque-là
            reste = e.reste_du
            if reste <= 0:
                continue
            vus.add(e.pk)
            res.append({"echeance": e, "bail": e.bail, "compte": compte, "reste": reste,
                        "jours": (aujourdhui - e.date_exigibilite).days,
                        "locataires": ", ".join(str(l) for l in e.bail.locataires.all())})
    return res

