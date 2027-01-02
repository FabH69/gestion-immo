"""Biens en LMNP : recettes, charges déductibles et résultat de l'année (aide à la déclaration 2031)."""
from datetime import date
from decimal import Decimal

from django.db.models import Q

from .models import ChargeLMNP, EncaissementLCD, Lot, Paiement
from .memo_page import par_page

ZERO = Decimal(0)
ABATTEMENT_MICRO = {"longue": Decimal(50), "courte": Decimal(30)}  # meublé classique / meublé de tourisme non classé (depuis 2025)


def _ligne(libelle, montant, source=""):
    return {"libelle": libelle, "montant": montant, "source": source}


def _a_un_bail_dans_l_annee(lot, annee):
    from django.db.models import Q
    from .models import Bail

    return Bail.objects.filter(lot=lot, date_debut__lte=date(annee, 12, 31)) \
        .filter(Q(date_fin__isnull=True) | Q(date_fin__gte=date(annee, 1, 1))).exists()


def courte_duree_dans_l_annee(lot, annee):
    """Le lot a-t-il été loué en courte durée pendant l'année ? Oui si l'historique daté de son mode d'exploitation
    le dit en courte durée à un moment de l'année (passage en location classique ou l'inverse en cours d'année), et
    aussi s'il a des réservations ou encaissements courte durée dans l'année."""
    from .models import ReservationLCD

    if lot.en_courte_duree_pendant(date(annee, 1, 1), date(annee, 12, 31)):
        return True
    if EncaissementLCD.objects.filter(lot=lot, mois__year=annee).exists():
        return True
    return ReservationLCD.objects.filter(lot=lot, annulee=False, depart__gt=date(annee, 1, 1),
                                         arrivee__lt=date(annee + 1, 1, 1)).exists()


@par_page
def _ouverture_du_comptable(lot, annee):
    """Le bilan d'ouverture de l'année vient du comptable (saisi ou repris : 1re année dans l'appli, ou année calée sur
    ses comptes) : les loyers d'avant reçus dans l'année n'y sont pas en créance, ils comptent dans l'année."""
    from . import dossiers
    from .models import LigneBilanOuverture

    d = dossiers.dossier_du_bien(lot.bien_id)
    if d is None:
        return False
    return LigneBilanOuverture.objects.filter(dossier=d["code"], annee=annee).exists()


def _recettes_baux(lot, annee):
    """Loyers des baux : paiements enregistrés, complétés mois par mois par le suivi repris (comme l'état des loyers
    encaissés et la 2072). Sans aucun paiement ni suivi repris, estimation selon les baux."""
    from .encaissements import loyers_dus_lot
    from .models import EncaissementHistorique

    recettes = []
    # BIC (engagement) : un loyer compte l'année du mois loué, même payé plus tard (décembre versé en janvier → décembre ;
    # au bilan, c'est une créance au 31/12)
    # bilan d'ouverture de l'année repris du comptable (sans créance pour ces loyers) : les loyers d'avant reçus dans
    # l'année comptent aussi, sinon ils ne seraient comptés nulle part
    q = Q(echeance__periode__year=annee)
    if _ouverture_du_comptable(lot, annee):
        q |= Q(date__year=annee, echeance__periode__lt=date(annee, 1, 1))
    paiements = list(Paiement.objects.filter(q, echeance__bail__lot=lot).select_related("echeance"))
    historiques = list(EncaissementHistorique.objects.filter(lot=lot, mois__year=annee))
    if paiements:
        payes = {p.echeance.periode.month for p in paiements if p.echeance.periode.year == annee}
        recettes.append(_ligne("Loyers et charges encaissés", sum((p.montant for p in paiements), ZERO),
                               f"Paiements enregistrés ({_nb_mois(payes)})"))
        repris = [h for h in historiques if h.mois.month not in payes]
        if repris:
            recettes.append(_ligne("Loyers et charges encaissés (suivi repris)", sum((h.montant for h in repris), ZERO),
                                   f"Suivi repris ({_nb_mois({h.mois.month for h in repris})})"))
        return recettes
    if historiques:
        recettes.append(_ligne("Loyers et charges encaissés", sum((h.montant for h in historiques), ZERO), "Suivi repris"))
    loyers, provisions = loyers_dus_lot(lot, annee, exclure_mois={h.mois.month for h in historiques})
    if loyers:
        recettes.append(_ligne("Loyers" + (" (mois restants)" if historiques else ""), loyers, "Selon les baux"))
    if provisions:
        recettes.append(_ligne("Charges refacturées au locataire" + (" (mois restants)" if historiques else ""), provisions, "Selon les baux"))
    return recettes


def _nb_mois(mois):
    return f"{len(mois)} mois"


