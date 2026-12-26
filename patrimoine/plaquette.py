"""Plaquette des comptes d'un dossier qui a un bilan (LMNP 2031/2033, sociétés) : compte de résultat, bilan au 31/12,
soldes intermédiaires de gestion, fiscalité (plafond des amortissements, ARD, déficits, montants de la liasse à
recopier en EFI, cases de la 2042-C-PRO) et affectation du résultat.

Sources, sans double saisie :
- produits : loyers encaissés des lots (paiements, suivi repris, courte durée), comme le bilan LMNP ;
- charges : rubriques du récapitulatif (factures, réservations, prêts ; aucune estimation) ; capital remboursé et achats à
  amortir n'en sont pas ; dotations du registre des immobilisations ;
- bilan au 31/12 : s'il existe un bilan d'ouverture de l'année suivante (bilan du comptable), il fait foi. Sinon il se
  calcule à partir de celui de l'année d'avant : immobilisations du registre, soldes des comptes bancaires, capital
  restant dû des prêts, affectation du résultat précédent ; le compte de l'exploitant (LMNP) ou les comptes courants
  d'associés (société) équilibrent le bilan (apports et retraits de l'année, calculés par différence)."""
from collections import OrderedDict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from . import amortissements, dossiers
from .models import ClotureExercice, DeficitReporte, LigneBilanOuverture, Proprietaire, ReportAmortissements

ZERO = Decimal("0.00")
UN = Decimal(1)
R = LigneBilanOuverture.Rubrique

# postes du compte de résultat → rubriques du récapitulatif
POSTES = OrderedDict([
    ("achats", ("Achats (énergie, eau, consommables, petit matériel)", ["electricite", "eau", "consommables", "petit_materiel"])),
    ("externes", ("Services extérieurs (gestion, ménage, assurance, copropriété, entretien, honoraires…)",
                  ["commission", "menage", "fibre", "pno", "copro", "comptable", "gestion_loc", "honoraires_jur", "diagnostics", "entretien", "frais_bancaires", "autre",
                   "assurance_pret"])),  # assurance emprunteur : 616 assurances (charges externes), pas une charge financière
    ("impots", ("Impôts et taxes (taxe foncière, CFE)", ["taxe_fonciere", "impots_taxes"])),
    ("financieres", ("Intérêts des emprunts", ["interets_pret"])),
])
RUBRIQUE_POSTE = {r: p for p, (_, rs) in POSTES.items() for r in rs}
# produits saisis en factures (montants négatifs dans le récapitulatif) : AirCover / indemnités d'assurance (758, autres
# produits de gestion courante, 2033-B ligne 230) et intérêts reçus (produits financiers, ligne 280)
PRODUITS = OrderedDict([
    ("autres_produits", ("Autres produits (remboursements d'assurance, AirCover, retenues sur dépôts de garantie)",
                         ["indemnite_assur", "retenue_depot"])),
    ("produits_financiers", ("Produits financiers (intérêts reçus)", ["produits_fin"])),
])
RUBRIQUE_PRODUIT = {r: p for p, (_, rs) in PRODUITS.items() for r in rs}
DELAI_DEFICIT = 10  # déficits BIC non professionnels : imputables sur les 10 années suivantes


def euro(v):
    return Decimal(v or 0).quantize(UN, ROUND_HALF_UP)


def est_lmnp(dossier):
    return dossier["formulaire"] == "2031"


def a_l_ir(dossier):
    """LMNP et sociétés à l'impôt sur le revenu (SARL de famille, SCI à l'IR) : plafond des amortissements (art. 39 C),
    résultat imposé chez l'exploitant ou les associés."""
    p = dossier.get("proprietaire")
    return est_lmnp(dossier) or (p is not None and p.type != Proprietaire.Type.SCI_IS)


def est_sarl(dossier):
    p = dossier.get("proprietaire")
    return p is not None and p.type == Proprietaire.Type.SARL_FAMILLE


# --- compte de résultat ------------------------------------------------------------------------------------------------
def _recettes_bien(bien, annee):
    """Chiffre d'affaires du bien ; société assujettie à la TVA : hors taxe pour les lots dont les loyers y sont soumis."""
    from . import lmnp, tva

    total = ZERO
    for lot in bien.lots.all():
        if lmnp.courte_duree_dans_l_annee(lot, annee):
            recettes, _ = lmnp._courte_duree(lot, annee)
            if lmnp._a_un_bail_dans_l_annee(lot, annee):
                recettes = lmnp._recettes_baux(lot, annee) + recettes
        else:
            recettes = lmnp._recettes_baux(lot, annee)
        ttc = sum((Decimal(r["montant"]) for r in recettes), ZERO)
        total += tva.hors_taxe(ttc, tva.taux_du_lot(lot, date(annee, 12, 31)))
    return total


