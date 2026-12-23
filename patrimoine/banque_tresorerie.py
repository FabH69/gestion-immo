"""Parcours compta, lot 5 : « Banque et trésorerie » (une carte par compte) et loyers pas vus sur le relevé.

- loyers_pas_vus(comptes) : loyer exigible depuis 5 jours ou plus, toujours pas payé, alors que le relevé du compte est
  arrivé au-delà de cette date (sinon on ne sait pas encore : le relevé n'est simplement pas importé).
- cartes(comptes) : pour la page Banque et trésorerie, chaque compte avec son solde à date, ce qui reste à classer,
  la frise des 12 mois, le point bas des 60 prochains jours, les loyers pas vus et les prochaines opérations prévues."""
from datetime import timedelta

from django.db.models import Max
from django.utils import timezone

JOURS_LOYER = 5       # un loyer pas vu sur le relevé 5 jours après son échéance est signalé
FENETRE_LOYER = 62    # au-delà de 2 mois, c'est un impayé : il est déjà dans Loyers et dans les relances
HORIZON_CARTE = 60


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


def cartes(comptes, aujourdhui=None):
    from . import cloture, tresorerie

    aujourdhui = aujourdhui or timezone.localdate()
    res = []
    for c in comptes:
        depart = tresorerie.solde_actuel(c)
        p = tresorerie.prevision(c, aujourdhui, HORIZON_CARTE, depart) if depart else None
        synchro = getattr(c, "synchro", None)
        res.append({
            "compte": c, "solde": depart, "prevision": p,
            "negatif": p.premier_negatif if p and not depart.negatif else None,
            "plus_bas": p.plus_bas if p else None,
            "a_classer": c.lignes.filter(statut="a_traiter").count(),
            "mois": cloture.mois_du_dossier([c], aujourdhui.year) if not c.placement else None,
            "synchro": synchro.derniere_synchro if synchro else None,
            "retard": bool(depart and (aujourdhui - depart.date).days > 7 and not c.placement),
            "loyers_pas_vus": loyers_pas_vus([c], aujourdhui),
            "prochaines": [m for m in (p.mouvements if p else []) if m["nature"] == "prevue"][:3],
            "passees": p.passees if p else [],
        })
    return res