def _courte_duree(lot, annee):
    """Courte durée : pour chaque mois, l'encaissement saisi s'il existe, sinon les réservations importées. Seuls les
    montants réels comptent : ni les charges mensuelles ni les taux de conciergerie du suivi courte durée (pilotage)."""
    from .lcd import suivi_annuel

    saisies = {e.mois.month: e for e in EncaissementLCD.objects.filter(lot=lot, mois__year=annee)}
    mois = suivi_annuel(lot, annee)
    autres = [m for m in mois if m["mois"] not in saisies]
    somme = lambda champ: sum((getattr(e, champ) for e in saisies.values()), ZERO)
    total = lambda champ: sum((m[champ] for m in autres), ZERO)
    src_saisie = f"Suivi des encaissements ({_nb_mois(saisies)})"
    mois_resa = sum(1 for m in autres if m["brut"])
    src_resa = f"Réservations importées ({mois_resa} mois)"
    recettes, charges = [], []
    if saisies:
        recettes.append(_ligne("Locations courte durée (CA)", somme("ca"), src_saisie))
        if somme("aircover") or somme("regul"):
            recettes.append(_ligne("AirCover et régularisations", somme("aircover") + somme("regul"), src_saisie))
    if mois_resa:
        recettes.append(_ligne("Locations Airbnb / Booking (hors taxe de séjour)", total("brut") - total("taxe"), src_resa))
    if saisies:
        charges += [_ligne("Ménage", somme("menage"), src_saisie),
                    _ligne("Commission de conciergerie", somme("commission"), src_saisie),
                    _ligne("Frais", somme("frais"), src_saisie)]
    charges.append(_ligne("Commissions des plateformes", total("commission") + total("frais"), "Réservations importées"))
    return recettes, charges


@par_page
def bilan_lot(lot, annee):
    recettes, charges, courte = [], [], ZERO
    if courte_duree_dans_l_annee(lot, annee):
        recettes, charges = _courte_duree(lot, annee)
        courte = sum((r["montant"] for r in recettes), ZERO)
        # logement loué avec un bail une partie de l'année (avant ou après la courte durée) : ses loyers comptent aussi
        if _a_un_bail_dans_l_annee(lot, annee):
            recettes = _recettes_baux(lot, annee) + recettes
    else:
        recettes = _recettes_baux(lot, annee)
    lot._recettes_courte = courte  # lu par _resultat : micro-BIC, chaque nature avec son abattement

    seul_lot = lot.bien.comptabilite == "lmnp" and not lot.bien.lots.exclude(pk=lot.pk).filter(
        pk__in=lots_lmnp().values("pk")).exists()
    if seul_lot:
        # bien suivi en comptabilité LMNP : mêmes charges que le récapitulatif LMNP (factures saisies, charges LMNP,
        # réservations, prêts ; aucune estimation), sans le capital remboursé qui n'est pas une charge
        charges = _charges_du_recapitulatif(lot.bien, annee)
        recettes = recettes + _produits_du_recapitulatif(lot.bien, annee)
        manuelles = list(ChargeLMNP.objects.filter(lot=lot, annee=annee, categorie=ChargeLMNP.Categorie.AMORTISSEMENT))
        return _resultat(lot, recettes, charges, manuelles, _dotations(lot, annee))

    # prêts du bien : seulement la part de ce lot (lots financés cochés sur le prêt, sinon prorata de la surface des lots
    # du bien), pour ne pas compter les intérêts une fois par lot
    interets = assurance = ZERO
    for pret in lot.bien.prets.all():
        part = pret.part_du_lot(lot)
        if not part:
            continue
        for e in pret.echeancier():
            if e["date"].year == annee:
                interets += e["interets"] * part
                assurance += (e["assurance"] or ZERO) * part
    interets, assurance = interets.quantize(Decimal("0.01")), assurance.quantize(Decimal("0.01"))
    if interets:
        charges.append(_ligne("Intérêts d'emprunt", interets, "Prêts"))
    if assurance:
        charges.append(_ligne("Assurance et frais d'emprunt", assurance, "Prêts"))

    manuelles = list(ChargeLMNP.objects.filter(lot=lot, annee=annee))
    for c in manuelles:
        if c.categorie != ChargeLMNP.Categorie.AMORTISSEMENT:
            charges.append(_ligne(c.get_categorie_display() + (f" ({c.libelle})" if c.libelle else ""), c.montant, "Saisie"))
    return _resultat(lot, recettes, charges, manuelles, _dotations(lot, annee))


def _dotations(lot, annee):
    """Dotations de l'année des immobilisations du lot (registre des immobilisations)."""
    from .amortissements import dotations_lot

    return dotations_lot(lot, annee, list(lots_lmnp().filter(bien=lot.bien)))


SOURCES = {"F": "Factures et charges saisies", "R": "Réservations et frais de gestion", "P": "Prêts",
           "N": "Factures non parvenues (408)"}


def _charges_du_recapitulatif(bien, annee):
    from .compta import detail_bien
    from .models import PieceComptable

    d = detail_bien(bien, annee, 12)
    charges = []
    for _, rubriques in PieceComptable.RUBRIQUES:
        for code, nom in rubriques:
            if code in ("pret", "immobilisation", "acompte_immo") or code not in d:  # capital, achats à amortir, acomptes : pas des charges
                continue
            if code in PieceComptable.PRODUITS:  # produits financiers : comptés en recettes (voir _produits_du_recapitulatif)
                continue
            cases = d[code].values()
            sources = sorted(set().union(*(c["sources"] for c in cases)))
            charges.append(_ligne(nom, sum((c["montant"] for c in cases), ZERO), ", ".join(SOURCES[x] for x in sources)))
    return charges