def _dotations_bien(bien, annee, lmnp_dossier):
    from .models import ChargeLMNP

    dot = amortissements.dotations_biens([bien], annee)
    if lmnp_dossier:  # ancien mode : total des amortissements recopié du comptable, par lot
        dot += sum((c.montant for c in ChargeLMNP.objects.filter(lot__bien=bien, annee=annee,
                                                                   categorie=ChargeLMNP.Categorie.AMORTISSEMENT)), ZERO)
    return dot


def _extourne_fnp(dossier, annee):
    """Factures non parvenues (408) du bilan d'ouverture de l'année, saisi depuis le bilan du comptable."""
    lignes = LigneBilanOuverture.objects.filter(dossier=dossier["code"], annee=annee, rubrique=R.DETTES)
    # sauf la part de la conciergerie (ménage, commission de décembre) : elle est dans le suivi courte durée de l'année d'avant
    return sum((l.montant for l in lignes if ("408" in l.libelle or "non parvenu" in l.libelle.lower())
                and "conciergerie" not in l.libelle.lower()), ZERO)


def resultat(dossier, annee, ajustements=True):
    """Compte de résultat de l'année : par bien et au total (CA, achats, services extérieurs, impôts, dotations,
    charges financières, résultats intermédiaires) et le détail par rubrique. ajustements=False : sans les écritures
    d'ajustement selon le comptable (pour les recalculer)."""
    from .compta import detail_bien
    from .models import PieceComptable

    libelles = PieceComptable.LIBELLES_RUBRIQUES
    par_bien, detail = [], OrderedDict()
    for bien in dossiers.biens(dossier, annee):
        d = detail_bien(bien, annee, 12)
        rub = {code: sum((c["montant"] for c in d[code].values()), ZERO) for code in RUBRIQUE_POSTE if code in d}
        b = {"bien": bien, "ca": _recettes_bien(bien, annee), "rubriques": rub,
             "dotations": _dotations_bien(bien, annee, est_lmnp(dossier))}
        for p in POSTES:
            b[p] = sum((m for code, m in rub.items() if RUBRIQUE_POSTE[code] == p), ZERO)
        for p, (_, codes) in PRODUITS.items():
            b[p] = -sum((sum((c["montant"] for c in d[code].values()), ZERO) for code in codes if code in d), ZERO)
        _soldes(b)
        par_bien.append(b)
        for code, m in rub.items():
            if m:
                detail[code] = detail.get(code, ZERO) + m
    # factures non parvenues du bilan d'ouverture repris du comptable (408) : la facture arrive dans l'année et y est
    # saisie, mais la charge était déjà dans l'exercice d'avant → extourne (sinon comptée deux fois)
    extourne = _extourne_fnp(dossier, annee)
    if extourne and par_bien:
        par_bien[0]["externes"] -= extourne
        _soldes(par_bien[0])
    # écritures d'ajustement selon le comptable (année calée sur ses comptes quand des pièces manquent)
    from .models import AjustementComptable

    ajusts = list(AjustementComptable.objects.filter(dossier=dossier["code"], annee=annee)) if ajustements and par_bien else []
    for a in ajusts:
        par_bien[0][a.poste] = par_bien[0].get(a.poste, ZERO) + a.montant
    if ajusts:
        _soldes(par_bien[0])
    total = {"ca": sum((b["ca"] for b in par_bien), ZERO), "dotations": sum((b["dotations"] for b in par_bien), ZERO)}
    for p in list(POSTES) + list(PRODUITS):
        total[p] = sum((b[p] for b in par_bien), ZERO)
    _soldes(total)
    ordre = list(RUBRIQUE_POSTE)
    total["detail"] = [{"code": c, "libelle": libelles.get(c, c), "poste": RUBRIQUE_POSTE[c], "montant": detail[c]}
                       for c in sorted(detail, key=ordre.index)]
    if extourne and par_bien:
        total["detail"].append({"code": "extourne_fnp", "libelle": "Extourne des factures non parvenues du bilan d'ouverture (408)",
                                "poste": "externes", "montant": -extourne})
    for a in ajusts:
        if a.poste in POSTES:
            total["detail"].append({"code": f"ajust_{a.pk}", "libelle": f"Ajustement selon le comptable – {a.libelle}",
                                    "poste": a.poste, "montant": a.montant})
    total["ajustements"] = [{"poste": a.poste, "libelle": f"{a.get_poste_display()} : {a.libelle}", "montant": a.montant} for a in ajusts]
    total["produits_detail"] = [{"code": p, "libelle": lib, "montant": total[p]} for p, (lib, _) in PRODUITS.items() if total[p]]
    total["vide"] = not total["ca"] and not total["charges"] and not total["produits_exploitation"]
    return {"biens": par_bien, "total": total}


def _soldes(x):
    x["valeur_ajoutee"] = x["ca"] - x["achats"] - x["externes"]
    x["ebe"] = x["valeur_ajoutee"] - x["impots"]
    x.setdefault("autres_produits", ZERO)
    x.setdefault("produits_financiers", ZERO)
    x["produits_exploitation"] = x["ca"] + x["autres_produits"]
    x["exploitation"] = x["ebe"] + x["autres_produits"] - x["dotations"]
    x["resultat_financier"] = x["produits_financiers"] - x["financieres"]
    x["resultat"] = x["exploitation"] + x["resultat_financier"]
    x["charges_exploitation"] = x["achats"] + x["externes"] + x["impots"] + x["dotations"]
    x["charges"] = x["charges_exploitation"] + x["financieres"]
    x["caf"] = x["resultat"] + x["dotations"]


