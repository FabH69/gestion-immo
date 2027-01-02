"""Comptabilité › Revue des comptes : les recettes et les dépenses de plusieurs années, rangées par nature, avec l'écart
d'une année sur l'autre, par année ou mois par mois. Chaque montant s'ouvre sur ce qui le compose, pour corriger une
erreur sur place (voir revue_comptes.py).

Recettes (montants réels seulement, aucune estimation selon les baux) : loyers encaissés comme dans les déclarations
(2072/2044 : date du paiement, provisions de charges exclues ; LMNP/société : mois du loyer, charges comprises, suivi repris
pour les mois sans paiement), locations courte durée (encaissements saisis, sinon réservations importées, hors taxe de
séjour), autres recettes (factures codées en recette : lignes 2 et 3, produits financiers, indemnités).

Les biens en revenus fonciers (2044, 2072) sont codés sur les lignes du cerfa, ceux en LMNP ou en société sur des
rubriques : chaque ligne et chaque rubrique est rattachée à une nature commune (assurance, travaux, taxe foncière…) pour
pouvoir tout additionner. Les montants sont ceux des déclarations : annexe 2072 (forfait de 20 €, intérêts des prêts,
régularisation de copropriété retranchée) et récapitulatif par rubrique (réservations, échéancier des prêts ; aucune estimation).
Le capital des prêts et les dépenses non déductibles sont montrés à part, sous le total.
"""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from . import compta, dossiers
from .models import Bien, PieceComptable
from .memo_page import par_page

ZERO = Decimal("0.00")

# (code, libellé, lignes du cerfa 2072 / 2044, rubriques LMNP / société)
NATURES = [
    ("gestion", "Gestion, honoraires, commissions", {"6", "7"}, {"commission", "comptable", "gestion_loc", "honoraires_jur", "diagnostics", "frais_bancaires"}),
    ("menage", "Ménage, consommables, petit matériel", set(), {"menage", "consommables", "petit_materiel"}),
    ("assurance", "Assurance propriétaire (PNO)", {"8"}, {"pno"}),
    ("travaux", "Travaux, réparations, entretien", {"9"}, {"entretien"}),
    ("energie", "Énergie, eau, internet", set(), {"electricite", "eau", "fibre"}),
    ("copro", "Charges de copropriété", {"13", "14"}, {"copro"}),
    ("taxes", "Taxe foncière et impôts", {"12"}, {"taxe_fonciere", "impots_taxes"}),
    ("interets", "Intérêts et assurance d'emprunt", {"17"}, {"interets_pret", "assurance_pret", "interets_debit"}),
    ("autres", "Autres charges", {"10", "11", "15"}, {"autre"}),
]
HORS = ("hors", "Hors charges : capital des prêts, non déductible")
RECETTES = [
    ("loyers", "Loyers des baux"),
    ("courte", "Locations courte durée"),
    ("autres_recettes", "Autres recettes (indemnités, intérêts, subventions)"),
]
CODES_RECETTES = {c for c, _ in RECETTES}
PAR_LIGNE = {l: code for code, _, lignes, _ in NATURES for l in lignes}
PAR_RUBRIQUE = {r: code for code, _, _, rubriques in NATURES for r in rubriques}


def annees_par_defaut():
    t = timezone.localdate().year
    return list(range(t - 3, t + 1))


def biens_du_perimetre(dossier=None, proprietaire=None, bien=None):
    """Biens retenus : ceux d'un dossier, d'un propriétaire, un seul bien, ou tous les biens qui ont un dossier."""
    if bien is not None:
        return [bien]
    liste = [dossier] if dossier else dossiers.tous()
    pks = {pk for d in liste for pk in dossiers.biens(d).values_list("pk", flat=True)}
    qs = Bien.objects.filter(pk__in=pks)
    if proprietaire is not None:
        qs = qs.filter(proprietaire=proprietaire)
    return list(qs.select_related("proprietaire").order_by("nom"))


