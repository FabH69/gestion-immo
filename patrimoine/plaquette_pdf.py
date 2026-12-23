"""Mise en forme de la plaquette des comptes (PDF) : tableaux, chiffres clés, comparaison avec l'année d'avant."""
from decimal import Decimal

from django.utils import timezone

from . import plaquette as pq

D = Decimal
ZERO = D("0.00")

PARTIES = [("garde", "Page de garde et sommaire"), ("cles", "Chiffres clés et répartition des charges"),
           ("comptes", "Bilan et compte de résultat"), ("n1", "Comparaison avec l'année précédente"),
           ("sig", "Soldes intermédiaires de gestion"), ("par_bien", "Résultat par bien (si plusieurs biens)"),
           ("detail", "Détail des comptes"), ("annexe", "Annexe (immobilisations, emprunts, affectation)"),
           ("fiscalite", "Fiscalité (résultat fiscal, ARD, déficits, cases 2042-C-PRO)"),
           ("efi", "Montants EFI case par case (à décocher pour la banque)")]
PAR_DEFAUT = {p for p, _ in PARTIES if p != "efi"}


def f(v, dec=2):
    if v is None or v == "":
        return ""
    v = D(str(v)).quantize(D("0.01") if dec else D("1"))
    t = f"{abs(v):,.{dec}f}".replace(",", " ").replace(".", ",")
    return ("−" if v < 0 else "") + t


def eur(v, dec=0):
    return f(v, dec) + " €"


def var(n, n1):
    if n is None or n1 is None:
        return ""
    d = D(str(n)) - D(str(n1))
    return (("+" if d > 0 else "") + f(d)) if d else "="


def pct(n, n1):
    if not n1 or n is None:
        return ""
    p = (D(str(n)) - D(str(n1))) / abs(D(str(n1))) * 100
    return ("+" if p > 0 else "") + f(p, 0).replace(" ", "") + " %"


def ligne(libelle, n=None, n1=None, type="detail", pourcent=False):
    return {"libelle": libelle, "n": f(n), "n1": f(n1), "var": var(n, n1) if type != "titre" else "",
            "pct": pct(n, n1) if pourcent and type != "titre" else "", "type": type,
            "cls": "neg" if n is not None and D(str(n)) < 0 else ""}


def carte(libelle, n, n1, bon_si_hausse=True):
    s = ""
    if n1 not in (None, 0) and n is not None:
        s = "up" if (D(str(n)) > D(str(n1))) == bon_si_hausse else "down"
    return {"libelle": libelle, "n": eur(n), "n1": eur(n1) if n1 is not None else "–", "var": pct(n, n1), "sens": s}


def commentaire_propose(calc):
    t, t1, a = calc["t"], calc["t1"], calc["annee"]
    phrases = []
    if t1["ca"]:
        evol = (t["ca"] - t1["ca"]) / t1["ca"] * 100
        phrases.append(f"Loyers de {eur(t['ca'])}, {'en hausse' if evol >= 0 else 'en baisse'} de {abs(evol):.0f} % sur {a - 1}.")
    elif t["ca"]:
        phrases.append(f"Loyers de {eur(t['ca'])} en {a}.")
    if t["ca"]:
        phrases.append(f"L'excédent brut d'exploitation est de {eur(t['ebe'])} ({t['ebe'] / t['ca'] * 100:.0f} % des loyers).")
    if t["resultat"] < 0:
        causes = []
        if t["financieres"]:
            causes.append("des intérêts d'emprunt")
        if t["dotations"]:
            causes.append("des amortissements")
        phrases.append("Le résultat comptable est négatif" + (" à cause " + " et ".join(causes) if causes else "")
                       + f" ; la capacité d'autofinancement est de {eur(t['caf'])}.")
    else:
        phrases.append(f"Le résultat comptable est un bénéfice de {eur(t['resultat'])}.")
    return " ".join(phrases).replace("à cause des", "à cause des").replace("à cause de des", "à cause des")


