"""Calcul des états de synthèse (loyers encaissés par mois et par année)."""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from .models import Paiement

MOIS = ["Janv.", "Févr.", "Mars", "Avr.", "Mai", "Juin", "Juil.", "Août", "Sept.", "Oct.", "Nov.", "Déc."]
CENTIME = Decimal("0.01")


def _ligne_vide():
    return {"mois": [Decimal(0)] * 12, "total": Decimal(0), "loyers_hc": Decimal(0), "charges": Decimal(0)}


def versements_courte_duree(annee, proprietaire=None, regles=False):
    """Montants encaissés en courte durée, tels qu'ils arrivent sur le compte en banque : virements de plateforme
    (Airbnb, Booking) et reversements de la conciergerie validés sur le relevé, plus toute entrée dont le libellé
    contient « CONCIERGERIE », même pas encore validée (seules les lignes ignorées ou rangées ailleurs sont laissées).
    Renvoie des (lot, mois, montant). Lot : celui des réservations rapprochées du virement (réparti au prorata si
    plusieurs logements) ; sans réservation, le logement en courte durée du bien de la ligne ou des biens du compte.
    Mois : celui du virement (encaissements) ; vue « loyers réglés » : mois d'arrivée des séjours, ou à défaut le mois
    précédant le virement (la conciergerie reverse le mois écoulé).
    Logement dont la conciergerie a versé quelque chose dans l'année : seuls ses versements comptent, les virements
    Airbnb / Booking de ce logement sont laissés de côté (montant versé par la conciergerie, pas net des plateformes)."""
    from datetime import timedelta

    from django.db.models import Q

    from .models import LigneReleve, Lot

    L = LigneReleve
    lignes = L.objects.filter(montant__gt=0).filter(
        Q(nature__in=("lcd", "conciergerie"), statut=L.Statut.RAPPROCHEE)
        | ((Q(libelle__icontains="concierg") | Q(detail__icontains="concierg"))
           & ~Q(statut=L.Statut.IGNOREE) & ~Q(nature__in=("loyer", "virement", "tresorerie", "agence", "vente", "depot", "ignore"))))
    if regles:
        lignes = lignes.filter(date__year__in=(annee - 1, annee, annee + 1))
    else:
        lignes = lignes.filter(date__year=annee)
    lignes = lignes.select_related("compte", "bien").prefetch_related("reservations_lcd__lot__bien__proprietaire").order_by("date", "pk")
    en_courte, lots_de = {}, {}

    def premier_en_courte_duree(lots, annee):
        """Premier lot en courte durée pendant l'année (historique daté du mode d'exploitation, réservations…)."""
        from .lmnp import courte_duree_dans_l_annee

        cle = (tuple(l.pk for l in lots), annee)
        if cle not in en_courte:
            en_courte[cle] = next((l for l in lots if courte_duree_dans_l_annee(l, annee)), None)
        return en_courte[cle]

    def lot_par_defaut(ligne):
        """Logement en courte durée de la ligne, sans réservation : celui de son bien, sinon des biens du compte, tel
        qu'il était exploité l'année du virement (un lot passé depuis en location classique garde ses versements)."""
        annee_ligne = ligne.date.year
        if ligne.bien_id:
            if ("b", ligne.bien_id) not in lots_de:
                lots_de[("b", ligne.bien_id)] = list(Lot.objects.filter(bien=ligne.bien).select_related("bien__proprietaire").order_by("pk"))
            lots = lots_de[("b", ligne.bien_id)]
            lot = premier_en_courte_duree(lots, annee_ligne)
            if lot:
                return lot
        if ligne.compte_id:
            if ("c", ligne.compte_id) not in lots_de:
                lots_de[("c", ligne.compte_id)] = list(Lot.objects.filter(bien__in=ligne.compte.biens_geres())
                                                       .select_related("bien__proprietaire").order_by("pk"))
            lots = lots_de[("c", ligne.compte_id)]
            return premier_en_courte_duree(lots, annee_ligne)
        return None

    resultat = []
    for ligne in lignes:
        conciergerie = ligne.nature == "conciergerie" or "CONCIERG" in ligne.texte
        reservations = list(ligne.reservations_lcd.all())
        if reservations:
            poids_de = {r.pk: abs(r.net or r.montant_brut) or Decimal(1) for r in reservations}
            elements = [(r.lot, r.arrivee if regles else ligne.date, poids_de[r.pk]) for r in reservations]
        else:
            lot = lot_par_defaut(ligne)
            if lot is None:
                continue
            mois = (ligne.date.replace(day=1) - timedelta(days=1)) if regles else ligne.date
            elements = [(lot, mois, Decimal(1))]
        total_poids = sum((e[2] for e in elements), Decimal(0))
        poids, lots = defaultdict(Decimal), {}
        for lot, mois, w in elements:
            if proprietaire and lot.bien.proprietaire_id != proprietaire.pk:
                continue
            if mois.year != annee:
                continue
            lots[lot.pk] = lot
            poids[(lot.pk, mois.month)] += w
        if not poids:
            continue
        cles = sorted(poids)
        a_repartir = (ligne.montant * sum(poids.values()) / total_poids).quantize(CENTIME, ROUND_HALF_UP)
        for i, (lot_id, mois) in enumerate(cles):
            if i == len(cles) - 1:
                part = a_repartir  # le dernier prend le reste : pas de centime perdu
            else:
                part = (ligne.montant * poids[(lot_id, mois)] / total_poids).quantize(CENTIME, ROUND_HALF_UP)
                a_repartir -= part
            resultat.append((lots[lot_id], mois, part, conciergerie))
    # logement confié à une conciergerie : seul compte ce qu'elle verse, pas le net des plateformes (Airbnb, Booking)
    geres = {lot.pk for lot, _, _, c in resultat if c}
    return [(lot, mois, part) for lot, mois, part, c in resultat if c or lot.pk not in geres]