# --- affectation du résultat -------------------------------------------------------------------------------------------
def affectation_proposee(dossier, resultat_n, capital, reserve_legale, report):
    """LMNP : tout au compte de l'exploitant. Société : perte en report à nouveau ; bénéfice : 5 % en réserve légale
    (jusqu'à 10 % du capital, SARL), puis apurement du report à nouveau négatif, le reste en report à nouveau."""
    a = {"reserve_legale": ZERO, "reserves": ZERO, "report_a_nouveau": ZERO, "distribution": ZERO, "exploitant": ZERO}
    if est_lmnp(dossier):
        a["exploitant"] = resultat_n
        return a
    if resultat_n <= 0:
        a["report_a_nouveau"] = resultat_n
        return a
    reste = resultat_n
    if est_sarl(dossier):
        plafond = max(capital / 10 - reserve_legale, ZERO)
        a["reserve_legale"] = min((resultat_n * 5 / 100).quantize(Decimal("0.01")), plafond)
        reste -= a["reserve_legale"]
    a["report_a_nouveau"] = reste
    return a


def affectation(dossier, annee, resultat_n, bilan_n):
    """Affectation du résultat de l'année : celle validée (ClotureExercice), sinon celle proposée."""
    c = ClotureExercice.objects.filter(dossier=dossier["code"], annee=annee).first()
    if c and c.validee_le:
        return {"reserve_legale": c.reserve_legale, "reserves": c.reserves, "report_a_nouveau": c.report_a_nouveau,
                "distribution": c.distribution, "exploitant": c.exploitant, "validee": True, "cloture": c}
    a = affectation_proposee(dossier, resultat_n, bilan_n["capital_social"], bilan_n["reserve_legale"], bilan_n["report"])
    return {**a, "validee": False, "cloture": c}


# --- bilan -------------------------------------------------------------------------------------------------------------
def _genre_capitaux(libelle):
    t = (libelle or "").lower()
    if "résultat" in t or "resultat" in t:
        return "resultat"
    if "report" in t or t.startswith("11") or t.startswith("119") or t.startswith("110"):
        return "report"
    if "légale" in t or "legale" in t or t.startswith("1061"):
        return "reserve_legale"
    if "réserve" in t or "reserve" in t or t.startswith("106"):
        return "reserves"
    return "capital"


def _immo_financiere(ligne):
    t = f"{ligne.compte_fec} {ligne.libelle}".lower()
    return ligne.compte_fec.startswith("27") or "dépôt" in t or "depot" in t or "caution" in t or t.strip().startswith("27")


def _premiere_annee(dossier):
    return LigneBilanOuverture.objects.filter(dossier=dossier["code"]).order_by("annee").values_list("annee", flat=True).first()


def _vide():
    return {"capitaux": [], "associes": [], "emprunts": [], "depots": [], "dettes": [], "creances": [], "autre_actif": [],
            "financieres": [], "tresorerie": []}


def _depuis_lignes(lignes):
    b = _vide()
    for l in lignes:
        x = {"libelle": l.libelle or l.get_rubrique_display(), "montant": l.montant}
        if l.rubrique == R.CAPITAUX:
            b["capitaux"].append({**x, "genre": _genre_capitaux(l.libelle or "")})
        elif l.rubrique == R.AUTRE_ACTIF:
            b["financieres" if _immo_financiere(l) else "autre_actif"].append(x)
        else:
            b[{R.TRESORERIE: "tresorerie", R.CREANCES: "creances", R.ASSOCIES: "associes", R.EMPRUNTS: "emprunts",
               R.DEPOTS: "depots", R.DETTES: "dettes"}[l.rubrique]].append(x)
    return b


def _factures_a_payer(dossier, fin):
    from .models import PieceComptable

    qs = (PieceComptable.objects.filter(bien__in=dossiers.biens(dossier), preremplie=False, date__lte=fin, date_paiement__gt=fin)
          .exclude(rubrique__in=list(PieceComptable.PRODUITS)).exclude(montant=None))
    return sum((p.montant for p in qs), ZERO)