def _bilan_lignes(calc):
    b, b1 = calc["bilan"], calc["bilan_n1"]
    p, p1 = b["postes"], b1["postes"]
    s = lambda postes, k: sum((x["montant"] for x in postes[k]), ZERO)
    ec, ec1 = b["immo"].get("en_cours") or ZERO, b1["immo"].get("en_cours") or ZERO
    actif = [{"libelle": "Actif immobilisé", "type": "titre"},
             {"libelle": "Immobilisations corporelles (registre)", "brut": f(b["immo"]["brut"] - ec), "amort": f(b["immo"]["amort"]),
              "n": f(b["immo"]["net"] - ec), "n1": f(b1["immo"]["net"] - ec1), "type": "detail"}]
    if ec or ec1:
        actif.append({"libelle": "Immobilisations en cours, avances et acomptes", "brut": f(ec), "amort": "", "n": f(ec), "n1": f(ec1),
                      "type": "detail"})
    if s(p, "financieres") or s(p1, "financieres"):
        actif.append({"libelle": "Immobilisations financières (dépôts versés)", "brut": f(s(p, "financieres")), "amort": "",
                      "n": f(s(p, "financieres")), "n1": f(s(p1, "financieres")), "type": "detail"})
    actif.append({"libelle": "Total actif immobilisé", "brut": f(b["immo"]["brut"] + s(p, "financieres")), "amort": f(b["immo"]["amort"]),
                  "n": f(b["immo"]["net"] + s(p, "financieres")), "n1": f(b1["immo"]["net"] + s(p1, "financieres")), "type": "sous-total"})
    actif.append({"libelle": "Actif circulant", "type": "titre"})
    for k, lib in (("creances", "Loyers et créances à recevoir"), ("autre_actif", "Autres créances"), ("tresorerie", "Disponibilités")):
        if s(p, k) or s(p1, k):
            actif.append({"libelle": lib, "brut": f(s(p, k)), "amort": "", "n": f(s(p, k)), "n1": f(s(p1, k)), "type": "detail"})
    actif.append({"libelle": "Total actif circulant", "brut": f(b["actif_circulant"]), "amort": "", "n": f(b["actif_circulant"]),
                  "n1": f(b1["actif_circulant"]), "type": "sous-total"})
    actif.append({"libelle": "Total de l'actif", "brut": f(b["immo"]["brut"] + s(p, "financieres") + b["actif_circulant"]),
                  "amort": f(b["immo"]["amort"]), "n": f(b["total_actif"]), "n1": f(b1["total_actif"]), "type": "total"})
    lmnp = pq.est_lmnp(calc["dossier"])
    passif = [ligne("Capitaux propres", type="titre")]
    genres = [("capital", "Capital social"), ("reserve_legale", "Réserve légale"), ("reserves", "Autres réserves"),
              ("report", "Report à nouveau"), ("resultat", "Résultat de l'exercice")]
    cap = lambda postes, g: sum((x["montant"] for x in postes["capitaux"] if x["genre"] == g), ZERO)
    if lmnp:
        passif.append(ligne("Compte de l'exploitant", s(p, "associes") + cap(p, "capital"), s(p1, "associes") + cap(p1, "capital")))
        genres = genres[1:]
    for g, lib in genres:
        if cap(p, g) or cap(p1, g):
            passif.append(ligne(lib, cap(p, g), cap(p1, g)))
    passif.append(ligne("Total capitaux propres", b["capitaux_propres"], b1["capitaux_propres"], "sous-total"))
    passif.append(ligne("Dettes", type="titre"))
    for k, lib in (("emprunts", "Emprunts (capital restant dû)"), ("depots", "Dépôts de garantie reçus"),
                   ("associes", "Comptes courants d'associés"), ("dettes", "Fournisseurs et autres dettes")):
        if lmnp and k == "associes":
            continue
        if s(p, k) or s(p1, k):
            passif.append(ligne(lib, s(p, k), s(p1, k)))
    passif.append(ligne("Total dettes", b["dettes"], b1["dettes"], "sous-total"))
    passif.append(ligne("Total du passif", b["total_passif"], b1["total_passif"], "total"))
    return actif, passif