def _ajouter(cible, source):
    for i in range(12):
        cible["mois"][i] += source["mois"][i]
    for cle in ("total", "loyers_hc", "charges"):
        cible[cle] += source[cle]


def _mois(paiement, regles):
    """Mois (1-12) où placer un paiement : celui du loyer réglé, ou celui de la réception."""
    return paiement.echeance.periode.month if regles else paiement.date.month


def loyers_encaisses(annee, proprietaire=None, vue="encaissements"):
    """Loyers de l'année civile, regroupés propriétaire > bien > lot.

    vue « encaissements » (par défaut, celle de la déclaration) : chaque paiement compte au mois où il est reçu.
    vue « regles » : chaque paiement compte au mois du loyer qu'il règle ; un virement qui paie deux mois
    apparaît donc sur les deux mois. Les totaux de l'année peuvent différer (loyer de décembre payé en janvier…).
    Chaque paiement est réparti entre loyer HC et charges au prorata de l'échéance qu'il règle.
    """
    regles = vue == "regles"
    if regles:
        paiements = Paiement.objects.filter(echeance__periode__year=annee)
    else:
        paiements = Paiement.objects.filter(date__year=annee)
    paiements = paiements.select_related("echeance__bail__lot__bien__proprietaire")
    if proprietaire:
        paiements = paiements.filter(echeance__bail__lot__bien__proprietaire=proprietaire)

    par_lot = defaultdict(_ligne_vide)
    for p in paiements:
        e = p.echeance
        ligne = par_lot[e.bail.lot]
        part_hc = (p.montant * e.loyer_hc / e.total).quantize(CENTIME, ROUND_HALF_UP) if e.total else p.montant
        ligne["mois"][_mois(p, regles) - 1] += p.montant
        ligne["total"] += p.montant
        ligne["loyers_hc"] += part_hc
        ligne["charges"] += p.montant - part_hc

    deja = {(p.echeance.bail.lot_id, _mois(p, regles)) for p in paiements}
    if not regles:
        # un mois dont le loyer est réglé dans l'appli (même payé plus tard dans l'année) ne reprend pas l'ancien suivi
        deja |= {(p.echeance.bail.lot_id, p.echeance.periode.month) for p in paiements if p.echeance.periode.year == annee}

    # courte durée : virements de la plateforme (Airbnb, Booking) ou reversements de la conciergerie validés sur le relevé
    for lot, mois, montant in versements_courte_duree(annee, proprietaire, regles):
        ligne = par_lot[lot]
        ligne["lcd"] = True
        ligne["mois"][mois - 1] += montant
        ligne["total"] += montant
        ligne["loyers_hc"] += montant
        deja.add((lot.pk, mois))

    # loyers repris d'un ancien suivi : comptés pour les mois sans paiement enregistré dans l'appli
    from .models import EncaissementHistorique
    historiques = EncaissementHistorique.objects.filter(mois__year=annee).select_related("lot__bien__proprietaire")
    if proprietaire:
        historiques = historiques.filter(lot__bien__proprietaire=proprietaire)
    for h in historiques:
        if (h.lot_id, h.mois.month) in deja:
            continue
        ligne = par_lot[h.lot]
        ligne["mois"][h.mois.month - 1] += h.montant
        ligne["total"] += h.montant
        ligne["loyers_hc"] += h.montant - h.charges
        ligne["charges"] += h.charges

    proprietaires = {}
    for lot in sorted(par_lot, key=lambda l: (l.bien.proprietaire.nom, l.bien.nom, l.designation)):
        proprio = lot.bien.proprietaire
        bloc_p = proprietaires.setdefault(proprio.pk, {"proprietaire": proprio, "biens": {}, "sous_total": _ligne_vide()})
        bloc_b = bloc_p["biens"].setdefault(lot.bien.pk, {"bien": lot.bien, "lots": [], "sous_total": _ligne_vide()})
        bloc_b["lots"].append({"lot": lot, "lcd": False, **par_lot[lot]})
        _ajouter(bloc_b["sous_total"], par_lot[lot])
        _ajouter(bloc_p["sous_total"], par_lot[lot])

    total = _ligne_vide()
    blocs = []
    for bloc_p in proprietaires.values():
        bloc_p["biens"] = list(bloc_p["biens"].values())
        _ajouter(total, bloc_p["sous_total"])
        blocs.append(bloc_p)
    return {"annee": annee, "proprietaires": blocs, "total": total, "mois": MOIS, "vue": "regles" if regles else "encaissements"}


