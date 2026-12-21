"""TVA des sociétés assujetties (SCI à l'IS ou société qui loue des locaux professionnels avec option, meublé avec
services…) : comptes de TVA et aide à la déclaration (CA3 mensuelle ou trimestrielle, CA12 annuelle).

Réglages : sur la fiche du propriétaire, « Régime de TVA » (vide = pas de TVA) et « assujettie depuis le » ; sur chaque lot,
« TVA sur les loyers » (vide = loyers exonérés, ex. logement nu).

Ce que l'appli en fait, sans rien estimer :
- factures (charges et immobilisations) : comptées hors taxe dans le compte de résultat et le registre des immobilisations ;
  leur TVA (champ « TVA (€) » de la facture) va en TVA déductible : 44566 (autres biens et services) ou 44562
  (immobilisations) ;
- loyers des lots soumis à la TVA : les montants encaissés sont TTC ; le chiffre d'affaires compte hors taxe et la TVA va
  en TVA collectée (44571), exigible à l'encaissement (prestations de services) ;
- à chaque déclaration, la TVA collectée moins la TVA déductible donne la TVA à payer (44551) ou un crédit de TVA (44567),
  reporté sur la déclaration suivante (CA3 ligne 22) sauf remboursement demandé ;
- relevé de banque : le prélèvement de la DGFiP se classe « Paiement ou remboursement de TVA » ; il solde le 44551.

Dates retenues pour une période : la date du paiement du loyer (TVA collectée) et la date du paiement de la facture, à
défaut sa date (TVA déductible : pour un service, elle se déduit quand la facture est payée)."""
import calendar
from collections import OrderedDict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

# comptes du plan comptable général
COLLECTEE = ("445710", "TVA collectée")
DEDUCTIBLE_ABS = ("445660", "TVA déductible sur autres biens et services")
DEDUCTIBLE_IMMOS = ("445620", "TVA déductible sur immobilisations")
A_PAYER = ("445510", "TVA à décaisser")
CREDIT = ("445670", "Crédit de TVA à reporter")

LIBELLE_DETTE = "État – TVA à payer (44551)"
LIBELLE_CREDIT = "État – crédit de TVA (44567)"

RUBRIQUES_IMMOS = {"immobilisation", "acompte_immo"}
TAUX = {"20": Decimal("20"), "10": Decimal("10"), "5.5": Decimal("5.5")}
LIGNE_CA3 = {"20": "08", "5.5": "09", "10": "9B"}
SEUIL_TRIMESTRIEL = Decimal("4000")  # CA3 trimestrielle : TVA due sur l'année inférieure à 4 000 €
SEUIL_ACOMPTES = Decimal("1000")  # CA12 : pas d'acomptes si la TVA due de l'année d'avant est inférieure à 1 000 €
SEUIL_REMBOURSEMENT = Decimal("760")  # CA3 : remboursement possible à partir de 760 € (150 € en fin d'année)


def arrondi(v):
    return Decimal(v or 0).quantize(CENT, ROUND_HALF_UP)


# --- qui est assujetti ---------------------------------------------------------------------------------------------------
def assujetti(proprietaire, jour=None):
    """Société assujettie à la TVA à cette date (jour None : à un moment ou un autre)."""
    if proprietaire is None or not getattr(proprietaire, "tva_regime", ""):
        return False
    return jour is None or proprietaire.tva_depuis is None or jour >= proprietaire.tva_depuis


def bien_assujetti(bien, jour=None):
    """Bien d'une société (comptabilité d'engagement « société ») assujettie à la TVA à cette date."""
    return bien is not None and bien.comptabilite == "societe" and assujetti(bien.proprietaire, jour)


def taux_du_lot(lot, jour=None):
    """Taux de TVA des loyers du lot (Decimal, ex. 20) ou None : lot exonéré ou propriétaire non assujetti."""
    if not lot.taux_tva or not bien_assujetti(lot.bien, jour):
        return None
    return TAUX.get(lot.taux_tva)


def tva_dans(ttc, taux):
    """TVA comprise dans un montant TTC."""
    if not taux or not ttc:
        return ZERO
    return arrondi(Decimal(ttc) * taux / (100 + taux))


