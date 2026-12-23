"""Ma comptabilité › dossier d'une société › TVA : déclarations de l'année (CA3 ou CA12), lignes à recopier sur
impots.gouv.fr, détail des montants et suivi (déposée le, remboursement demandé, acomptes)."""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse

from .. import dossiers, droits, tva
from ..declarations import annee_fiscale
from ..models import DeclarationTVA, PieceComptable
from .compta import _annees

ZERO = Decimal("0.00")


def _montant(texte):
    try:
        m = Decimal((texte or "0").replace(" ", "").replace("\u202f", "").replace("€", "").replace(",", ".") or "0")
    except InvalidOperation:
        return None
    return m.quantize(Decimal("0.01")) if m >= 0 else None


def lignes_a_recopier(proprietaire, d):
    """[(ligne du formulaire, libellé, montant, en gras)] dans l'ordre du formulaire (montants arrondis à l'euro sur la
    déclaration). CA3 : numéros du 3310-CA3-SD ; CA12 : libellés du 3517-S-SD, numéro seulement quand il est sûr."""
    if proprietaire.tva_regime == "simplifie":
        lignes = [("", f"Opérations imposables à {x['taux']:g} % : base hors taxe / taxe due",
                   (x["base"], x["taxe"]), False) for x in d["par_taux"]]
        if d["exonere"]:
            lignes.append(("", "Opérations non imposables (loyers exonérés)", d["exonere"], False))
        lignes += [("", "Total de la TVA brute due", d["brute"], True),
                   ("20", "TVA déductible sur autres biens et services", d["abs"], False),
                   ("23", "TVA déductible sur immobilisations", d["immos"], False),
                   ("24", "Report du crédit de TVA de l'année d'avant", d["credit_reporte"], False),
                   ("", "Total de la TVA déductible", d["deductible"], True)]
        if d["credit"]:
            lignes.append(("", "Crédit de TVA de l'année", d["credit"], True))
        else:
            lignes += [("", "TVA due de l'année", d["due"], True), ("30", "Acomptes payés (juillet et décembre)", d["acomptes"], False)]
            lignes.append(("", "Solde à payer" if d["solde_a_payer"] else "Excédent d'acomptes (à imputer ou rembourser)",
                           d["solde_a_payer"] or d["excedent_acomptes"], True))
        return lignes
    lignes = [("A1", "Ventes, prestations de services (loyers soumis à la TVA, hors taxe)", d["base_imposable"], False)]
    if d["exonere"]:
        lignes.append(("E2", "Autres opérations non imposables (loyers exonérés)", d["exonere"], False))
    lignes += [(x["ligne"], f"Taux {x['taux']:g} % : base hors taxe / taxe due", (x["base"], x["taxe"]), False) for x in d["par_taux"]]
    lignes += [("16", "Total de la TVA brute due", d["brute"], True),
               ("19", "Biens constituant des immobilisations", d["immos"], False),
               ("20", "Autres biens et services", d["abs"], False),
               ("22", "Report du crédit apparaissant ligne 27 de la précédente déclaration", d["credit_reporte"], False),
               ("23", "Total TVA déductible", d["deductible"], True)]
    if d["credit"]:
        lignes += [("25", "Crédit de TVA (ligne 23 − ligne 16)", d["credit"], True),
                   ("26", "Remboursement demandé", d["rembourse"], False),
                   ("27", "Crédit à reporter (sur la ligne 22 de la déclaration suivante)", d["a_reporter"], True)]
    else:
        lignes += [("28", "TVA nette due (ligne 16 − ligne 23)", d["due"], True), ("32", "Total à payer", d["due"], True)]
    return lignes


def _factures_sans_tva(proprietaire, debut, fin):
    """Factures de la période sans TVA renseignée : à vérifier (facture d'un fournisseur sans TVA, ou champ oublié)."""
    from django.db.models import Q

    return (PieceComptable.objects.filter(bien__in=tva._biens(proprietaire), preremplie=False, montant_tva=None)
            .exclude(montant=None).exclude(rubrique="").exclude(rubrique__in=PieceComptable.PRODUITS)
            .exclude(rubrique__in=("pret", "interets_pret", "assurance_pret", "taxe_fonciere", "impots_taxes", "frais_bancaires",
                                   "interets_debit", "pno", "copro"))
            .filter(Q(date_paiement__gte=debut, date_paiement__lte=fin) | Q(date_paiement__isnull=True, date__gte=debut, date__lte=fin))
            .select_related("bien").order_by("date"))