def _actif(bien, annee):
    return not bien.vendu or (bien.date_vente and bien.date_vente.year >= annee)


def connu(bien, annee):
    """Faux pour une année d'avant l'achat du bien : rien n'est connu, la colonne affiche « — » et sort de la moyenne."""
    return not bien.date_acquisition or bien.date_acquisition.year <= annee


@par_page
def montants_bien(bien, annee):
    """{nature: montant} d'un bien pour une année, avec « hors » pour le capital des prêts et le non déductible."""
    m = defaultdict(lambda: ZERO)
    if not _actif(bien, annee):
        return m
    if bien.comptabilite in compta.PAR_RUBRIQUE:
        for rubrique, mois in compta.detail_bien(bien, annee, compta.dernier_mois(annee)).items():
            total = sum((c["montant"] for c in mois.values()), ZERO)
            if rubrique in PieceComptable.PRODUITS:  # intérêts reçus : pas une dépense
                continue
            m["hors" if rubrique in ("pret", "acompte_immo") else PAR_RUBRIQUE.get(rubrique, "autres")] += total
    else:
        from .annexe2072 import colonne

        v = colonne(bien, annee)["valeurs"]
        for ligne, nature in PAR_LIGNE.items():
            montant = v.get(ligne, ZERO)
            m[nature] += -montant if ligne == "14" else montant  # régularisation de copropriété : à retrancher
        for pret in bien.prets.all():
            m["hors"] += pret.cumul_annee(annee)["capital"]
    non = PieceComptable.objects.filter(bien=bien, ligne="non").exclude(compta.MANQUE)
    non = non.filter(Q(date_paiement__year=annee) | Q(date_paiement__isnull=True, date__year=annee))
    m["hors"] += sum((p.montant for p in non), ZERO)
    for r in recettes_bien(bien, annee):
        m[r["code"]] += r["montant"]
    return m


def ecart(avant, apres):
    """Écart en euros et en % (None si l'année d'avant est à zéro) ; sens : « hausse », « baisse » ou « stable ».
    Pas d'écart (None) si l'une des deux années est inconnue (avant l'achat)."""
    if avant is None or apres is None:
        return None
    diff = apres - avant
    pct = (diff / avant * 100) if avant else None
    sens = "stable" if abs(diff) < 1 else "hausse" if diff > 0 else "baisse"
    return {"montant": diff, "pct": pct, "sens": sens}


def _val(montants, code):
    return None if montants is None else montants[code]