def hors_taxe(ttc, taux):
    return Decimal(ttc or 0) - tva_dans(ttc, taux)


# --- factures ------------------------------------------------------------------------------------------------------------
def tva_de_la_piece(piece, jour=None):
    """TVA déductible d'une facture (0 si la société n'est pas assujettie, si la facture n'a pas de TVA ou si c'est un
    produit saisi en facture : AirCover, intérêts reçus, retenue sur dépôt)."""
    from .models import PieceComptable

    if not piece.montant_tva or piece.rubrique in PieceComptable.PRODUITS:
        return ZERO
    if not bien_assujetti(piece.bien, jour or piece.date or piece.date_paiement):
        return ZERO
    return piece.montant_tva


def montant_comptable(piece, jour=None):
    """Montant de la facture dans les comptes : hors taxe pour une société assujettie, TTC sinon."""
    if piece.montant is None:
        return None
    return piece.montant - tva_de_la_piece(piece, jour)


# --- périodes ------------------------------------------------------------------------------------------------------------
def periodes(proprietaire, annee):
    """[(début, fin, libellé)] des déclarations de l'année selon le régime."""
    r = proprietaire.tva_regime
    if r == "mensuel":
        mois = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
                "décembre"]
        return [(date(annee, m, 1), date(annee, m, calendar.monthrange(annee, m)[1]), f"{mois[m - 1].capitalize()} {annee}")
                for m in range(1, 13)]
    if r == "trimestriel":
        return [(date(annee, 3 * t - 2, 1), date(annee, 3 * t, calendar.monthrange(annee, 3 * t)[1]), f"{t}{'er' if t == 1 else 'e'} trimestre {annee}")
                for t in range(1, 5)]
    if r == "simplifie":
        return [(date(annee, 1, 1), date(annee, 12, 31), f"Année {annee}")]
    return []


def echeance(proprietaire, fin):
    """Date limite indicative de dépôt : CA3 dans le mois qui suit (entre le 15 et le 24 selon l'entreprise : on prend le
    15) ; CA12 le 2e jour ouvré après le 1er mai de l'année suivante (on affiche le 5 mai)."""
    if proprietaire.tva_regime == "simplifie":
        return date(fin.year + 1, 5, 5)
    m, a = (1, fin.year + 1) if fin.month == 12 else (fin.month + 1, fin.year)
    return date(a, m, 15)


# --- calcul d'une période ------------------------------------------------------------------------------------------------
def _biens(proprietaire):
    from .models import Bien

    return Bien.objects.filter(proprietaire=proprietaire, comptabilite="societe").select_related("proprietaire")


def encaissements(proprietaire, debut, fin):
    """Loyers et recettes encaissés dans la période, lot par lot : [{"lot", "taux", "ttc", "detail"}] (taux None :
    exonéré). Loyers : date du paiement ; suivi repris : mois du suivi (mois sans paiement) ; courte durée : mois de
    l'encaissement saisi, sinon des réservations (hors taxe de séjour)."""
    from .lcd import suivi_annuel
    from .models import EncaissementHistorique, EncaissementLCD, Lot, Paiement

    out = []
    lots = Lot.objects.filter(bien__in=_biens(proprietaire)).select_related("bien__proprietaire").order_by("bien__nom", "designation")
    for lot in lots:
        taux = taux_du_lot(lot, fin)
        ttc, detail = ZERO, []
        paiements = list(Paiement.objects.filter(echeance__bail__lot=lot, date__gte=debut, date__lte=fin).select_related("echeance"))
        if paiements:
            ttc += sum((p.montant for p in paiements), ZERO)
            detail.append(f"{len(paiements)} paiement{'s' if len(paiements) > 1 else ''} de loyer")
        payes = set(Paiement.objects.filter(echeance__bail__lot=lot, echeance__periode__gte=debut, echeance__periode__lte=fin)
                    .values_list("echeance__periode__year", "echeance__periode__month"))
        histo = [h for h in EncaissementHistorique.objects.filter(lot=lot, mois__gte=debut, mois__lte=fin)
                 if (h.mois.year, h.mois.month) not in payes]
        if histo:
            ttc += sum((h.montant for h in histo), ZERO)
            detail.append("suivi repris")
        if lot.exploitation == "courte" or lot.reservations_lcd.exists():
            saisies = {(e.mois.year, e.mois.month): e for e in EncaissementLCD.objects.filter(lot=lot, mois__gte=debut, mois__lte=fin)}
            if saisies:
                ttc += sum((e.ca + e.regul for e in saisies.values()), ZERO)
                detail.append("courte durée (suivi des encaissements)")
            resa = ZERO
            for a in range(debut.year, fin.year + 1):
                for m in suivi_annuel(lot, a):
                    if (a, m["mois"]) not in saisies and debut <= date(a, m["mois"], 1) <= fin:
                        resa += m["brut"] - m["taxe"]
            if resa:
                ttc += resa
                detail.append("réservations Airbnb / Booking")
        if ttc:
            out.append({"lot": lot, "taux": taux, "ttc": ttc, "detail": ", ".join(detail)})
    return out


