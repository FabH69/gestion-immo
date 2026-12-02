"""Immobilisations en cours (LMNP et sociétés) : acomptes versés sur des travaux ou des achats qui seront immobilisés
(compte 238 « avances et acomptes versés sur immobilisations »). Ils ne sont ni des charges ni amortis : ils restent à
l'actif du bilan jusqu'à la facture définitive. « Créer l'immo » reprend alors les acomptes choisis (et la facture du
solde si elle existe) dans une seule fiche immobilisation, amortie à partir de sa mise en service.

Un acompte est une facture (PieceComptable) de rubrique « acompte_immo », créée depuis le relevé de banque ou saisie
à la main ; son champ « chantier » regroupe les acomptes d'un même chantier."""
from collections import OrderedDict
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from .models import Immobilisation, PieceComptable

RUBRIQUE = "acompte_immo"
ZERO = Decimal("0.00")
DELAI_ALERTE = 365  # acompte versé depuis plus de 12 mois sans facture définitive : à vérifier


def date_versement(acompte):
    return acompte.date_paiement or acompte.date


def acomptes(biens, au=None, en_cours=True):
    """Acomptes des biens. au : versés au plus tard ce jour-là ; en_cours : pas encore soldés à cette date (sans
    immobilisation créée, ou immobilisation mise en service après)."""
    qs = PieceComptable.objects.filter(bien__in=biens, rubrique=RUBRIQUE).select_related("bien", "immo_finale")
    if au is not None:
        qs = qs.filter(Q(date_paiement__lte=au) | Q(date_paiement__isnull=True, date__lte=au))
    if en_cours:
        if au is None:
            qs = qs.filter(immo_finale__isnull=True)
        else:
            qs = qs.filter(Q(immo_finale__isnull=True) | Q(immo_finale__mise_en_service__gt=au))
    return sorted(qs, key=lambda a: (a.bien.nom, nom_chantier(a).lower(), date_versement(a) or date.min, a.pk))


def nom_chantier(acompte):
    return (acompte.chantier or acompte.fournisseur or acompte.libelle or "Sans nom").strip()


def chantiers(liste, aujourdhui=None):
    """Acomptes regroupés par bien et chantier : [{bien, nom, acomptes, total, devis, reste, premier, ancien}]."""
    aujourdhui = aujourdhui or date.today()
    groupes = OrderedDict()
    for a in liste:
        cle = (a.bien_id, nom_chantier(a).lower())
        g = groupes.setdefault(cle, {"bien": a.bien, "nom": nom_chantier(a), "acomptes": [], "total": ZERO, "devis": None,
                                     "fournisseurs": []})
        g["acomptes"].append(a)
        g["total"] += a.montant or ZERO
        if a.devis_total:
            g["devis"] = max(g["devis"] or ZERO, a.devis_total)
        if a.fournisseur and a.fournisseur not in g["fournisseurs"]:
            g["fournisseurs"].append(a.fournisseur)
    out = []
    for g in groupes.values():
        dates = [date_versement(a) for a in g["acomptes"] if date_versement(a)]
        g["premier"] = min(dates) if dates else None
        g["ancien"] = bool(g["premier"] and (aujourdhui - g["premier"]).days > DELAI_ALERTE)
        g["reste"] = (g["devis"] - g["total"]) if g["devis"] is not None else None
        g["ids"] = ",".join(str(a.pk) for a in g["acomptes"])
        out.append(g)
    return out


def total(liste):
    return sum((a.montant or ZERO for a in liste), ZERO)


# --- dossier comptable --------------------------------------------------------------------------------------------------
def _biens(dossier):
    from . import dossiers

    return dossiers.biens(dossier)


def en_cours_au_31_12(dossier, annee):
    return acomptes(_biens(dossier), au=date(annee, 12, 31))


def total_au_31_12(dossier, annee):
    """Immobilisations en cours et avances à l'actif du bilan au 31/12."""
    return total(en_cours_au_31_12(dossier, annee))


def a_decider(dossier, annee):
    """Avant de valider le bilan : acomptes encore en cours au 31/12 sans décision « garder en cours » pour cette année."""
    return [a for a in en_cours_au_31_12(dossier, annee) if a.en_cours_garde != annee]