def synthese(annees, biens):
    """Tableau d'évolution : une ligne par nature (avec le détail par bien), une colonne par année, l'écart entre les deux dernières."""
    annees = sorted(annees)
    par_bien = {b.pk: {a: montants_bien(b, a) if connu(b, a) else None for a in annees} for b in biens}
    # une année est connue dès qu'un des biens du périmètre est acheté ; avant, « — » partout
    connues = [any(par_bien[b.pk][a] is not None for b in biens) for a in annees]

    def somme(liste, i):
        return sum((v for v in liste if v is not None), ZERO) if connues[i] else None

    def construire(natures, inverse=False):
        res = []
        for code, libelle in natures:
            valeurs = [somme([_val(par_bien[b.pk][a], code) for b in biens], i) for i, a in enumerate(annees)]
            if not any(valeurs):
                continue
            detail = []
            for b in biens:
                vb = [_val(par_bien[b.pk][a], code) for a in annees]
                if any(vb):
                    detail.append({"bien": b, "valeurs": vb, "cases": list(zip(annees, vb)),
                                   "ecart": ecart(vb[-2], vb[-1]) if len(vb) > 1 else None})
            res.append({"code": code, "libelle": libelle, "valeurs": valeurs, "cases": list(zip(annees, valeurs)),
                        "detail": detail, "inverse": inverse,
                        "ecart": ecart(valeurs[-2], valeurs[-1]) if len(annees) > 1 else None})
        return res

    lignes = construire([(n[0], n[1]) for n in NATURES])
    recettes = construire(RECETTES, inverse=True)
    totaux = [somme([l["valeurs"][i] for l in lignes], i) for i in range(len(annees))]
    totaux_recettes = [somme([l["valeurs"][i] for l in recettes], i) for i in range(len(annees))]
    resultat = [None if r is None or d is None else r - d for r, d in zip(totaux_recettes, totaux)]
    hors = [somme([_val(par_bien[b.pk][a], "hors") for b in biens], i) for i, a in enumerate(annees)]
    connus = [t for t in totaux if t is not None]
    hausses = sorted((l for l in lignes if l["ecart"] and l["ecart"]["sens"] == "hausse"), key=lambda l: -l["ecart"]["montant"])
    baisses = sorted((l for l in lignes if l["ecart"] and l["ecart"]["sens"] == "baisse"), key=lambda l: l["ecart"]["montant"])
    en_cours = timezone.localdate().year
    return {"annees": annees, "lignes": lignes, "totaux": totaux, "hors": hors if any(hors) else None,
            "recettes": recettes, "totaux_recettes": totaux_recettes, "resultat": resultat,
            "cases_totaux": list(zip(annees, totaux)), "cases_recettes": list(zip(annees, totaux_recettes)),
            "cases_resultat": list(zip(annees, resultat)), "hors_cases": list(zip(annees, hors)),
            "ecart_recettes": ecart(totaux_recettes[-2], totaux_recettes[-1]) if len(annees) > 1 else None,
            "ecart_resultat": ecart(resultat[-2], resultat[-1]) if len(annees) > 1 else None,
            "ecart_total": ecart(totaux[-2], totaux[-1]) if len(annees) > 1 else None,
            "moyenne": sum(connus, ZERO) / len(connus) if connus else ZERO,
            "premiere_connue": next((a for a, c in zip(annees, connues) if c), annees[0] if annees else None),
            "annees_inconnues": [a for a, c in zip(annees, connues) if not c],
            "plus_forte_hausse": hausses[0] if hausses else None, "plus_forte_baisse": baisses[0] if baisses else None,
            "annee_partielle": en_cours if en_cours in annees else None,
            "periode_partielle": compta.MOIS[compta.dernier_mois(en_cours) - 1] if en_cours in annees else ""}


# --- recettes : loyers, courte durée, autres recettes (montants réels uniquement) ------------------------------------------
def _locataires(bail):
    return ", ".join(str(l) for l in bail.locataires.all()) if bail else ""