def _resultat_lignes(t, t1):
    autres = [ligne("Autres produits (remboursements d'assurance, AirCover)", t["autres_produits"], t1["autres_produits"], "detail", True)] \
        if t["autres_produits"] or t1["autres_produits"] else []
    fin = [ligne("Produits financiers (intérêts reçus)", t["produits_financiers"], t1["produits_financiers"], "detail", True)] \
        if t["produits_financiers"] or t1["produits_financiers"] else []
    return [ligne("Produits d'exploitation", type="titre"), ligne("Loyers (chiffre d'affaires)", t["ca"], t1["ca"], "detail", True)] + autres + [
            ligne("Total produits d'exploitation", t["produits_exploitation"], t1["produits_exploitation"], "sous-total", True),
            ligne("Charges d'exploitation", type="titre"),
            ligne("Achats (énergie, eau, consommables)", t["achats"], t1["achats"], "detail", True),
            ligne("Services extérieurs", t["externes"], t1["externes"], "detail", True),
            ligne("Impôts et taxes", t["impots"], t1["impots"], "detail", True),
            ligne("Dotations aux amortissements", t["dotations"], t1["dotations"], "detail", True),
            ligne("Total charges d'exploitation", t["charges_exploitation"], t1["charges_exploitation"], "sous-total", True),
            ligne("Résultat d'exploitation", t["exploitation"], t1["exploitation"], "sous-total", True),
            ] + fin + [ligne("Charges financières (intérêts et frais d'emprunt)", t["financieres"], t1["financieres"], "detail", True),
            ligne("Résultat financier", t["resultat_financier"], t1["resultat_financier"], "sous-total", True),
            ligne("Résultat de l'exercice", t["resultat"], t1["resultat"], "resultat", True)]


def _sig(t, t1):
    def sl(lib, k, typ="detail", signe=1):
        r = ligne(lib, signe * t[k], signe * t1[k], typ)
        r["pct"] = (f(signe * t[k] / t["ca"] * 100, 1) + " %") if t["ca"] else ""
        return r
    return [sl("Chiffre d'affaires (production de l'exercice)", "ca", "sous-total"),
            {**sl("− Consommations en provenance des tiers", "achats", "detail", -1),
             "n": f(-(t["achats"] + t["externes"])), "n1": f(-(t1["achats"] + t1["externes"])),
             "var": var(-(t["achats"] + t["externes"]), -(t1["achats"] + t1["externes"])),
             "pct": (f(-(t["achats"] + t["externes"]) / t["ca"] * 100, 1) + " %") if t["ca"] else ""},
            sl("Valeur ajoutée", "valeur_ajoutee", "sous-total"), sl("− Impôts et taxes", "impots", "detail", -1),
            sl("Excédent brut d'exploitation (EBE)", "ebe", "sous-total"), sl("− Dotations aux amortissements", "dotations", "detail", -1),
            *([sl("+ Autres produits (assurance, AirCover)", "autres_produits")] if t["autres_produits"] or t1["autres_produits"] else []),
            sl("Résultat d'exploitation", "exploitation", "sous-total"),
            *([sl("+ Produits financiers", "produits_financiers")] if t["produits_financiers"] or t1["produits_financiers"] else []),
            sl("− Charges financières", "financieres", "detail", -1),
            sl("Résultat courant avant impôts", "resultat", "sous-total"), sl("Résultat de l'exercice", "resultat", "resultat")]