def _creances(dossier, fin):
    """À recevoir au 31/12 : loyers de l'année payés après le 31/12, et reversement de décembre de la conciergerie
    (courte durée, versé en janvier) pour son chiffre d'affaires. En face, les charges de décembre retenues par la
    conciergerie (commission, frais, ménage sans facture) sont à payer. Renvoie (créances, dettes)."""
    from .models import EncaissementLCD, Paiement, PieceComptable

    biens = dossiers.biens(dossier)
    loyers = sum((p.montant for p in Paiement.objects.filter(echeance__bail__lot__bien__in=biens, echeance__periode__lte=fin,
                                                             date__gt=fin)), ZERO)
    lcd_ca, lcd_charges = ZERO, ZERO
    for e in EncaissementLCD.objects.filter(lot__bien__in=biens, mois=date(fin.year, 12, 1)).select_related("lot"):
        lcd_ca += e.ca + e.aircover + e.regul
        menage_facture = PieceComptable.objects.filter(bien=e.lot.bien, rubrique="menage", preremplie=False,
                                                       date__year=fin.year, date__month=12).exists()
        lcd_charges += e.commission + e.frais + (ZERO if menage_facture else e.menage)
    creances = []
    if loyers:
        creances.append({"libelle": "Loyers de l'année payés après le 31/12", "montant": loyers})
    if lcd_ca:
        creances.append({"libelle": "Conciergerie : reversement de décembre à recevoir (chiffre d'affaires)", "montant": lcd_ca})
    dettes = [{"libelle": "Conciergerie : charges de décembre (commission, ménage)", "montant": lcd_charges}] if lcd_charges else []
    return creances, dettes


def _depots_detenus(dossier, fin):
    """Dépôts de garantie détenus au 31/12 (encaissements − retenues − restitutions), ou None si aucun mouvement."""
    from .models import MouvementDepot

    ms = list(MouvementDepot.objects.filter(bail__lot__bien__in=dossiers.biens(dossier), date__lte=fin))
    if not ms:
        return None
    return sum((m.montant_signe for m in ms), ZERO)