@par_page
def recettes_bien(bien, annee):
    """[{code, mois, montant, date, libelle, type, ...}] : chaque recette réelle d'un bien pour une année, avec ce qu'il
    faut pour l'ouvrir ou la corriger (versement_id, paiement_id, piece, lot). Le mois 0 n'est jamais utilisé."""
    from datetime import date as _date

    from django.urls import reverse

    from .models import EncaissementHistorique, EncaissementLCD, Paiement

    res = []
    if not _actif(bien, annee):
        return res
    url_versement = lambda pk: reverse("admin:patrimoine_versement_change", args=[pk])
    if bien.comptabilite in compta.PAR_RUBRIQUE:
        # loyers : mois du loyer (engagement), charges comprises, comme le bilan LMNP ; suivi repris pour les mois sans paiement
        from .lmnp import _ouverture_du_comptable

        for lot in bien.lots.all():
            q = Q(echeance__periode__year=annee)
            if _ouverture_du_comptable(lot, annee):
                q |= Q(date__year=annee, echeance__periode__lt=_date(annee, 1, 1))
            groupes, payes = {}, set()
            for p in Paiement.objects.filter(q, echeance__bail__lot=lot).select_related("echeance__bail") \
                    .prefetch_related("echeance__bail__locataires").order_by("date", "pk"):
                periode = p.echeance.periode
                mois = periode.month if periode.year == annee else p.date.month
                if periode.year == annee:
                    payes.add(periode.month)
                cle = (p.versement_id or f"p{p.pk}", mois)
                g = groupes.setdefault(cle, {"code": "loyers", "mois": mois, "montant": ZERO, "date": p.date, "type": "versement",
                                             "versement_id": p.versement_id, "paiement_id": None if p.versement_id else p.pk,
                                             "bail_id": p.echeance.bail_id, "lot": lot,
                                             "libelle": f"{_locataires(p.echeance.bail) or 'locataire'} ({lot.designation}) · "
                                                        f"loyer de {compta.MOIS[periode.month - 1]} {periode.year}"})
                g["montant"] += p.montant
            for g in groupes.values():
                g["url"] = url_versement(g["versement_id"]) if g["versement_id"] else ""
                res.append(g)
            for h in EncaissementHistorique.objects.filter(lot=lot, mois__year=annee).exclude(mois__month__in=payes):
                res.append({"code": "loyers", "mois": h.mois.month, "montant": h.montant, "date": h.mois, "type": "historique",
                            "lot": lot, "url": reverse("admin:patrimoine_encaissementhistorique_change", args=[h.pk]),
                            "libelle": f"{lot.designation} · {compta.MOIS[h.mois.month - 1]} {annee} (suivi repris)"})
        # courte durée : encaissements saisis, sinon réservations importées (hors taxe de séjour)
        from .lcd import suivi_annuel

        for lot in bien.lots.all():
            saisies = {e.mois.month: e for e in EncaissementLCD.objects.filter(lot=lot, mois__year=annee)}
            if not saisies and lot.exploitation != "courte" and not lot.reservations_lcd.exists():
                continue
            url = f"{reverse('suivi_lcd')}?lot={lot.pk}&annee={annee}"
            for m in suivi_annuel(lot, annee):
                n = m["mois"]
                if n in saisies:
                    e = saisies[n]
                    montant, source = e.ca + e.aircover + e.regul, "encaissement saisi"
                else:
                    montant, source = m["brut"] - m["taxe"], "réservations importées"
                if montant:
                    res.append({"code": "courte", "mois": n, "montant": montant.quantize(Decimal("0.01")), "date": _date(annee, n, 1),
                                "type": "lcd", "lot": lot, "url": url,
                                "libelle": f"{lot.designation} · {compta.MOIS[n - 1]} {annee} ({source})"})
        # produits saisis en factures (intérêts reçus, indemnités, retenues sur dépôt)
        engagement = bien.comptabilite in ("lmnp", "societe")
        for p in PieceComptable.objects.filter(bien=bien, preremplie=False, rubrique__in=PieceComptable.PRODUITS).exclude(montant=None):
            jour = p.mois_concerne or ((p.date or p.date_paiement) if engagement else (p.date_paiement or p.date))
            if jour and jour.year == annee:
                res.append({"code": "autres_recettes", "mois": jour.month, "montant": p.montant, "date": p.date_paiement or p.date,
                            "type": "piece", "piece": p, "libelle": f"{p.fournisseur or ''} {p.libelle}".strip()})
    else:
        # 2072 / 2044 : loyers de la ligne 1 (date du paiement, provisions exclues) et factures des lignes 2 et 3
        from .annexe2072 import _annee_q, loyers_detailles

        for l in loyers_detailles(bien, annee):
            h = l.get("historique")
            vid = l.get("versement_id")
            if h is not None:
                url = reverse("admin:patrimoine_encaissementhistorique_change", args=[h.pk])
            else:
                url = url_versement(vid) if vid else ""
            res.append({"code": "loyers", "mois": l["date"].month, "montant": l["montant"], "date": l["date"],
                        "type": "historique" if h is not None else "versement", "versement_id": vid,
                        "paiement_id": None if vid or not l.get("paiements") else l["paiements"][0],
                        "bail_id": l["bail"].pk if l.get("bail") else None, "lot": l["lot"], "url": url,
                        "libelle": l["libelle"].split(" · ", 1)[-1]})
        for p in PieceComptable.objects.filter(_annee_q(annee), bien=bien, ligne__in=PieceComptable.RECETTES).exclude(montant=None):
            if p.a_codifier:
                continue
            res.append({"code": "autres_recettes", "mois": _mois_de(p), "montant": p.montant, "date": p.date_paiement or p.date,
                        "type": "piece", "piece": p, "libelle": f"{p.fournisseur or ''} {p.libelle}".strip()})
    for r in res:
        r["bien"] = bien
    return res