@staff_member_required
def tva_dossier(request, code):
    dossier = dossiers.trouver(code)
    if dossier is None or dossier["formulaire"] != "societe":
        raise Http404
    p = dossier["proprietaire"]
    annee = annee_fiscale(request)
    ici = reverse("tva_dossier", args=[code]) + f"?annee={annee}"
    peut_modifier = droits.niveau(request.user, "compta") == droits.MODIFICATION
    c = {"d": {**dossier, **dossiers.resume_liens(dossier, annee)}, "annee": annee, "annees": _annees(), "p": p,
         "onglets": dossiers.onglets(dossier, "tva", annee), "libelle_regime": dossier["titre"], "peut_modifier": peut_modifier,
         "ici": ici, "fiche_proprietaire": reverse("admin:patrimoine_proprietaire_change", args=[p.pk]) + f"?next={ici}",
         "title": f"TVA · {dossier['titre']}", "assujetti": tva.assujetti(p)}
    if not c["assujetti"]:
        return render(request, "patrimoine/tva.html", {**admin.site.each_context(request), **c})

    decl = tva.declarations_de(p, annee)
    if request.method == "POST":
        if not peut_modifier:
            raise Http404
        choisie = next((d for d in decl if f"{d['periode_debut']:%Y-%m-%d}" == request.POST.get("periode")), None)
        rembourse, acomptes = _montant(request.POST.get("remboursement")), _montant(request.POST.get("acomptes"))
        if choisie is None or rembourse is None or acomptes is None:
            messages.error(request, "Déclaration non enregistrée : montant illisible (ex. 760,00).")
        else:
            try:
                deposee = date.fromisoformat(request.POST.get("deposee_le") or "")
            except ValueError:
                deposee = None
            DeclarationTVA.objects.update_or_create(
                proprietaire=p, debut=choisie["periode_debut"], fin=choisie["fin"],
                defaults={"deposee_le": deposee, "remboursement": min(rembourse, choisie["credit"]), "acomptes": acomptes,
                          "notes": request.POST.get("notes", "").strip()})
            messages.success(request, f"Déclaration de TVA {choisie['libelle']} enregistrée.")
        return redirect(ici + f"&periode={request.POST.get('periode', '')}")

    aujourdhui = date.today()
    for d in decl:
        d["cle"] = f"{d['periode_debut']:%Y-%m-%d}"
        d["en_cours"] = d["fin"] >= aujourdhui
        d["en_retard"] = not d["en_cours"] and not (d["faite"] and d["faite"].deposee_le) and aujourdhui > d["echeance"]
        d["deductible_periode"] = d["immos"] + d["abs"]
        d["paye"] = -sum((l.montant for l in d["paiements"] if l.montant < 0), ZERO)
    choisie = next((d for d in decl if d["cle"] == request.GET.get("periode")), None)
    if choisie is None:  # dernière période terminée, sinon la première
        finies = [d for d in decl if not d["en_cours"]]
        choisie = finies[-1] if finies else (decl[0] if decl else None)
    if choisie:
        choisie["lignes"] = [{"num": n, "lib": l, "base": m[0] if isinstance(m, tuple) else None,
                              "m": m[1] if isinstance(m, tuple) else m, "gras": g} for n, l, m, g in lignes_a_recopier(p, choisie)]
        choisie["sans_tva"] = list(_factures_sans_tva(p, choisie["debut"], choisie["fin"]))
        choisie["lien_releve"] = reverse("releve_banque")
    collectee = sum((d["brute"] for d in decl), ZERO)
    deductible = sum((d["immos"] + d["abs"] for d in decl), ZERO)
    paye = sum((d["paye"] for d in decl), ZERO)
    due_annee = sum((d["due"] for d in decl), ZERO)
    from .. import plaquette

    b = plaquette.bilan(dossier, annee)
    dette = sum((x["montant"] for x in b["postes"]["dettes"] if tva.est_ligne_tva(x["libelle"])), ZERO)
    credit = sum((x["montant"] for x in b["postes"]["autre_actif"] if tva.est_ligne_tva(x["libelle"])), ZERO)
    alertes = []
    if p.tva_regime == "trimestriel" and due_annee > tva.SEUIL_TRIMESTRIEL:
        alertes.append(f"TVA due sur {annee} : {due_annee:.2f} €, au-dessus de 4 000 € : la CA3 trimestrielle n'est plus "
                       "possible, passez en déclaration mensuelle.")
    lots = list(tva._biens(p).values_list("lots__taux_tva", flat=True))
    if lots and not any(lots):
        alertes.append("Aucun lot de la société n'a de TVA sur ses loyers : réglez « TVA sur les loyers » sur la fiche de "
                       "chaque lot loué avec TVA (local professionnel ou commercial avec option : 20 %).")
    acomptes = None
    if p.tva_regime == "simplifie" and decl:
        base = decl[-1]["due"]  # base des acomptes de l'année suivante (TVA due avant imputation des immobilisations)
        base_acomptes = decl[-1]["brute"] - decl[-1]["abs"]
        acomptes = {"base": max(base_acomptes, ZERO), "dispense": max(base_acomptes, ZERO) < tva.SEUIL_ACOMPTES,
                    "juillet": (max(base_acomptes, ZERO) * Decimal("0.55")).quantize(Decimal("0.01")),
                    "decembre": (max(base_acomptes, ZERO) * Decimal("0.40")).quantize(Decimal("0.01")), "annee": annee + 1,
                    "due": base}
    c.update({"decl": decl, "choisie": choisie, "collectee": collectee, "deductible": deductible, "paye": paye,
              "dette": dette, "credit_bilan": credit, "alertes": alertes, "acomptes": acomptes,
              "ca12": p.tva_regime == "simplifie"})
    return render(request, "patrimoine/tva.html", {**admin.site.each_context(request), **c})
