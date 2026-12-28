"""Comptabilité par dossier : un dossier par déclarant et par cerfa (2044 du nom propre, 2072 de chaque SCI, 2031 du LMNP,
récapitulatif de chaque société). L'accueil du menu Comptabilité montre une carte par dossier ; la saisie d'un dossier
ne montre que ses factures et ses biens, avec l'aperçu de sa déclaration recalculé à chaque saisie.

Code d'un dossier : « 2044 », « 2031 », « 2072-<id de la SCI> », « societe-<id de la société> »."""
from decimal import Decimal

from django.db.models import Q, Sum
from django.urls import reverse

from . import compta, declarations
from .models import PieceComptable, biens_du_formulaire
from .memo_page import par_page

ZERO = Decimal("0.00")


def code_de(formulaire, proprietaire):
    return formulaire if proprietaire is None else f"{formulaire}-{proprietaire.pk}"


def tous():
    """Les dossiers, dans l'ordre de l'accueil."""
    return [{"code": code_de(f, p), "formulaire": f, "proprietaire": p, "titre": t, "sous_titre": s, "cerfa": c}
            for f, p, t, s, c in declarations._declarants()]


def trouver(code):
    formulaire, _, pk = (code or "").partition("-")
    if (formulaire in ("2044", "2031") and not pk) or (formulaire in ("2072", "societe") and pk.isdigit()):
        return next((d for d in tous() if d["code"] == code), None)
    return None


def biens(dossier, annee=None):
    qs = biens_du_formulaire(dossier["formulaire"], dossier["proprietaire"].pk if dossier["proprietaire"] else None)
    if annee:
        qs = qs.filter(Q(vendu=False) | Q(date_vente__year__gte=annee))
    return qs.select_related("proprietaire").order_by("nom")


def _de_l_annee(qs, annee):
    return qs.filter(Q(date_paiement__year=annee) | Q(date_paiement__isnull=True, date__year=annee))


def pieces(dossier, annee=None):
    qs = PieceComptable.objects.filter(bien__in=biens(dossier)).select_related("bien")
    if annee and dossier["formulaire"] in ("2031", "societe"):  # engagement : l'année de la facture, pas du paiement
        return qs.filter(Q(date__year=annee) | Q(date__isnull=True, date_paiement__year=annee))
    return _de_l_annee(qs, annee) if annee else qs


def a_saisir(dossier):
    """Factures importées pas encore saisies (à classer), toutes années : une pièce non lue n'a parfois pas de date."""
    return compta.a_codifier().filter(bien__in=biens(dossier))


def apercu(dossier, annee, bien=None):
    """Lignes clés de la déclaration (provisoires) et le résultat : [(libellé, montant, en gras)], résultat.
    bien : seulement ce bien du dossier (la part de ce bien dans la déclaration)."""
    f = dossier["formulaire"]
    if f == "2072":
        from . import annexe2072

        res = annexe2072.annexe([bien] if bien else list(biens(dossier, annee)), annee)["resultat"]
        return [(f"{code} · {libelle}", montant, code == "R5") for code, libelle, _, montant in res], res[-1][3]
    if f == "2044":
        if bien:
            from .annexe2072 import colonne

            v = colonne(bien, annee)["valeurs"]
            toutes = [{"numero": n, "libelle": l, "genre": g, "total": v.get(code, ZERO)} for n, l, code, g in compta.LIGNES_2044]
        else:
            toutes = compta.recap_2044(annee)["lignes"]
        lignes = [l for l in toutes if l["genre"] == "total" or l["numero"] == "250"]
        resultat = lignes[-1]["total"] if lignes else ZERO
        return [(f"{l['numero']} · {l['libelle']}".strip(" ·"), l["total"], l is lignes[-1]) for l in lignes], resultat
    if f == "2031":
        from . import lmnp

        b = lmnp.bilan(annee)
        blocs, t = b["blocs"], b["total"]
        if bien:
            blocs = [x for x in blocs if x["lot"].bien_id == bien.pk]
            t = {k: sum((x[k] for x in blocs), ZERO) for k in ("total_recettes", "total_charges", "resultat", "amortissements",
                                                               "amort_deduit", "resultat_fiscal")}
        lignes = [("Recettes", t["total_recettes"], False), ("Charges", t["total_charges"], False),
                  ("Résultat avant amortissements", t["resultat"], False), ("Amortissements de l'année", t["amortissements"], False)]
        if t.get("report_debut"):
            lignes.append(("Amortissements reportés des années passées", t["report_debut"], False))
        return lignes + [("Amortissements déduits", t["amort_deduit"], False),
                         ("Résultat fiscal", t["resultat_fiscal"], True)], t["resultat_fiscal"]
    from .amortissements import dotations_biens

    recap = compta.recapitulatif("societe", annee, bien)
    lignes = [(g["titre"] or "Autres charges", sum((l["total"] for l in g["lignes"]), ZERO), False) for g in recap["groupes"]
              if g["titre"] != "Immobilisations"]
    total = sum((l[1] for l in lignes), ZERO)
    dot = dotations_biens([bien] if bien else biens(dossier, annee), annee)
    if dot:
        lignes.append(("Dotations aux amortissements", dot, False))
    return lignes + [("Total des charges", total + dot, True)], None