# --- vue mensuelle : une année (ou jusqu'à 3 côte à côte), mois par mois -------------------------------------------------
MAX_ANNEES_COMPAREES = 3


def _mois_de(p):
    jour = p.date_paiement or p.date
    return jour.month if jour else 0


def montants_bien_par_mois(bien, annee):
    """{nature: [13 montants]} d'un bien pour une année : l'index 0 reçoit ce qui n'a pas de mois (forfait de 20 € par
    local, charges LMNP saisies à l'année, écart entre l'attestation de la banque et l'échéancier), 1 à 12 les mois.
    La somme des 13 cases redonne toujours le montant annuel de montants_bien."""
    annuel = montants_bien(bien, annee)
    m = defaultdict(lambda: [ZERO] * 13)
    if not _actif(bien, annee):
        return m
    if bien.comptabilite in compta.PAR_RUBRIQUE:
        for rubrique, mois in compta.detail_bien(bien, annee, compta.dernier_mois(annee)).items():
            if rubrique in PieceComptable.PRODUITS:
                continue
            code = "hors" if rubrique in ("pret", "acompte_immo") else PAR_RUBRIQUE.get(rubrique, "autres")
            for n, case in mois.items():
                m[code][n] += case["montant"]
    else:
        from .annexe2072 import _annee_q

        par_ligne = {**PAR_LIGNE, "9b": "travaux"}
        for p in PieceComptable.objects.filter(_annee_q(annee), bien=bien).exclude(montant=None):
            if p.ligne == "non" or p.a_codifier or p.ligne not in par_ligne:
                continue
            m[par_ligne[p.ligne]][_mois_de(p)] += -abs(p.montant) if p.ligne == "14" else p.montant
        for pret in bien.prets.all():
            for e in pret.echeancier():
                if e["date"].year == annee:
                    m["interets"][e["date"].month] += e["interets"] + (e["assurance"] or ZERO)
                    m["hors"][e["date"].month] += e["capital"]
    non = PieceComptable.objects.filter(bien=bien, ligne="non").exclude(compta.MANQUE)
    for p in non.filter(Q(date_paiement__year=annee) | Q(date_paiement__isnull=True, date__year=annee)):
        m["hors"][_mois_de(p)] += p.montant
    for r in recettes_bien(bien, annee):
        m[r["code"]][r["mois"]] += r["montant"]
    # ce qui n'a pas pu être placé sur un mois (forfait, attestation de la banque…) va dans « à l'année »
    for code in set(annuel) | set(m):
        reste = annuel[code] - sum(m[code], ZERO)
        if reste:
            m[code][0] += reste
    return m