def bilan(dossier, annee, _cache=None):
    """Bilan au 31/12/annee. source : « arrete » (bilan d'ouverture de l'année suivante, celui du comptable),
    « calcule » (à partir de l'année d'avant) ou « vide » (rien avant)."""
    cache = {} if _cache is None else _cache
    if annee in cache:
        return cache[annee]
    reg, tot = amortissements.registre(dossier, annee)
    reg = [l for l in reg if not l["sortie"]] + amortissements.acquises_pas_en_service(dossier, annee)
    from . import immos_en_cours

    en_cours = immos_en_cours.total_au_31_12(dossier, annee)  # acomptes versés (238) : à l'actif, ni amortis ni en charge
    immo = {"brut": sum((l["valeur"] for l in reg), ZERO) + en_cours, "amort": sum((l["valeur"] - l["vnc"] for l in reg), ZERO),
            "registre": reg, "en_cours": en_cours}
    immo["net"] = immo["brut"] - immo["amort"]
    lignes = list(LigneBilanOuverture.objects.filter(dossier=dossier["code"], annee=annee + 1))
    premiere = _premiere_annee(dossier)
    res = None
    if lignes:
        b = _depuis_lignes(lignes)
        source, res_n = "arrete", None
        if not any(x["genre"] == "resultat" for x in b["capitaux"]):
            # bilan d'ouverture saisi après affectation (résultat déjà viré) : on remet le résultat de l'année à part
            res = resultat(dossier, annee)
            r = res["total"]["resultat"]
            if r:
                if est_lmnp(dossier) and b["associes"]:
                    b["associes"][0]["montant"] -= r
                else:
                    ligne = next((x for x in b["capitaux"] if x["genre"] == "report"), None)
                    if ligne is None:
                        ligne = {"libelle": "Report à nouveau", "montant": ZERO, "genre": "report"}
                        b["capitaux"].append(ligne)
                    ligne["montant"] -= r
                b["capitaux"].append({"libelle": "Résultat de l'exercice", "montant": r, "genre": "resultat"})
    else:
        source = "calcule" if premiere is not None and annee + 1 > premiere else "vide"
        prec = bilan(dossier, annee - 1, cache) if source == "calcule" else None
        b = _vide() if prec is None else {k: [dict(x) for x in prec["postes"][k]] for k in _vide()}
        res = resultat(dossier, annee)
        res_n = res["total"]["resultat"]
        if prec is not None:  # affectation du résultat de l'année d'avant
            a = affectation(dossier, annee - 1, prec["resultat"], prec)
            capitaux = [x for x in b["capitaux"] if x["genre"] != "resultat"]
            for genre, cle, libelle in (("reserve_legale", "reserve_legale", "Réserve légale"), ("reserves", "reserves", "Autres réserves"),
                                        ("report", "report_a_nouveau", "Report à nouveau")):
                if a[cle]:
                    ligne = next((x for x in capitaux if x["genre"] == genre), None)
                    if ligne is None:
                        ligne = {"libelle": libelle, "montant": ZERO, "genre": genre}
                        capitaux.append(ligne)
                    ligne["montant"] += a[cle]
            b["capitaux"] = capitaux
            if a["distribution"]:
                b["associes"].append({"libelle": f"Dividendes {annee - 1} à verser", "montant": a["distribution"]})
            exploitant_report = a["exploitant"]
        else:
            exploitant_report = ZERO
        # trésorerie : solde de chaque compte bancaire au 31/12
        from . import soldes

        dispo = soldes.disponibilites(dossier, annee)
        if dispo and dispo["controles"]:
            b["tresorerie"] = [{"libelle": c.compte.nom, "montant": c.final or ZERO} for c in dispo["controles"]]
        # dettes fournisseurs : factures datées de l'année ou avant, payées après le 31/12 (les dettes du bilan d'avant
        # sont soldées dans l'année) ; dépôts de garantie : ce que l'appli détient au 31/12 sur les baux du dossier
        fin_annee = date(annee, 12, 31)
        a_payer = _factures_a_payer(dossier, fin_annee)
        b["dettes"] = [{"libelle": "Factures à payer au 31/12 (fournisseurs)", "montant": a_payer}] if a_payer else []
        from . import fnp

        non_parvenues = fnp.total(dossier, annee)  # saisies à la clôture (408100)
        if non_parvenues:
            b["dettes"].append({"libelle": "Fournisseurs – factures non parvenues (408)", "montant": non_parvenues})
        # créances : celles du bilan d'avant sont encaissées dans l'année ; restent les loyers et le reversement de décembre
        b["creances"], dettes_lcd = _creances(dossier, fin_annee)
        b["dettes"] += dettes_lcd
        # société assujettie à la TVA : TVA à payer (44551) ou crédit de TVA (44567) au 31/12, à partir de celle du bilan
        # d'avant (ses lignes de TVA sont remplacées)
        from . import tva

        position_tva = tva.lignes_bilan(dossier, annee, prec["postes"] if prec is not None else {})
        if position_tva is not None:
            dettes_tva, actif_tva = position_tva
            b["dettes"] += dettes_tva
            b["autre_actif"] = [x for x in b["autre_actif"] if not tva.est_ligne_tva(x["libelle"])] + actif_tva
        depots = _depots_detenus(dossier, fin_annee)
        if depots is not None:
            b["depots"] = [{"libelle": "Dépôts de garantie reçus des locataires", "montant": depots}] if depots else []
        # emprunts : capital restant dû des prêts de l'appli
        from .fec import _prets

        prets = list(_prets(dossier, dossiers.biens(dossier)))
        if prets:
            fin = date(annee, 12, 31)
            b["emprunts"] = [{"libelle": str(p), "montant": p.capital_restant_du(fin)} for p in prets if p.capital_restant_du(fin)]
            b["emprunts"] += [{"libelle": f"Intérêts courus non échus – {p}", "montant": p.interets_reportes_au(fin)}
                              for p in prets if p.interets_reportes_au(fin)]
            # prélèvement partiel (provision insuffisante) pas encore complété : la banque attend le reste de l'échéance
            from . import echeances_pret

            b["emprunts"] += [{"libelle": f"Échéance du {d:%d/%m/%Y} restant à prélever – {p}", "montant": r}
                              for p, d, r in echeances_pret.restes_au(prets, fin)]
        b["capitaux"].append({"libelle": "Résultat de l'exercice", "montant": res_n, "genre": "resultat"})
        # équilibre : compte de l'exploitant (LMNP) ou comptes courants d'associés
        actif = immo["net"] + sum((x["montant"] for k in ("financieres", "creances", "autre_actif", "tresorerie") for x in b[k]), ZERO)
        autres_passif = sum((x["montant"] for k in ("capitaux", "emprunts", "depots", "dettes") for x in b[k]), ZERO)
        associes_avant = sum((x["montant"] for x in b["associes"]), ZERO) + exploitant_report
        associes = actif - autres_passif
        b["associes"] = [{"libelle": "Compte de l'exploitant" if est_lmnp(dossier) else "Comptes courants d'associés",
                          "montant": associes}]
        b["mouvement_associes"] = associes - associes_avant
    postes = {k: b[k] for k in _vide()}
    somme = lambda *ks: sum((x["montant"] for k in ks for x in postes[k]), ZERO)
    capitaux = postes["capitaux"]
    resultat_n = sum((x["montant"] for x in capitaux if x["genre"] == "resultat"), ZERO)
    out = {"annee": annee, "source": source, "postes": postes, "immo": immo,
           "actif_circulant": somme("creances", "autre_actif", "tresorerie"),
           "total_actif": immo["net"] + somme("financieres", "creances", "autre_actif", "tresorerie"),
           "capitaux_propres": somme("capitaux"), "resultat": resultat_n if source == "arrete" else res_n,
           "dettes": somme("associes", "emprunts", "depots", "dettes"),
           "capital_social": sum((x["montant"] for x in capitaux if x["genre"] == "capital"), ZERO),
           "reserve_legale": sum((x["montant"] for x in capitaux if x["genre"] == "reserve_legale"), ZERO),
           "report": sum((x["montant"] for x in capitaux if x["genre"] == "report"), ZERO),
           "mouvement_associes": b.get("mouvement_associes"), "resultat_calcule": res}
    if est_lmnp(dossier):  # le compte de l'exploitant fait partie des capitaux propres d'une entreprise individuelle
        out["capitaux_propres"] += somme("associes")
        out["dettes"] -= somme("associes")
    out["total_passif"] = out["capitaux_propres"] + out["dettes"]
    out["ecart"] = out["total_actif"] - out["total_passif"]
    cache[annee] = out
    return out