def charges_saisies(qs):
    """Total des factures saisies, avec leur signe ; la régularisation de la ligne 14 (2044 : 230) se retranche,
    comme sur le cerfa, qu'elle soit saisie en positif ou en négatif."""
    saisies = qs.exclude(compta.MANQUE)
    regul = sum((abs(p.montant) for p in saisies.filter(ligne="14")), ZERO)
    return (saisies.exclude(ligne="14").aggregate(s=Sum("montant"))["s"] or ZERO) - regul


def resume(dossier, annee, acces=None):
    """Carte d'un dossier : étapes et statut de la déclaration, factures saisies et à saisir, charges, aperçu."""
    carte = declarations.carte(dossier["formulaire"], dossier["proprietaire"], dossier["titre"], dossier["sous_titre"],
                               dossier["cerfa"], annee, acces)
    de_l_annee = pieces(dossier, annee)
    lignes, resultat = apercu(dossier, annee)
    return {**carte, **dossier, **resume_liens(dossier, annee),
            "nb_a_saisir": a_saisir(dossier).count(), "nb_saisies": de_l_annee.exclude(compta.MANQUE).count(),
            "charges": charges_saisies(de_l_annee),
            "apercu": lignes, "resultat": resultat}


@par_page
def dossier_du_bien(bien_id, liste=None):
    for d in liste if liste is not None else tous():
        if biens(d).filter(pk=bien_id).exists():
            return d
    return None


def libelle_court(dossier):
    """« 2072 · SCI ALFAB », « 2044 · Nom propre », « 2031 · LMNP », « Société · H-INVEST »."""
    f = dossier["formulaire"]
    return f"{'Société' if f == 'societe' else f} · {dossier['titre']}"


def declaration_des_biens():
    """{id du bien: dossier} pour la colonne « Déclaration » de la liste de toutes les factures."""
    res = {}
    for d in tous():
        for pk in biens(d).values_list("pk", flat=True):
            res.setdefault(pk, d)
    return res


def amortissable(dossier):
    """LMNP et sociétés : leurs achats s'amortissent (pas les revenus fonciers, 2044 et 2072)."""
    return dossier["formulaire"] in ("2031", "societe")


def reprise_fec_possible(dossier):
    """Reprise d'un FEC : LMNP et sociétés seulement. Le nom propre (2044) et la SCI à l'IR (2072) ne tiennent pas de
    comptabilité en partie double."""
    return dossier["formulaire"] not in ("2044", "2072")


def onglets(dossier, actif, annee):
    r = resume_liens(dossier, annee)
    liste = [("accueil", "Vue d'ensemble", r["url"]), ("a_traiter", "À traiter", reverse("dossier_a_traiter", args=[dossier["code"]])),
             ("cloture", f"Clôture {annee}", reverse("dossier_cloture", args=[dossier["code"]]) + f"?annee={annee}"),
             ("declaration", "Déclaration", reverse("dossier_declaration", args=[dossier["code"]]) + f"?annee={annee}"),
             ("factures", "Factures", r["lien_factures"]),
             ("a_saisir", "À classer", r["lien_a_saisir"])]  # ajout de factures : Actions rapides et menu Saisie
    if amortissable(dossier):
        liste.append(("immobilisations", "Immobilisations", reverse("immobilisations", args=[dossier["code"]]) + f"?annee={annee}"))
    if reprise_fec_possible(dossier):
        liste.append(("fec", "Reprise FEC", reverse("reprise_fec", args=[dossier["code"]])))
    if dossier["formulaire"] in ("2031", "societe"):  # dossiers qui ont un bilan : reprise par saisie du bilan d'ouverture
        if dossier["formulaire"] == "societe" and getattr(dossier["proprietaire"], "tva_regime", ""):
            liste.append(("tva", "TVA", reverse("tva_dossier", args=[dossier["code"]]) + f"?annee={annee}"))
        liste.append(("fnp", "Factures non parvenues", reverse("factures_non_parvenues", args=[dossier["code"]]) + f"?annee={annee}"))
        liste.append(("ouverture", "Bilan d'ouverture", reverse("bilan_ouverture", args=[dossier["code"]])))
        liste.append(("plaquette", "Plaquette des comptes", reverse("plaquette", args=[dossier["code"]]) + f"?annee={annee}"))
        if dossier["formulaire"] == "2031":
            liste.append(("exploitant", "Compte de l'exploitant", reverse("compte_exploitant", args=[dossier["code"]]) + f"?annee={annee}"))
        liste.append(("export_fec", "Export FEC", reverse("export_fec", args=[dossier["code"]]) + f"?annee={annee}"))
    return [{"code": c, "libelle": l, "url": u, "compte": None, "actif": c == actif} for c, l, u in liste]