def contexte(calc, parties=None, commentaire=None):
    parties = PAR_DEFAUT if parties is None else set(parties)
    d, a = calc["dossier"], calc["annee"]
    t, t1, b, fisc = calc["t"], calc["t1"], calc["bilan"], calc["fisc"]
    p = d.get("proprietaire")
    lmnp = pq.est_lmnp(d)
    biens = [x["bien"] for x in calc["res"]["biens"]]
    if lmnp:
        nom = "LMNP – location meublée non professionnelle"
        identite = [("Activité", "Location meublée non professionnelle (LMNP)"), ("Régime", "BIC réel simplifié – déclaration 2031 / 2033")]
        siret = next((bi.proprietaire.siret for bi in biens if bi.proprietaire.siret), "")
    else:
        nom = p.nom
        identite = [("Forme", p.get_type_display() + (" – à l'impôt sur le revenu" if fisc["ir"] else " – à l'impôt sur les sociétés")),
                    ("Régime", "BIC réel simplifié – déclaration 2031 / 2033" if fisc["ir"] else "Impôt sur les sociétés – 2065 / 2033")]
        siret = p.siret
        if p.representant:
            identite.append(("Gérance", p.representant))
        adresse = " ".join(x for x in (p.adresse, p.code_postal, p.ville) if x)
        if adresse:
            identite.append(("Siège", adresse))
        if p.associes.exists():
            identite.append(("Associés", ", ".join(x.nom for x in p.associes.all())))
    if siret:
        identite.append(("SIRET", siret))
    identite.append(("Biens", " · ".join(bi.nom for bi in biens) or "–"))
    e = {"nom": nom, "annee": a, "annee_n1": a - 1, "debut": f"01/01/{a}", "fin": f"31/12/{a}", "fin_n1": f"31/12/{a - 1}", "duree": 12,
         "identite": identite, "note_n1": "" if not t1["vide"] or calc["bilan_n1"]["source"] != "vide" else "pas de données dans l'appli"}
    c = {"e": e, "parties": parties, "appli": "l'appli de gestion locative", "edite_le": timezone.localdate().strftime("%d/%m/%Y"),
         "lmnp": lmnp}
    res_n = calc.get("resultat_affecte", t["resultat"])
    c["garde_cles"] = [("Chiffre d'affaires", eur(t["ca"])), ("Résultat comptable", eur(res_n)), ("Total du bilan", eur(b["total_actif"]))]
    emp, emp1 = (sum((x["montant"] for x in bb["postes"]["emprunts"]), ZERO) for bb in (b, calc["bilan_n1"]))
    tre, tre1 = (sum((x["montant"] for x in bb["postes"]["tresorerie"]), ZERO) for bb in (b, calc["bilan_n1"]))
    c["cles"] = [carte("Loyers encaissés (chiffre d'affaires)", t["ca"], t1["ca"]), carte("Excédent brut d'exploitation", t["ebe"], t1["ebe"]),
                 carte("Résultat comptable", res_n, calc["bilan_n1"]["resultat"] if calc["bilan_n1"]["source"] == "arrete" else t1["resultat"]), carte("Capacité d'autofinancement", t["caf"], t1["caf"]),
                 carte("Emprunts restant dus", emp, emp1, False), carte("Valeur nette des biens", b["immo"]["net"], calc["bilan_n1"]["immo"]["net"]),
                 carte("Amortissements de l'année", t["dotations"], t1["dotations"]), carte("Intérêts et frais d'emprunt", t["financieres"], t1["financieres"], False),
                 carte("Trésorerie au 31/12", tre, tre1)]
    postes = [(x["libelle"], x["montant"]) for x in t["detail"] if x["montant"] > 0]
    if t["dotations"]:
        postes.append(("Amortissements", t["dotations"]))
    tot = sum((m for _, m in postes), ZERO)
    mx = max((m for _, m in postes), default=ZERO)
    c["repartition"] = [{"libelle": l, "montant": f(m), "pct": f(m / tot * 100, 0).replace(" ", ""),
                         "largeur": f(m / mx * 70, 1).replace(",", ".")} for l, m in sorted(postes, key=lambda x: -x[1])] if tot else []
    c["commentaire"] = commentaire if commentaire is not None else commentaire_propose(calc)
    c["actif"], c["passif"] = _bilan_lignes(calc)
    c["total_bilan"] = eur(b["total_actif"], 2)
    c["ecart_bilan"] = eur(b["ecart"], 2) if abs(b["ecart"]) >= 1 else None
    c["source_bilan"] = {"arrete": "bilan d'ouverture de l'année suivante (bilan arrêté)", "calcule": "calculé à partir du bilan précédent",
                         "vide": "sans bilan d'ouverture"}[b["source"]]
    c["resultat"] = _resultat_lignes(t, t1)
    c["sig"] = _sig(t, t1)
    c["caf"] = {"n": eur(t["caf"], 2), "n1": eur(t1["caf"], 2), "note": ""}
    # par bien
    if len(calc["res"]["biens"]) > 1:
        bs = calc["res"]["biens"]
        reg = b["immo"]["registre"]
        def col(fn):
            vals = [fn(x) for x in bs]
            return [f(v) for v in vals] + [f(sum(vals, ZERO))]
        lignes = [{"libelle": "Loyers encaissés", "valeurs": col(lambda x: x["ca"]), "type": "sous-total"}]
        for k, (lib, _) in pq.POSTES.items():
            lignes.append({"libelle": lib.split(" (")[0], "valeurs": col(lambda x, k=k: -x[k]), "type": "detail"})
        lignes.append({"libelle": "Amortissements", "valeurs": col(lambda x: -x["dotations"]), "type": "detail"})
        lignes.append({"libelle": "Résultat comptable", "valeurs": col(lambda x: x["resultat"]), "type": "resultat"})
        lignes.append({"libelle": "Capacité d'autofinancement", "valeurs": col(lambda x: x["caf"]), "type": "sous-total"})
        prix = {x["bien"].pk: sum((l["valeur"] for l in reg if l["immo"].bien_id == x["bien"].pk), ZERO) for x in bs}
        vnc = {x["bien"].pk: sum((l["vnc"] for l in reg if l["immo"].bien_id == x["bien"].pk), ZERO) for x in bs}
        tp = sum(prix.values(), ZERO)
        renta = [{"libelle": "Prix d'acquisition (registre)", "valeurs": col(lambda x: prix[x["bien"].pk]), "type": "detail"},
                 {"libelle": "Valeur nette au 31/12", "valeurs": col(lambda x: vnc[x["bien"].pk]), "type": "detail"},
                 {"libelle": "Rendement brut (loyers / prix d'acquisition)",
                  "valeurs": [(f(x["ca"] / prix[x["bien"].pk] * 100, 1) + " %") if prix[x["bien"].pk] else "–" for x in bs]
                  + [(f(t["ca"] / tp * 100, 1) + " %") if tp else "–"], "type": "sous-total"}]
        c["par_bien"] = {"biens": [x["bien"].nom for x in bs], "lignes": lignes, "renta": renta}
    else:
        c["par_bien"] = None
    # détail
    det = [ligne("Actif", type="titre")]
    for l in b["immo"]["registre"]:
        det.append(ligne(f"{l['immo'].designation} ({l['immo'].bien.nom})", l["vnc"], None, "compte"))
    if b["immo"].get("en_cours"):
        from . import immos_en_cours

        for g in immos_en_cours.chantiers(immos_en_cours.en_cours_au_31_12(calc["dossier"], calc["annee"])):
            det.append(ligne(f"Immobilisation en cours : {g['nom']} ({g['bien'].nom})", g["total"], None, "compte"))
    for k in ("financieres", "creances", "autre_actif", "tresorerie"):
        det += [ligne(x["libelle"], x["montant"], None, "compte") for x in b["postes"][k]]
    det.append(ligne("Total actif", b["total_actif"], calc["bilan_n1"]["total_actif"], "total"))
    det.append(ligne("Passif", type="titre"))
    for k in ("capitaux", "associes", "emprunts", "depots", "dettes"):
        det += [ligne(x["libelle"], x["montant"], None, "compte") for x in b["postes"][k]]
    det.append(ligne("Total passif", b["total_passif"], calc["bilan_n1"]["total_passif"], "total"))
    c["detail_bilan"] = det
    d1 = {x["code"]: x["montant"] for x in t1["detail"]}
    p1 = {x["code"]: x["montant"] for x in t1.get("produits_detail", [])}
    pn = {x["code"]: x for x in t.get("produits_detail", [])}
    dr = [ligne("Produits", type="titre"), ligne("Loyers encaissés", t["ca"], t1["ca"], "compte")]
    dr += [ligne(lib, t[k], p1.get(k, ZERO), "compte") for k, (lib, _) in pq.PRODUITS.items() if k in pn or k in p1]
    dr.append(ligne("Charges", type="titre"))
    codes = [x["code"] for x in t["detail"]] + [c_ for c_ in d1 if c_ not in {x["code"] for x in t["detail"]}]
    lib = {x["code"]: x["libelle"] for x in t["detail"] + t1["detail"]}
    dn = {x["code"]: x["montant"] for x in t["detail"]}
    dr += [ligne(lib[k], dn.get(k, ZERO), d1.get(k, ZERO), "compte") for k in codes]
    dr += [ligne("Dotations aux amortissements", t["dotations"], t1["dotations"], "compte"),
           ligne("Total charges", t["charges"], t1["charges"], "sous-total"), ligne("Résultat de l'exercice", t["resultat"], t1["resultat"], "resultat")]
    c["detail_resultat"] = dr
    # annexe
    c["regles"] = ["Les comptes sont établis selon le plan comptable général, en coûts historiques, à partir de la comptabilité tenue dans l'appli.",
                   "Les loyers sont comptés au mois de la location ; les charges à la date de la facture (ou de la prestation). Ce qui reste "
                   "à recevoir ou à payer au 31/12 figure en créances et en dettes.",
                   "Les biens sont décomposés par composants. Le terrain n'est pas amorti. Les amortissements sont linéaires, au prorata temporis "
                   "(année de 360 jours) à partir de la mise en service.",
                   "Les intérêts d'emprunt, y compris ceux d'un différé ajoutés au capital, sont des charges financières de l'année où ils "
                   "courent ; l'assurance emprunteur est une charge externe."]
    if t.get("ajustements"):
        c["regles"].append("Écritures d'ajustement passées pour caler l'exercice sur les comptes du comptable (pièces absentes de "
                           "l'appli) : " + " ; ".join(f"{a['libelle']} {a['montant']:+.2f} €".replace(".", ",") for a in t["ajustements"]) + ".")
    if not fisc["ir"]:
        c["regles"][0] += " La société est soumise à l'impôt sur les sociétés."
    elif not lmnp:
        c["regles"][0] += " La société a opté pour l'impôt sur le revenu : son résultat est imposé chez les associés."
    durees = {}
    for l in b["immo"]["registre"]:
        i = l["immo"]
        durees.setdefault(i.get_categorie_display(), set()).add(i.duree)
    c["durees"] = [(k, " / ".join(("non amorti" if x == 0 else f"{x} ans") for x in sorted(v)),
                    " / ".join((f(D(100) / x, 2) + " %") for x in sorted(v) if x)) for k, v in durees.items()]
    immos, bien_prec = [], None
    for l in sorted(b["immo"]["registre"], key=lambda l: (l["immo"].bien.nom, l["immo"].mise_en_service)):
        i = l["immo"]
        if i.bien.nom != bien_prec:
            immos.append({"libelle": i.bien.nom, "type": "titre"})
            bien_prec = i.bien.nom
        immos.append({"libelle": i.designation, "date": i.mise_en_service.strftime("%d/%m/%Y"), "duree": f"{i.duree} ans" if i.duree else "–",
                      "brut": f(l["valeur"]), "debut": f(l["anterieurs"]), "dot": f(l["dotation"]),
                      "fin": f(l["anterieurs"] + l["dotation"]), "vnc": f(l["vnc"]), "type": "detail"})
    reg = b["immo"]["registre"]
    immos.append({"libelle": "Total", "date": "", "duree": "", "brut": f(sum((l["valeur"] for l in reg), ZERO)),
                  "debut": f(sum((l["anterieurs"] for l in reg), ZERO)), "dot": f(sum((l["dotation"] for l in reg), ZERO)),
                  "fin": f(sum((l["anterieurs"] + l["dotation"] for l in reg), ZERO)), "vnc": f(sum((l["vnc"] for l in reg), ZERO)), "type": "total"})
    c["immos"] = immos
    fin_n1 = {x["libelle"]: x["montant"] for x in calc["bilan_n1"]["postes"]["emprunts"]}
    c["emprunts"] = [{"libelle": x["libelle"], "debut": f(fin_n1.get(x["libelle"])), "fin": f(x["montant"]), "interets": "", "type": "detail"}
                     for x in b["postes"]["emprunts"]]
    c["emprunts"].append({"libelle": "Total", "debut": f(emp1), "fin": f(emp), "interets": f(t["financieres"]), "type": "total"})
    aff = calc["affectation"]
    c["aff"] = _affectation(calc, aff)
    # fiscalité
    c["fiscal"] = [ligne("Résultat comptable", t["resultat"], None, "sous-total"), ligne("+ Amortissements comptabilisés", fisc["dotations"], None),
                   ligne("− Amortissements déductibles" + (" (plafond art. 39 C)" if fisc["ir"] else ""), -fisc["deduit"], None),
                   ligne("Résultat fiscal" + (" : bénéfice" if fisc["fiscal"] >= 0 else " : déficit"), fisc["fiscal"], None, "resultat")]
    c["ard"] = [ligne(f"ARD au 01/01/{a}", fisc["ard_debut"], None), ligne(f"+ Amortissements non déduits en {a}", fisc["ard_crees"], None),
                ligne(f"− ARD utilisés en {a}", -fisc["ard_utilises"], None), ligne(f"ARD à reporter au 31/12/{a}", fisc["ard_fin"], None, "total")] if fisc["ir"] else []
    c["deficits"] = [{"origine": f"Déficit {x['origine']}", "montant": f(x["montant"], 0), "limite": x["limite"], "type": "detail"} for x in fisc["deficits"]]
    c["associes"] = [{"nom": x["nom"], "pct": f"{x['parts'] or 0} %", "part": f(x["part"], 0)} for x in fisc["associes"]]
    c["cases_2042"] = calc["cases_2042"]
    deduits = sum((l["anterieurs"] + l["dotation"] for l in reg), ZERO) - fisc["ard_fin"]
    c["pv"] = [ligne("Amortissements comptabilisés depuis le début", sum((l["anterieurs"] + l["dotation"] for l in reg), ZERO), None),
               ligne("− ARD encore en report", -fisc["ard_fin"], None),
               ligne("Amortissements réellement déduits (réduisent le prix d'acquisition en cas de vente)", deduits, None, "total")] if fisc["ir"] else []
    c["liasse"] = calc["liasse"]
    c["fisc"] = fisc
    return c