def par_mois(annees, biens):
    """Tableau mensuel : une ligne par nature et par année (jusqu'à 3 années comparées), une colonne par mois, le total.
    Les mois pas encore passés de l'année en cours et les années d'avant l'achat restent vides (None)."""
    annees = sorted(set(annees))[-MAX_ANNEES_COMPAREES:]
    donnees = {}
    for a in annees:
        presents = [b for b in biens if connu(b, a)]
        par_bien = [montants_bien_par_mois(b, a) for b in presents]
        dernier = compta.dernier_mois(a)
        donnees[a] = {"connue": bool(presents), "dernier": dernier,
                      "m": {code: [sum((pb[code][n] for pb in par_bien), ZERO) for n in range(13)]
                            for code in [n[0] for n in NATURES] + ["hors"] + [r[0] for r in RECETTES]}}
    avec_annee = any(donnees[a]["m"][code][0] for a in annees for code in donnees[a]["m"])

    def ligne(a, code):
        d = donnees[a]
        if not d["connue"]:
            return {"annee": a, "mois": [None] * 12, "a_l_annee": None, "total": None}
        v = d["m"][code]
        return {"annee": a, "mois": [v[n] if n <= d["dernier"] else None for n in range(1, 13)], "a_l_annee": v[0],
                "total": sum(v, ZERO)}

    def construire(natures):
        res = []
        for code, libelle in natures:
            rangs = [ligne(a, code) for a in annees]
            if any(r["total"] for r in rangs):
                res.append({"code": code, "libelle": libelle, "annees": rangs})
        return res

    lignes = construire([(n[0], n[1]) for n in NATURES])
    recettes = construire(RECETTES)

    def total(a, lignes=lignes):
        rangs = [l["annees"][annees.index(a)] for l in lignes]
        d = donnees[a]
        if not d["connue"]:
            return ligne(a, "hors") | {"annee": a}
        mois = [sum((r["mois"][i] or ZERO for r in rangs), ZERO) if i + 1 <= d["dernier"] else None for i in range(12)]
        return {"annee": a, "mois": mois, "a_l_annee": sum((r["a_l_annee"] or ZERO for r in rangs), ZERO),
                "total": sum((r["total"] or ZERO for r in rangs), ZERO)}

    totaux = [total(a) for a in annees]
    totaux_recettes = [total(a, recettes) for a in annees]

    def moins(x, y):
        return None if x is None or y is None else x - y

    resultat = [{"annee": r["annee"], "mois": [moins(x, y) for x, y in zip(r["mois"], d["mois"])],
                 "a_l_annee": moins(r["a_l_annee"], d["a_l_annee"]), "total": moins(r["total"], d["total"])}
                for r, d in zip(totaux_recettes, totaux)]
    hors = [ligne(a, "hors") for a in annees]
    en_cours = timezone.localdate().year
    return {"annees": annees, "lignes": lignes, "totaux": totaux, "hors": hors if any(h["total"] for h in hors) else None,
            "recettes": recettes, "totaux_recettes": totaux_recettes, "resultat": resultat,
            "avec_annee": avec_annee, "mois_titres": compta.MOIS_COURTS,
            "annees_inconnues": [a for a in annees if not donnees[a]["connue"]],
            "annee_partielle": en_cours if en_cours in annees else None,
            "periode_partielle": compta.MOIS[compta.dernier_mois(en_cours) - 1] if en_cours in annees else ""}


# --- détail d'une case du tableau mensuel : les factures (et leur ligne de relevé) qui la composent ---------------------
def _code_rubrique(rubrique):
    return "hors" if rubrique in ("pret", "acompte_immo") else PAR_RUBRIQUE.get(rubrique, "autres")


def _factures_bien(bien, annee):
    """[(code, mois, montant, pièce)] des factures d'un bien comptées dans montants_bien_par_mois pour l'année."""
    from .annexe2072 import _annee_q

    res = []
    if not _actif(bien, annee):
        return res
    if bien.comptabilite in compta.PAR_RUBRIQUE:
        engagement = bien.comptabilite in ("lmnp", "societe")
        jusqua = compta.dernier_mois(annee)
        for p in PieceComptable.objects.filter(bien=bien, preremplie=False).exclude(rubrique="").exclude(montant=None):
            if p.rubrique in PieceComptable.PRODUITS:
                continue
            jour = p.mois_concerne or ((p.date or p.date_paiement) if engagement else (p.date_paiement or p.date))
            if jour and jour.year == annee and jour.month <= jusqua:
                res.append((_code_rubrique(p.rubrique), jour.month, p.montant, p))
    else:
        par_ligne = {**PAR_LIGNE, "9b": "travaux"}
        for p in PieceComptable.objects.filter(_annee_q(annee), bien=bien).exclude(montant=None):
            if p.ligne == "non" or p.a_codifier or p.ligne not in par_ligne:
                continue
            res.append((par_ligne[p.ligne], _mois_de(p), -abs(p.montant) if p.ligne == "14" else p.montant, p))
    non = PieceComptable.objects.filter(bien=bien, ligne="non").exclude(compta.MANQUE)
    for p in non.filter(Q(date_paiement__year=annee) | Q(date_paiement__isnull=True, date__year=annee)):
        res.append(("hors", _mois_de(p), p.montant, p))
    return res