# --- fiscalité ---------------------------------------------------------------------------------------------------------
def _plafond(res_total, ard_debut):
    """Plafond des amortissements (art. 39 C) : déduits dans la limite du résultat avant amortissements."""
    dot = res_total["dotations"]
    avant = res_total["resultat"] + dot
    disponible = dot + ard_debut
    deduit = min(disponible, max(avant, ZERO))
    return {"dotations": dot, "avant": avant, "ard_debut": ard_debut, "deduit": deduit, "ard_fin": disponible - deduit,
            "reintegre": max(dot - deduit, ZERO), "ard_utilises": max(deduit - dot, ZERO), "fiscal": avant - deduit,
            "ard_crees": max(dot - deduit, ZERO)}


def ard_debut(dossier, annee):
    """ARD au 1er janvier : report saisi à la reprise, puis calcul année par année."""
    rep = ReportAmortissements.objects.filter(dossier=dossier["code"]).first()
    debut = rep.annee if rep else _premiere_annee(dossier)
    if debut is None or debut > annee:
        return rep.montant if rep and rep.annee == annee else ZERO
    reste = rep.montant if rep else ZERO
    for y in range(max(debut, annee - 15), annee):
        reste = _plafond(resultat(dossier, y)["total"], reste)["ard_fin"]
    return reste


def deficits(dossier, annee, fiscal_n):
    """LMNP : déficits BIC non professionnels encore reportables au 31/12 (repris de la dernière déclaration, cases
    5GA à 5GJ, puis calculés). [{origine, montant, limite}]"""
    if not est_lmnp(dossier):
        return [{"origine": annee, "montant": -fiscal_n, "limite": annee + DELAI_DEFICIT}] if fiscal_n < 0 else []
    base = DeficitReporte.objects.filter(nature=DeficitReporte.Nature.LMNP, au_31_12__lt=annee).order_by("-au_31_12").first()
    stock = {}
    depart = annee
    if base:
        depart = base.au_31_12 + 1
        for d in DeficitReporte.objects.filter(nature=DeficitReporte.Nature.LMNP, au_31_12=base.au_31_12):
            stock[d.annee_origine] = d.montant
    for y in range(depart, annee + 1):
        f = fiscal_n if y == annee else _plafond(resultat(dossier, y)["total"], ard_debut(dossier, y))["fiscal"]
        stock = {o: m for o, m in stock.items() if o + DELAI_DEFICIT >= y}
        if f < 0:
            stock[y] = stock.get(y, ZERO) - f
        elif f > 0:
            reste = f
            for o in sorted(stock):
                pris = min(stock[o], reste)
                stock[o] -= pris
                reste -= pris
    return [{"origine": o, "montant": m, "limite": o + DELAI_DEFICIT} for o, m in sorted(stock.items()) if m > 0]


def fiscalite(dossier, annee, res_total):
    ir = a_l_ir(dossier)
    if ir:
        f = _plafond(res_total, ard_debut(dossier, annee))
    else:
        f = {"dotations": res_total["dotations"], "avant": res_total["resultat"] + res_total["dotations"], "ard_debut": ZERO,
             "deduit": res_total["dotations"], "ard_fin": ZERO, "reintegre": ZERO, "ard_utilises": ZERO,
             "fiscal": res_total["resultat"], "ard_crees": ZERO}
    f["ir"] = ir
    f["deficits"] = deficits(dossier, annee, f["fiscal"]) if ir else []
    f["associes"] = []
    p = dossier.get("proprietaire")
    if ir and p is not None:
        for a in p.associes.all():
            part = (f["fiscal"] * (a.parts or 0) / 100).quantize(UN, ROUND_HALF_UP)
            f["associes"].append({"nom": a.nom, "parts": a.parts, "part": part})
    return f


def cases_2042(dossier, f):
    """Cases de la 2042-C-PRO (location meublée non professionnelle, régime réel)."""
    benef = f["fiscal"] > 0
    case = ("5NA", "5OA", "5PA") if benef else ("5NZ", "5OZ", "5PZ")
    if not f["ir"]:
        return []
    if est_lmnp(dossier):
        return [{"qui": "L'exploitant (déclarant 1 ; déclarant 2 : " + case[1] + ")", "case": case[0], "montant": euro(abs(f["fiscal"]))}]
    return [{"qui": a["nom"], "case": f"{case[0]} (déclarant 1), {case[1]} (déclarant 2) ou {case[2]} (personne à charge)",
             "montant": euro(abs(a["part"]))} for a in f["associes"]]


