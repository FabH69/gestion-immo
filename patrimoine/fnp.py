"""Factures non parvenues (408100) des dossiers en comptabilité d'engagement (LMNP 2031, sociétés).

Saisie à la clôture : catégorie (rubrique du récapitulatif), fournisseur, montant, date, bien (facultatif).
- exercice N : la charge compte dans la rubrique (mois de la date) et la dette au bilan du 31/12/N ;
- exercice N+1 : extourne au 1er janvier (même rubrique, en négatif) ; la vraie facture, saisie normalement, prend
  sa place. Sans bien, la charge est rattachée au premier bien du dossier.
- si la vraie facture rattachée est datée de N (arrivée en retard mais datée de décembre), elle compte déjà en N
  (et en « factures à payer » si elle est payée après le 31/12) : la facture non parvenue ne compte plus.
- les factures non parvenues reprises du bilan du comptable (ligne 408 du bilan d'ouverture) sont extournées par la
  plaquette ; pour ne pas extourner deux fois, une saisie de l'appli n'est pas extournée l'année où le bilan
  d'ouverture repris porte déjà une ligne 408.
Ce que l'appli compte déjà seule au 31/12 (factures datées de l'année payées après, charges de décembre retenues par la
conciergerie) n'est pas à saisir ici : la page le montre pour éviter les doublons."""
from datetime import date
from decimal import Decimal

from . import dossiers
from .models import FactureNonParvenue, PieceComptable

ZERO = Decimal("0.00")
FORMULAIRES = ("2031", "societe")
# catégories proposées : les charges du compte de résultat (pas le capital, les immobilisations, les intérêts de l'échéancier
# ni les produits)
EXCLUES = {"pret", "immobilisation", "acompte_immo", "interets_pret", "interets_debit"} | set(PieceComptable.PRODUITS)
CATEGORIES = [(g, [(c, l) for c, l in rs if c not in EXCLUES]) for g, rs in PieceComptable.RUBRIQUES]
CATEGORIES = [(g, rs) for g, rs in CATEGORIES if rs]
CODES = {c for _, rs in CATEGORIES for c, _ in rs}


def concerne(dossier):
    return dossier is not None and dossier["formulaire"] in FORMULAIRES


def du_dossier(dossier, annee):
    return FactureNonParvenue.objects.filter(dossier=dossier["code"], annee=annee).select_related("bien", "facture")


def actives(dossier, annee):
    """Factures non parvenues de l'exercice qui comptent (pas remplacées par une vraie facture datée de l'exercice)."""
    return [f for f in du_dossier(dossier, annee) if not f.neutralisee]


def total(dossier, annee):
    return sum((f.montant for f in actives(dossier, annee)), ZERO)


def _reprise_408(dossier, annee):
    from .plaquette import _extourne_fnp

    return bool(_extourne_fnp(dossier, annee))


def _bien_de(fnp, cache):
    if fnp.bien_id:
        return fnp.bien_id
    if fnp.dossier not in cache:
        d = dossiers.trouver(fnp.dossier)
        premier = dossiers.biens(d, fnp.annee).first() if d else None
        cache[fnp.dossier] = premier.pk if premier else None
    return cache[fnp.dossier]


def ecritures_bien(bien, annee):
    """[(rubrique, mois, montant)] des factures non parvenues pour le récapitulatif du bien : charge de l'année (mois de la
    date) et extourne de celles de l'année d'avant (janvier, en négatif)."""
    if bien.comptabilite not in ("lmnp", "societe"):
        return []
    qs = (FactureNonParvenue.objects.filter(annee__in=(annee, annee - 1))
          .filter(dossier__regex=r"^(2031|societe-\d+)$").select_related("facture"))
    if not qs.exists():
        return []
    cache, out, sans_extourne = {}, [], {}
    for f in qs:
        if f.neutralisee or _bien_de(f, cache) != bien.pk:
            continue
        if f.annee == annee:
            out.append((f.rubrique, f.date.month if f.date.year == annee else 12, f.montant))
        else:
            if f.dossier not in sans_extourne:
                d = dossiers.trouver(f.dossier)
                sans_extourne[f.dossier] = d is None or _reprise_408(d, annee)
            if not sans_extourne[f.dossier]:
                out.append((f.rubrique, 1, -f.montant))
    return out


def deja_comptees(dossier, annee):
    """Ce que l'appli met déjà seule en dettes au 31/12 (à ne pas ressaisir) : [{libelle, montant, detail}]."""
    from .plaquette import _creances

    fin = date(annee, 12, 31)
    qs = (PieceComptable.objects.filter(bien__in=dossiers.biens(dossier), preremplie=False, date__lte=fin, date__year=annee,
                                        date_paiement__gt=fin).exclude(rubrique__in=list(PieceComptable.PRODUITS))
          .exclude(montant=None).select_related("bien").order_by("date"))
    out = [{"libelle": f"Facture du {p.date:%d/%m/%Y} payée le {p.date_paiement:%d/%m/%Y} · {p.fournisseur or p.libelle}",
            "montant": p.montant} for p in qs]
    _, dettes_lcd = _creances(dossier, fin)
    out += [{"libelle": x["libelle"], "montant": x["montant"]} for x in dettes_lcd]
    return out


def factures_candidates(dossier, fnp):
    """Vraies factures qui peuvent remplacer cette facture non parvenue : même dossier, à partir de décembre de l'exercice,
    pas encore rattachées ailleurs ; celles du même fournisseur d'abord."""
    qs = (PieceComptable.objects.filter(bien__in=dossiers.biens(dossier), preremplie=False, date__gte=date(fnp.annee, 12, 1))
          .exclude(montant=None).exclude(rubrique__in=list(EXCLUES)).select_related("bien").order_by("date"))
    deja = set(FactureNonParvenue.objects.exclude(pk=fnp.pk).exclude(facture=None).values_list("facture_id", flat=True))
    mot = (fnp.fournisseur or "").split()[0].lower() if fnp.fournisseur.strip() else ""
    liste = [p for p in qs[:300] if p.pk not in deja]
    return sorted(liste, key=lambda p: (not (mot and mot in (p.fournisseur or "").lower()), p.date or date.max))