def _affectation(calc, aff):
    d, a, b = calc["dossier"], calc["annee"], calc["bilan"]
    res = calc["t"]["resultat"] if b["source"] != "arrete" else b["resultat"]
    if pq.est_lmnp(d):
        exp = sum((x["montant"] for x in b["postes"]["associes"]), ZERO) + sum((x["montant"] for x in b["postes"]["capitaux"] if x["genre"] == "capital"), ZERO)
        return {"titre": "Entreprise individuelle : pas d'assemblée. Le résultat est viré au compte de l'exploitant au 1er janvier suivant.",
                "lignes": [{"libelle": "Compte de l'exploitant", "avant": f(exp), "aff": f(aff["exploitant"]), "apres": f(exp + aff["exploitant"]), "type": "detail"},
                           {"libelle": "Résultat de l'exercice", "avant": f(res), "aff": f(-res), "apres": f(0), "type": "detail"},
                           {"libelle": "Total capitaux propres", "avant": f(b["capitaux_propres"]), "aff": "", "apres": f(b["capitaux_propres"]), "type": "total"}],
                "notes": ["Affectation " + ("validée." if aff["validee"] else "proposée : elle sera passée au 01/01/" + str(a + 1) + ".")]}
    cap = lambda g: sum((x["montant"] for x in b["postes"]["capitaux"] if x["genre"] == g), ZERO)
    lignes = [{"libelle": lib, "avant": f(cap(g)), "aff": f(aff[k]) if k else "", "apres": f(cap(g) + (aff[k] if k else ZERO)), "type": "detail"}
              for g, k, lib in (("capital", None, "Capital social"), ("reserve_legale", "reserve_legale", "Réserve légale"),
                                ("reserves", "reserves", "Autres réserves"), ("report", "report_a_nouveau", "Report à nouveau"))]
    lignes.append({"libelle": "Résultat de l'exercice", "avant": f(res), "aff": f(-res), "apres": f(0), "type": "detail"})
    if aff["distribution"]:
        lignes.append({"libelle": "Distribution aux associés", "avant": "", "aff": f(aff["distribution"]), "apres": "", "type": "detail"})
    lignes.append({"libelle": "Total capitaux propres", "avant": f(b["capitaux_propres"]), "aff": "",
                   "apres": f(b["capitaux_propres"] - aff["distribution"]), "type": "total"})
    notes = ["Affectation " + ("décidée par l'assemblée." if aff["validee"] else "proposée à l'assemblée qui approuve les comptes (au plus tard le 30/06/" + str(a + 1) + ").")]
    if calc["alerte_capitaux"]:
        notes.append("Capitaux propres inférieurs à la moitié du capital social (art. L. 223-42 du Code de commerce) : les associés décident, dans les "
                     "4 mois de l'approbation des comptes, s'il y a lieu à dissolution anticipée ; à défaut, la situation doit être régularisée "
                     "au plus tard à la clôture du deuxième exercice suivant.")
    return {"titre": "", "lignes": lignes, "notes": notes}