def liasse(dossier, annee, b, res, f):
    """Montants de la 2031 et des 2033-A / 2033-B à recopier en EFI : [(formulaire, [(case, libellé, montant)])]."""
    p = b["postes"]
    s = lambda k: sum((x["montant"] for x in p[k]), ZERO)
    cap = lambda genre: sum((x["montant"] for x in p["capitaux"] if x["genre"] == genre), ZERO)
    t = res
    fiscal = f["fiscal"]
    page1 = [("Case 1, col. 1" if fiscal >= 0 else "Case 1, col. 2", "Résultat fiscal : " + ("bénéfice" if fiscal >= 0 else "déficit"), abs(fiscal)),
             ("Cadre C 7 " + ("a" if fiscal >= 0 else "b"), "dont BIC non professionnels", abs(fiscal))]
    exploitant = s("associes") if est_lmnp(dossier) else ZERO
    a = [("028", "Immobilisations corporelles – brut" + (" (y c. en cours et acomptes)" if b["immo"].get("en_cours") else ""),
          b["immo"]["brut"]),
         ("030", "Immobilisations corporelles – amortissements", b["immo"]["amort"]),
         ("040", "Immobilisations financières (dépôts versés)", s("financieres")),
         ("044", "Total I – brut", b["immo"]["brut"] + s("financieres")),
         ("048", "Total I – amortissements", b["immo"]["amort"]),
         ("068", "Clients et comptes rattachés", s("creances")),
         ("072", "Autres créances", s("autre_actif")),
         ("084", "Disponibilités", s("tresorerie")),
         ("096", "Total II", b["actif_circulant"]),
         ("110", "Total général actif – brut", b["immo"]["brut"] + s("financieres") + b["actif_circulant"]),
         ("112", "Total général actif – amortissements", b["immo"]["amort"]),
         ("120", "Capital social ou individuel" + (" (compte de l'exploitant)" if est_lmnp(dossier) else ""), cap("capital") + exploitant),
         ("126", "Réserve légale", cap("reserve_legale")),
         ("132", "Autres réserves", cap("reserves")),
         ("134", "Report à nouveau", cap("report")),
         ("136", "Résultat de l'exercice", cap("resultat")),
         ("142", "Total I – capitaux propres", b["capitaux_propres"]),
         ("156", "Emprunts et dettes assimilées (y c. dépôts reçus)", s("emprunts") + s("depots")),
         ("166", "Fournisseurs et comptes rattachés", s("dettes")),
         ("173", "Comptes courants d'associés", ZERO if est_lmnp(dossier) else s("associes")),
         ("176", "Total III – dettes", b["dettes"]),
         ("180", "Total général passif", b["total_passif"])]
    benef = t["resultat"] >= 0
    bb = [("218", "Production vendue – services (loyers)", t["ca"]),
          ("230", "Autres produits (remboursements d'assurance, AirCover)", t["autres_produits"]),
          ("232", "Total des produits d'exploitation", t["produits_exploitation"]),
          ("242", "Autres charges externes", t["achats"] + t["externes"]),
          ("244", "Impôts, taxes et versements assimilés", t["impots"]),
          ("254", "Dotations aux amortissements", t["dotations"]),
          ("264", "Total des charges d'exploitation", t["charges_exploitation"]),
          ("270", "Résultat d'exploitation", t["exploitation"]),
          ("280", "Produits financiers", t["produits_financiers"]),
          ("294", "Charges financières", t["financieres"]),
          ("310", "Bénéfice ou perte", t["resultat"]),
          ("312" if benef else "314", "Résultat comptable reporté (" + ("bénéfice" if benef else "déficit") + ")", abs(t["resultat"])),
          ("318", "Amortissements non déductibles (art. 39 C)", f["reintegre"]),
          ("350", "Déductions diverses : amortissements différés utilisés", f["ard_utilises"]),
          ("352" if fiscal >= 0 else "354", "Résultat fiscal avant imputation des déficits", abs(fiscal)),
          ("370" if fiscal >= 0 else "372", "Résultat fiscal après imputation des déficits", abs(fiscal))]
    blocs = [("2031 – page 1", page1), ("2033-A – Bilan simplifié", a), ("2033-B – Compte de résultat simplifié", bb)]
    if f["associes"]:
        blocs.append(("2031-bis – Répartition entre associés (quote-part non professionnelle)",
                      [("", f"{x['nom']} ({x['parts'] or 0} %)", x["part"]) for x in f["associes"]]))
    return [{"titre": titre, "lignes": [{"case": c, "libelle": l, "montant": euro(m)} for c, l, m in lignes if c in ("120", "136", "310", "270") or m]}
            for titre, lignes in blocs]


# --- ensemble ----------------------------------------------------------------------------------------------------------
def _fr(v):
    return f"{v:,.2f} €".replace(",", "\u202f").replace(".", ",").replace("-", "−")


def incomplet(dossier, annee):
    """Ce qui reste à saisir avant d'éditer la plaquette de l'année : lignes du relevé pas encore classées (« À vérifier »,
    « Sûres » ou « Non reconnues ») sur les comptes du dossier, et factures déposées pas encore classées.
    {"lignes": [{compte, nb, url}], "nb_lignes", "nb_factures", "url_factures", "vide"}."""
    from . import cloture

    lignes = cloture.lignes_a_classer(dossier, annee)
    nb_factures = dossiers.a_saisir(dossier).count()
    nb_lignes = sum(x["nb"] for x in lignes)
    return {"lignes": lignes, "nb_lignes": nb_lignes, "nb_factures": nb_factures,
            "url_factures": dossiers.resume_liens(dossier, annee)["lien_a_saisir"], "vide": not nb_lignes and not nb_factures}