def factures(proprietaire, debut, fin):
    """Factures dont la TVA se déduit dans la période : [{"piece", "tva", "immo"}]."""
    from .models import PieceComptable

    out = []
    qs = (PieceComptable.objects.filter(bien__in=_biens(proprietaire), preremplie=False).exclude(montant_tva=None)
          .exclude(montant_tva=0).filter(Q(date_paiement__gte=debut, date_paiement__lte=fin)
                                          | Q(date_paiement__isnull=True, date__gte=debut, date__lte=fin))
          .select_related("bien__proprietaire").order_by("date", "pk"))
    for p in qs:
        t = tva_de_la_piece(p, p.date_paiement or p.date)
        if t:
            out.append({"piece": p, "tva": t, "immo": p.rubrique in RUBRIQUES_IMMOS})
    return out


def paiements(proprietaire, debut, fin):
    """Lignes du relevé classées « Paiement ou remboursement de TVA » (négatif : payé à l'État)."""
    from .models import LigneReleve

    return list(LigneReleve.objects.filter(compte__proprietaire=proprietaire, nature=LigneReleve.Nature.TVA,
                                           date__gte=debut, date__lte=fin).order_by("date", "pk"))


def calcul(proprietaire, debut, fin, credit_reporte=ZERO, acomptes=ZERO):
    """Montants de la déclaration de la période (lignes du CA3, reprises sur la CA12)."""
    enc = encaissements(proprietaire, debut, fin)
    par_taux = OrderedDict()
    exonere = ZERO
    for e in enc:
        if e["taux"] is None:
            exonere += e["ttc"]
            continue
        cle = next(k for k, v in TAUX.items() if v == e["taux"])
        x = par_taux.setdefault(cle, {"taux": e["taux"], "ligne": LIGNE_CA3[cle], "base": ZERO, "taxe": ZERO, "ttc": ZERO})
        x["ttc"] += e["ttc"]
    for x in par_taux.values():  # TVA calculée sur le total du taux (comme sur la déclaration), base = TTC − TVA
        x["taxe"] = tva_dans(x["ttc"], x["taux"])
        x["base"] = x["ttc"] - x["taxe"]
    fac = factures(proprietaire, debut, fin)
    brute = sum((x["taxe"] for x in par_taux.values()), ZERO)
    immos = sum((f["tva"] for f in fac if f["immo"]), ZERO)
    abs_ = sum((f["tva"] for f in fac if not f["immo"]), ZERO)
    deductible = immos + abs_ + credit_reporte
    nette = brute - deductible
    return {"debut": debut, "fin": fin, "encaissements": enc, "factures": fac, "par_taux": list(par_taux.values()),
            "base_imposable": sum((x["base"] for x in par_taux.values()), ZERO), "exonere": exonere,
            "brute": brute, "immos": immos, "abs": abs_, "credit_reporte": credit_reporte, "deductible": deductible,
            "due": max(nette, ZERO), "credit": max(-nette, ZERO), "acomptes": acomptes,
            "solde_a_payer": max(nette - acomptes, ZERO) if acomptes else max(nette, ZERO),
            "excedent_acomptes": max(acomptes - max(nette, ZERO), ZERO) if acomptes else ZERO,
            "paiements": paiements(proprietaire, debut, fin)}