def _produits_du_recapitulatif(bien, annee):
    """Produits financiers saisis en factures (rubrique « Produits financiers ») : recettes du résultat."""
    from .compta import detail_bien
    from .models import PieceComptable

    d = detail_bien(bien, annee, 12)
    produits = []
    for code in sorted(PieceComptable.PRODUITS):
        if code in d:
            montant = -sum((c["montant"] for c in d[code].values()), ZERO)
            if montant:
                produits.append(_ligne(PieceComptable.LIBELLES_RUBRIQUES[code], montant, SOURCES["F"]))
    return produits


def _resultat(lot, recettes, charges, manuelles, dotations=ZERO):
    charges = [c for c in charges if c["montant"]]
    # amortissements : total saisi à la main (ancien mode, selon le comptable) + dotations du registre des immobilisations
    saisis = sum((c.montant for c in manuelles if c.categorie == ChargeLMNP.Categorie.AMORTISSEMENT), ZERO)
    amortissements = saisis + dotations

    total_recettes = sum((r["montant"] for r in recettes), ZERO)
    total_charges = sum((c["montant"] for c in charges), ZERO)
    resultat = total_recettes - total_charges
    # les amortissements ne peuvent pas créer de déficit : l'excédent se reporte sans limite de durée
    amort_deduit = min(amortissements, max(resultat, ZERO))
    # courte durée : 30 % si le meublé de tourisme n'est pas classé, 50 % s'il l'est (comme le meublé classique) ;
    # lot passé de l'un à l'autre en cours d'année : chaque part des recettes garde son abattement
    recettes_courte = min(getattr(lot, "_recettes_courte", ZERO), total_recettes)
    recettes_classique = total_recettes - recettes_courte
    abattement_courte = ABATTEMENT_MICRO["longue" if lot.tourisme_classe else "courte"]
    micro_imposable = (recettes_courte * (100 - abattement_courte) / 100
                       + recettes_classique * (100 - ABATTEMENT_MICRO["longue"]) / 100).quantize(Decimal("1"))
    if recettes_courte and recettes_classique and abattement_courte != ABATTEMENT_MICRO["longue"]:
        abattement = f"{abattement_courte:.0f} % sur la courte durée et {ABATTEMENT_MICRO['longue']:.0f}"
    else:
        courte_seule = recettes_courte or (not total_recettes and lot.exploitation == "courte")
        abattement = abattement_courte if courte_seule else ABATTEMENT_MICRO["longue"]
    return {
        "lot": lot, "amort_saisis": saisis, "dotations": dotations, "recettes": recettes, "charges": charges, "total_recettes": total_recettes, "total_charges": total_charges,
        "resultat": resultat, "amortissements": amortissements, "amort_deduit": amort_deduit, "amort_reporte": amortissements - amort_deduit,
        "resultat_fiscal": resultat - amort_deduit, "abattement_micro": abattement,
        "abattement_texte": abattement if isinstance(abattement, str) else f"{abattement:.0f}",
        "micro_imposable": micro_imposable, "recettes_courte": recettes_courte, "recettes_classique": recettes_classique,
    }


def lots_lmnp():
    """Lots des biens au régime LMNP ou LMP, et lots cochés « exploité en LMNP »."""
    from django.db.models import Q

    return Lot.objects.filter(Q(lmnp=True) | Q(bien__regime_fiscal__in=("lmnp", "lmp"))).distinct() \
        .select_related("bien__proprietaire").order_by("bien__nom", "designation")


def bilan(annee, lot_id=None):
    """Bilan de tous les biens en LMNP, ou d'un seul (lot_id)."""
    lots = lots_lmnp()
    if lot_id:
        lots = lots.filter(pk=lot_id)
    blocs = [bilan_lot(l, annee) for l in lots]
    total = _totaux(blocs)
    if not lot_id:
        # la 2031 couvre tous les meublés ensemble : les amortissements se déduisent dans la limite du résultat de l'ensemble,
        # le reste (et celui des années passées) se reporte sans limite de durée
        from .amortissements import report_lmnp

        total["report_debut"] = report_lmnp(annee, lambda y: _totaux([bilan_lot(l, y) for l in lots_lmnp()]))
        disponible = total["amortissements"] + total["report_debut"]
        total["amort_deduit"] = min(disponible, max(total["resultat"], ZERO))
        total["amort_reporte"] = disponible - total["amort_deduit"]
        total["resultat_fiscal"] = total["resultat"] - total["amort_deduit"]
    return {"blocs": blocs, "total": total}


def _totaux(blocs):
    return {k: sum((b[k] for b in blocs), ZERO) for k in ("total_recettes", "total_charges", "resultat", "amortissements", "amort_deduit",
                                                          "amort_reporte", "resultat_fiscal", "micro_imposable", "dotations")}