def controles(dossier, annee, b, t=None, manque=None):
    from . import soldes

    out = [{"libelle": "Bilan équilibré (actif = passif)", "ok": abs(b["ecart"]) < 1,
            "texte": _fr(b["total_actif"]) if abs(b["ecart"]) < 1 else f"écart {_fr(b['ecart'])}"}]
    if t is not None and b["source"] == "arrete" and not t["vide"] and abs(b["resultat"] - t["resultat"]) >= 1:
        out.append({"libelle": "Résultat du bilan arrêté et résultat calculé dans l'appli", "ok": False,
                    "texte": f"{_fr(b['resultat'])} / {_fr(t['resultat'])}"})
    dispo = soldes.disponibilites(dossier, annee)
    if dispo is not None:
        n = len(dispo["controles"])
        ok = n > 0 and not dispo["incomplet"] and not dispo["ecarts"]
        out.append({"libelle": f"Soldes bancaires au 31/12 ({n} compte{'s' if n > 1 else ''})", "ok": ok,
                    "texte": "sans écart" if ok else ("aucun compte" if not n else "à vérifier")})
    nb_immos = len(b["immo"]["registre"])
    out.append({"libelle": "Registre des immobilisations", "ok": nb_immos > 0, "texte": f"{nb_immos} immobilisation(s)"})
    from . import immos_en_cours

    if b["immo"].get("en_cours"):
        reste = len(immos_en_cours.a_decider(dossier, annee))
        out.append({"libelle": f"Immobilisations en cours au 31/12 ({_fr(b['immo']['en_cours'])})", "ok": reste == 0,
                    "texte": "décision prise" if not reste else f"{reste} acompte{'s' if reste > 1 else ''} à solder ou garder"})
    anciens = immos_en_cours.anciens(dossier)
    if anciens:
        out.append({"libelle": "Acomptes sur immobilisations de plus de 12 mois", "ok": False,
                    "texte": f"{len(anciens)} sans facture définitive"})
    manque = manque or incomplet(dossier, annee)
    n = manque["nb_lignes"]
    out.append({"libelle": f"Lignes du relevé de banque {annee} à saisir", "ok": n == 0,
                "texte": "aucune" if not n else f"{n} à saisir", "url": manque["lignes"][0]["url"] if n else ""})
    nb = manque["nb_factures"]
    out.append({"libelle": "Factures à classer", "ok": nb == 0, "texte": "aucune" if not nb else f"{nb} à classer",
                "url": manque["url_factures"] if nb else ""})
    premiere = _premiere_annee(dossier)
    out.append({"libelle": "Bilan d'ouverture", "ok": premiere is not None,
                "texte": f"au 31/12/{premiere - 1}" if premiere else "à saisir"})
    if b["source"] == "calcule" and b["mouvement_associes"]:
        out.append({"libelle": ("Compte de l'exploitant" if est_lmnp(dossier) else "Comptes courants d'associés") + " calculé par différence",
                    "ok": None, "texte": f"apports − retraits de l'année : {_fr(b['mouvement_associes'])}"})
    return out


def alerte_capitaux(dossier, b):
    """Capitaux propres inférieurs à la moitié du capital social (SARL, art. L. 223-42 du Code de commerce)."""
    if not est_sarl(dossier) or b["capital_social"] <= 0:
        return None
    if b["capitaux_propres"] < b["capital_social"] / 2:
        return {"capitaux": b["capitaux_propres"], "seuil": b["capital_social"] / 2, "capital": b["capital_social"]}
    return None


def calculer(dossier, annee):
    cache = {}
    b = bilan(dossier, annee, cache)
    b1 = bilan(dossier, annee - 1, cache)
    res = b["resultat_calcule"] or resultat(dossier, annee)
    res1 = b1["resultat_calcule"] or resultat(dossier, annee - 1)
    t, t1 = res["total"], res1["total"]
    if b["source"] == "arrete" and t["vide"]:  # bilan du comptable sans compte de résultat dans l'appli
        t = {**t, "resultat": b["resultat"]}
    f = fiscalite(dossier, annee, t)
    resultat_affecte = b["resultat"] if b["source"] == "arrete" else t["resultat"]
    manque = incomplet(dossier, annee)
    return {"incomplet": manque, "resultat_affecte": resultat_affecte, "dossier": dossier, "annee": annee, "bilan": b, "bilan_n1": b1, "res": res, "t": t, "t1": t1, "fisc": f,
            "cases_2042": cases_2042(dossier, f), "liasse": liasse(dossier, annee, b, t, f),
            "affectation": affectation(dossier, annee, resultat_affecte, b),
            "alerte_capitaux": alerte_capitaux(dossier, b), "controles": controles(dossier, annee, b, res["total"], manque)}