def resume_liens(dossier, annee):
    factures = reverse("admin:patrimoine_piececomptable_changelist")
    return {"url": reverse("dossier_compta", args=[dossier["code"]]),
            "lien_factures": f"{factures}?dossier={dossier['code']}&annee={annee}",
            "lien_a_saisir": f"{factures}?dossier={dossier['code']}&a_codifier=oui",
            "lien_import": f"{reverse('admin:patrimoine_piececomptable_import')}?dossier={dossier['code']}"}


def a_faire(annee, genres=None, sorties=None, soldes=None):
    """Tableau de bord, bloc « Comptabilité à faire » : une ligne par dossier qui a quelque chose à faire, avec une pastille
    par sujet (factures à classer, sorties du relevé sans justificatif, et pour une année terminée pas encore déclarée :
    attestations d'emprunt manquantes, soldes au 31/12 à vérifier ; ces deux-là bloquent la clôture, en rouge). Ce qui
    n'appartient à aucun dossier (facture sur un bien sans régime, compte sans dossier) va sur une ligne « Hors dossier ».
    Dossiers avec un point bloquant d'abord, puis les plus chargés. Liste vide quand tout est à jour.
    genres : pastilles choisies dans « Personnaliser l'accueil » (None : toutes).
    sorties / soldes : ceux de controles.pour_accueil() (None : calculés ici)."""
    from django.utils import timezone

    from .a_traiter import _comptes_par_dossier

    if sorties is None or soldes is None:
        from .controles import pour_accueil

        sorties, soldes = pour_accueil()
    voulu = lambda genre: genres is None or genre in genres
    pl = lambda n, mot: f"{n} {mot}{'s' if n > 1 else ''}"
    liste = tous()
    comptes_dossier, biens_dossier = _comptes_par_dossier(liste)
    groupes = {d["code"]: {"titre": d["titre"], "detail": f"{d['sous_titre']} · {d['cerfa']}", "puces": [],
                           "url": reverse("dossier_a_traiter", args=[d["code"]])} for d in liste}
    hors = {"titre": "Hors dossier", "detail": "rattaché à aucun dossier", "puces": [], "url": reverse("a_traiter")}

    def puce(groupe, genre, texte, url, n=1, bloquant=False, retour=False):
        groupe["puces"].append({"genre": genre, "texte": texte, "url": url, "n": n, "bloquant": bloquant, "retour": retour})

    if voulu("factures"):
        for d in liste:
            n = a_saisir(d).count()
            if n:
                puce(groupes[d["code"]], "factures", f"{pl(n, 'facture')} à classer", resume_liens(d, annee)["lien_a_saisir"], n)
    if voulu("hors_dossier"):
        tous_biens = set().union(*biens_dossier.values()) if biens_dossier else set()
        n = compta.a_codifier().exclude(bien_id__in=tous_biens).count()
        if n:
            puce(hors, "hors_dossier", f"{pl(n, 'facture')} sur un bien sans régime", reverse("regimes_fiscaux"), n)
            hors["url"] = reverse("regimes_fiscaux")
    if voulu("attestations") and annee < timezone.localdate().year:
        for d in liste:
            c = declarations.carte(d["formulaire"], d["proprietaire"], d["titre"], d["sous_titre"], d["cerfa"], annee)
            emprunts = next((e for e in c["etapes"] if e["libelle"] == "Emprunts"), None)
            if not c["declaree"] and emprunts and emprunts["etat"] == "ko":
                chiffre = emprunts["texte"].split(" ", 1)[0]
                puce(groupes[d["code"]], "attestations", emprunts["texte"], emprunts["url"],
                     int(chiffre) if chiffre.isdigit() else 1, bloquant=True, retour=True)
    if voulu("justificatifs"):
        from .controles import _url_ligne_releve

        rangees = set()
        for d in liste:
            ids_comptes = {c.pk for c in comptes_dossier.get(d["code"], [])}
            biens = biens_dossier.get(d["code"], set())
            lignes = [l for l in sorties if l.compte_id in ids_comptes and l.piece.bien_id in biens]
            rangees.update(l.pk for l in lignes)
            if lignes:
                url = (reverse("dossier_a_traiter", args=[d["code"]]) if len(lignes) > 1 else _url_ligne_releve(lignes[0]))
                puce(groupes[d["code"]], "justificatifs", f"{pl(len(lignes), 'sortie')} sans justificatif", url, len(lignes))
        reste = [l for l in sorties if l.pk not in rangees]
        if reste:
            puce(hors, "justificatifs", f"{pl(len(reste), 'sortie')} sans justificatif",
                 reverse("controles") + "?ouvrir=releve_justif#releve_justif", len(reste))
    if voulu("soldes"):
        for compte, c, texte in soldes:
            texte = "relevé de décembre à importer" if texte.startswith("dernier solde") else texte
            cibles = [groupes[d["code"]] for d in liste if compte in comptes_dossier.get(d["code"], [])] or [hors]
            for g in cibles:
                puce(g, "soldes", f"{compte.nom} 31/12/{c.annee} : {texte}", reverse("controle_solde", args=[compte.pk, c.annee]),
                     bloquant=True, retour=True)
    lignes = []
    for g in [groupes[d["code"]] for d in liste] + [hors]:
        if not g["puces"]:
            continue
        g["puces"].sort(key=lambda p: not p["bloquant"])  # rouges d'abord, ordre des sujets gardé
        g["bloquant"] = any(p["bloquant"] for p in g["puces"])
        g["total"] = sum(p["n"] for p in g["puces"])
        lignes.append(g)
    lignes.sort(key=lambda g: (g["titre"] == "Hors dossier", not g["bloquant"], -g["total"]))
    return lignes