def _credit_debut(proprietaire, annee):
    """Crédit de TVA reporté au 1er janvier : crédit de la dernière déclaration de l'année d'avant (calculée de proche en
    proche depuis la date d'assujettissement, au plus 5 ans), moins le remboursement demandé."""
    depart = proprietaire.tva_depuis.year if proprietaire.tva_depuis else annee - 5
    depart = max(depart, annee - 5)
    credit = ZERO
    for a in range(depart, annee):
        for d in declarations_de(proprietaire, a, credit):
            credit = d["a_reporter"]
    return credit


def declarations_de(proprietaire, annee, credit_debut=None):
    """Toutes les déclarations de l'année, enchaînées : le crédit non remboursé passe sur la suivante."""
    from .models import DeclarationTVA

    if credit_debut is None:
        credit_debut = _credit_debut(proprietaire, annee)
    faites = {(d.debut, d.fin): d for d in DeclarationTVA.objects.filter(proprietaire=proprietaire, debut__year=annee)}
    credit, out = credit_debut, []
    for debut, fin, libelle in periodes(proprietaire, annee):
        if proprietaire.tva_depuis and fin < proprietaire.tva_depuis:
            continue
        fait = faites.get((debut, fin))
        c = calcul(proprietaire, max(debut, proprietaire.tva_depuis or debut), fin, credit,
                   acomptes=fait.acomptes if fait and proprietaire.tva_regime == "simplifie" else ZERO)
        rembourse = min(fait.remboursement if fait else ZERO, c["credit"])
        c.update({"libelle": libelle, "faite": fait, "rembourse": rembourse, "a_reporter": c["credit"] - rembourse,
                  "echeance": echeance(proprietaire, fin), "periode_debut": debut})
        credit = c["a_reporter"]
        out.append(c)
    return out


# --- bilan au 31/12 ------------------------------------------------------------------------------------------------------
def est_ligne_tva(libelle):
    t = (libelle or "").lower()
    return "tva" in t or "4455" in t or "4456" in t


def position(proprietaire, annee, avant):
    """Position vis-à-vis de l'État au 31/12 : > 0 TVA à payer (dette), < 0 crédit de TVA (créance).
    avant : position au 31/12 de l'année d'avant (bilan d'avant). Mouvements de l'année : TVA due des déclarations −
    crédits dégagés − paiements à l'État + remboursements reçus (lignes du relevé « TVA »)."""
    decl = declarations_de(proprietaire, annee)
    # le crédit reporté d'une déclaration à l'autre n'est pas un mouvement : on part de la TVA de la période seule
    mouvement = sum((d["brute"] - d["immos"] - d["abs"] for d in decl), ZERO)
    regle = sum((l.montant for l in paiements(proprietaire, date(annee, 1, 1), date(annee, 12, 31))), ZERO)
    return avant + mouvement + regle


def lignes_bilan(dossier, annee, prec_postes):
    """(dettes, autre_actif) à ajouter au bilan calculé au 31/12 d'une société assujettie, et les postes du bilan d'avant
    sans leurs lignes de TVA (remplacées). None si la société n'est pas assujettie."""
    p = dossier.get("proprietaire")
    if dossier.get("formulaire") != "societe" or not assujetti(p):
        return None
    avant = ZERO
    for cle, signe in (("dettes", 1), ("autre_actif", -1), ("creances", -1)):
        for x in prec_postes.get(cle, []):
            if est_ligne_tva(x["libelle"]):
                avant += signe * x["montant"]
    pos = arrondi(position(p, annee, avant))
    if pos > 0:
        return [{"libelle": LIBELLE_DETTE, "montant": pos}], []
    if pos < 0:
        return [], [{"libelle": LIBELLE_CREDIT, "montant": -pos}]
    return [], []