def anciens(dossier, aujourdhui=None):
    """Acomptes en cours versés depuis plus de 12 mois sans facture définitive."""
    aujourdhui = aujourdhui or date.today()
    limite = aujourdhui - timedelta(days=DELAI_ALERTE)
    return [a for a in acomptes(_biens(dossier)) if date_versement(a) and date_versement(a) < limite]


def garder_en_cours(liste, annee):
    PieceComptable.objects.filter(pk__in=[a.pk for a in liste]).update(en_cours_garde=annee)


# --- facture définitive : création de l'immobilisation -----------------------------------------------------------------
class Refus(Exception):
    pass


def factures_definitives(biens):
    """Factures classées « Immobilisation (à amortir) » qui peuvent porter le solde : les plus récentes d'abord."""
    return list(PieceComptable.objects.filter(bien__in=biens, rubrique="immobilisation", montant__isnull=False)
                .select_related("bien").order_by("-date", "-pk")[:200])


def recalculer(immo):
    """Valeur d'origine = facture du solde (si elle existe) + acomptes rattachés."""
    if immo is None or immo.pk is None:
        return
    acomptes_immo = total(PieceComptable.objects.filter(immo_finale=immo))
    base = immo.piece.montant if immo.piece_id and immo.piece.rubrique == "immobilisation" and immo.piece.montant else ZERO
    valeur = base + acomptes_immo
    if valeur and valeur != immo.valeur:
        Immobilisation.objects.filter(pk=immo.pk).update(valeur=valeur)
        immo.valeur = valeur


@transaction.atomic
def creer_immo(liste, designation, categorie, duree, mise_en_service, facture=None, lot=None):
    """Une immobilisation pour les acomptes choisis (même bien) et la facture du solde si elle est donnée. Si cette
    facture a déjà sa fiche immobilisation, les acomptes s'y ajoutent. Renvoie l'immobilisation."""
    from . import amortissements

    liste = list(liste)
    if not liste:
        raise Refus("cochez au moins un acompte")
    biens = {a.bien_id for a in liste} | ({facture.bien_id} if facture else set())
    if len(biens) > 1:
        raise Refus("les acomptes et la facture doivent concerner le même bien (une immobilisation appartient à un seul bien)")
    deja = [a for a in liste if a.immo_finale_id]
    if deja:
        raise Refus(f"l'acompte du {date_versement(deja[0]):%d/%m/%Y} est déjà dans l'immobilisation {deja[0].immo_finale}")
    if mise_en_service is None:
        raise Refus("indiquez la date de mise en service (début de l'amortissement)")
    bien = liste[0].bien
    if lot is not None and lot.bien_id != bien.pk:
        lot = None
    immo = None
    if facture is not None:
        immo, _ = amortissements.depuis_facture(facture, categorie or None, duree, mise_en_service)
    if immo is None:
        dates = [date_versement(a) for a in liste if date_versement(a)]
        immo = Immobilisation(bien=bien, origine=Immobilisation.Origine.SAISIE, valeur=total(liste),
                              date_achat=max(dates) if dates else None, mise_en_service=mise_en_service)
    immo.designation = (designation or immo.designation or nom_chantier(liste[0]))[:200]
    if categorie:
        immo.categorie = categorie
    immo.duree = duree if duree is not None else amortissements.duree_proposee(immo.categorie)
    immo.mise_en_service = mise_en_service
    immo.lot = lot or immo.lot
    if not immo.fournisseur:
        immo.fournisseur = next((a.fournisseur for a in liste if a.fournisseur), "")[:150]
    noms = sorted({nom_chantier(a) for a in liste})
    note = f"Acomptes repris : {', '.join(noms)} ({len(liste)} acompte{'s' if len(liste) > 1 else ''})."
    if note not in (immo.notes or ""):
        immo.notes = f"{immo.notes}\n{note}".strip()
    immo.save()
    PieceComptable.objects.filter(pk__in=[a.pk for a in liste]).update(immo_finale=immo)
    recalculer(immo)
    return immo


@transaction.atomic
def retirer(acompte):
    """Remet un acompte en cours (sorti de son immobilisation) et recalcule la valeur de celle-ci."""
    immo = acompte.immo_finale
    PieceComptable.objects.filter(pk=acompte.pk).update(immo_finale=None)
    if immo:
        recalculer(immo)