def reste_a_faire(carte, annee, comptes=None, sans_justificatif=None, aujourdhui=None):
    """Badge d'une carte de Mes dossiers : tout ce qui reste à faire, pas seulement les factures déposées.
    [{"texte", "url", "bloquant"}] : factures à classer, lignes de relevé à classer sur les comptes du dossier, sorties sans
    justificatif sur ses biens, et pour une année terminée pas encore déclarée : attestations d'emprunt manquantes et soldes
    au 31/12 pas vérifiés. Un compte partagé entre deux dossiers compte ses lignes à classer dans les deux.
    comptes : comptes bancaires du dossier, chacun avec a_traiter et controle (None : pas le droit de voir la banque)."""
    from django.utils import timezone

    aujourdhui = aujourdhui or timezone.localdate()
    pl = lambda n, mot: f"{n} {mot}{'s' if n > 1 else ''}"
    items = []
    if carte["nb_a_saisir"]:
        items.append({"texte": f"{pl(carte['nb_a_saisir'], 'facture')} à classer", "url": carte["lien_a_saisir"], "bloquant": False})
    if comptes:
        avec = [c for c in comptes if getattr(c, "a_traiter", 0)]
        n = sum(c.a_traiter for c in avec)
        if n:
            items.append({"texte": f"{pl(n, 'ligne')} de relevé à classer",
                          "url": reverse("releve_banque") + f"?compte={avec[0].pk}", "bloquant": False})
    if sans_justificatif:
        ids = set(biens(carte).values_list("pk", flat=True))
        lignes = [l for l in sans_justificatif if l.piece.bien_id in ids]
        if lignes:
            from .controles import _url_ligne_releve

            items.append({"texte": f"{pl(len(lignes), 'sortie')} sans justificatif", "url": _url_ligne_releve(lignes[0]),
                          "bloquant": False})
    if annee < aujourdhui.year and not carte.get("declaree"):
        emprunts = next((e for e in carte["etapes"] if e["libelle"] == "Emprunts"), None)
        if emprunts and emprunts["etat"] == "ko":
            items.append({"texte": emprunts["texte"], "url": emprunts["url"] + ("&" if "?" in emprunts["url"] else "?") + "next=" + reverse("compta_accueil"), "bloquant": True})
        for c in comptes or []:
            s = getattr(c, "controle", None)
            if s is not None and not s.verrouille and s.etat[0] != "ok":
                texte = f"écart au 31/12 ({s.etat[1][6:]})" if s.etat[0] == "ko" else "solde du 31/12 à vérifier"
                items.append({"texte": f"{c.nom} : {texte}",
                              "url": reverse("controle_solde", args=[c.pk, annee]), "bloquant": True})
    return items


def sorties_sans_justificatif():
    """Sorties du relevé sans fichier joint et pas écartées (« Pas de facture », tracé) : pour les badges des cartes."""
    from .controles import _ignores, _sorties_sans_justificatif

    ignores = _ignores("releve_justif")
    return [l for l in _sorties_sans_justificatif() if f"ligne:{l.pk}" not in ignores]