def _autres_sources(bien, annee, mois, codes):
    """Ce qui, en plus des factures, compose la case : réservations, échéances de prêt, forfait…"""
    from django.urls import reverse

    sources = []
    prets = f"{reverse('admin:patrimoine_pret_changelist')}?bien__id__exact={bien.pk}"
    if bien.comptabilite in compta.PAR_RUBRIQUE:
        lettres = set()
        for rubrique, par_mois_ in compta.detail_bien(bien, annee, compta.dernier_mois(annee)).items():
            if _code_rubrique(rubrique) in codes:
                for n, case in par_mois_.items():
                    if mois is None or n == mois:
                        lettres |= case["sources"] - ({"F"} if n else set())
        from .lmnp import courte_duree_dans_l_annee

        lot = next((l for l in bien.lots.all() if courte_duree_dans_l_annee(l, annee)), None)
        libelles = {
            "R": ("Courte durée : commissions, ménage, consommables des réservations",
                  f"{reverse('suivi_lcd')}?lot={lot.pk}&annee={annee}" if lot else ""),
            "P": ("Échéancier du prêt", prets),
            "F": ("Charges saisies à l'année", f"{reverse('admin:patrimoine_chargelmnp_changelist')}?annee={annee}"),
        }
        sources = [libelles[l] for l in sorted(lettres) if l in libelles]
    else:
        if codes & {"interets", "hors"} and bien.prets.exists():
            sources.append(("Échéancier du prêt (intérêts, assurance, capital) ou attestation de la banque", prets))
        if "gestion" in codes and mois in (None, 0):
            sources.append(("Forfait de 20 € par local (ligne 7)", ""))
    return sources


def detail_case(biens, annee, mois, code):
    """Factures (avec leur ligne de relevé) et autres sources d'une case du tableau mensuel.
    mois : 1 à 12, 0 pour « à l'année », None pour toute l'année ; code : une nature, « hors » ou « tout » (toutes les natures),
    une recette ou « recettes » (toutes les recettes)."""
    if code == "recettes" or code in CODES_RECETTES:
        codes = CODES_RECETTES if code == "recettes" else {code}
        res = []
        for b in biens:
            if connu(b, annee):
                res += [r for r in recettes_bien(b, annee) if r["code"] in codes and (mois is None or r["mois"] == mois)]
        res.sort(key=lambda r: (r["date"], r["libelle"]))
        return {"lignes": [], "autres": [], "recettes": res, "total": sum((r["montant"] for r in res), ZERO)}
    codes = {n[0] for n in NATURES} if code == "tout" else {code}
    lignes, autres, total = [], [], ZERO
    for b in biens:
        if not connu(b, annee):
            continue
        m = montants_bien_par_mois(b, annee)
        valeur = sum((sum(m[c], ZERO) if mois is None else m[c][mois] for c in codes), ZERO)
        factures = [(mo, montant, p) for c, mo, montant, p in _factures_bien(b, annee)
                    if c in codes and (mois is None or mo == mois)]
        for mo, montant, p in sorted(factures, key=lambda f: (f[2].date_paiement or f[2].date or timezone.localdate(), f[2].pk)):
            lignes.append({"bien": b, "piece": p, "montant": montant, "releve": list(p.lignes_releve.select_related("compte"))})
        reste = valeur - sum((f[1] for f in factures), ZERO)
        if reste:
            autres.append({"bien": b, "montant": reste, "sources": _autres_sources(b, annee, mois, codes)})
        total += valeur
    lignes.sort(key=lambda l: (l["piece"].date_paiement or l["piece"].date or timezone.localdate(), l["piece"].pk))
    return {"lignes": lignes, "autres": autres, "recettes": [], "total": total}