def endettement(a_date, proprietaire=None):
    """Capital restant dû par prêt et par emprunteur à une date donnée, avec les intérêts de l'année."""
    from .models import Pret

    prets = Pret.objects.select_related("proprietaire", "bien")
    if proprietaire:
        prets = prets.filter(proprietaire=proprietaire)
    cles = ("montant", "mensualite", "interets", "restant")
    blocs, total = {}, dict.fromkeys(cles, Decimal(0))
    for pret in prets:
        restant = pret.capital_restant_du(a_date)
        ligne = {
            "pret": pret,
            "montant": pret.montant,
            "mensualite": pret.mensualite_au(a_date) if restant > 0 else Decimal(0),
            "interets": pret.cumul_annee(a_date.year)["interets"],
            "restant": restant,
        }
        bloc = blocs.setdefault(pret.proprietaire_id, {"proprietaire": pret.proprietaire, "lignes": [], **dict.fromkeys(cles, Decimal(0))})
        bloc["lignes"].append(ligne)
        for c in cles:
            bloc[c] += ligne[c]
            total[c] += ligne[c]
    for bloc in blocs.values():
        # Personne physique : prêts de la résidence principale séparés du locatif, avec un sous-total chacun.
        # Même règle que « Ma maison » et le tableau de bord : un bien suivi dans une comptabilité locative (2072, 2044,
        # LMNP, société) reste locatif même si la case « résidence principale » est cochée sur sa fiche.
        rp = [l for l in bloc["lignes"] if l["pret"].bien and l["pret"].bien.est_maison]
        if rp:
            locatif = [l for l in bloc["lignes"] if l not in rp]
            bloc["groupes"] = [{"libelle": libelle, "lignes": lignes, **{c: sum((l[c] for l in lignes), Decimal(0)) for c in cles}}
                               for libelle, lignes in (("Locatif", locatif), ("Résidence principale", rp)) if lignes]
            bloc["lignes"] = locatif + rp
        else:
            bloc["groupes"] = [{"libelle": "", "lignes": bloc["lignes"]}]
    return {"blocs": list(blocs.values()), "total": total, "date": a_date, "annee": a_date.year}
