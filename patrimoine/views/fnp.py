"""Factures non parvenues (408100) d'un dossier LMNP ou société : saisie à la clôture, vraie facture rattachée ensuite."""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse

from .. import dossiers, droits, fnp
from ..declarations import annee_fiscale
from ..models import ClotureSaisie, FactureNonParvenue, PieceComptable
from .compta import _annees


def _montant(texte):
    try:
        m = Decimal((texte or "").replace(" ", "").replace(" ", "").replace("€", "").replace(",", "."))
    except InvalidOperation:
        return None
    return m.quantize(Decimal("0.01")) if m > 0 else None


def _jour(texte, annee):
    try:
        j = date.fromisoformat(texte or "")
    except ValueError:
        return date(annee, 12, 31)
    return j


@staff_member_required
def factures_non_parvenues(request, code):
    dossier = dossiers.trouver(code)
    if not fnp.concerne(dossier):
        raise Http404
    annee = annee_fiscale(request)
    ici = reverse("factures_non_parvenues", args=[code]) + f"?annee={annee}"
    biens = list(dossiers.biens(dossier, annee))
    cloturee = ClotureSaisie.active_de(code, annee)
    peut_modifier = droits.niveau(request.user, "compta") == droits.MODIFICATION
    if request.method == "POST":
        if not peut_modifier:
            raise Http404
        action = request.POST.get("action")
        objet = FactureNonParvenue.objects.filter(pk=request.POST.get("pk") or 0, dossier=code).first()
        if action in ("ajouter", "supprimer") and cloturee:
            messages.error(request, f"L'exercice {annee} est clôturé : rouvrez-le (onglet Clôture) pour modifier ses factures non parvenues.")
        elif action == "ajouter":
            montant = _montant(request.POST.get("montant"))
            rubrique = request.POST.get("rubrique", "")
            fournisseur = request.POST.get("fournisseur", "").strip()[:150]
            jour = _jour(request.POST.get("date"), annee)
            bien = next((b for b in biens if str(b.pk) == request.POST.get("bien")), None)
            erreurs = [t for ok, t in ((montant, "un montant positif"), (rubrique in fnp.CODES, "une catégorie"),
                                       (fournisseur, "le nom du fournisseur"), (jour.year == annee, f"une date en {annee}")) if not ok]
            if erreurs:
                messages.error(request, "Facture non parvenue non ajoutée : indiquez " + ", ".join(erreurs) + ".")
            else:
                FactureNonParvenue.objects.create(dossier=code, annee=annee, date=jour, rubrique=rubrique, fournisseur=fournisseur,
                                                  libelle=request.POST.get("libelle", "").strip()[:200], montant=montant, bien=bien)
                messages.success(request, f"Facture non parvenue ajoutée : {fournisseur}, {montant} € en "
                                          f"« {PieceComptable.LIBELLES_RUBRIQUES[rubrique]} » {annee}, extournée au 1er janvier {annee + 1}.")
        elif action == "supprimer" and objet:
            objet.delete()
            messages.success(request, f"Facture non parvenue de {objet.fournisseur} supprimée.")
        elif action == "rattacher" and objet:
            facture = next((p for p in fnp.factures_candidates(dossier, objet) if str(p.pk) == request.POST.get("facture")), None)
            objet.facture = facture
            objet.save(update_fields=["facture"])
            if facture is None:
                messages.success(request, "Facture reçue détachée.")
            elif objet.neutralisee:
                messages.success(request, f"Facture reçue rattachée. Elle est datée de {annee} : c'est elle qui compte, "
                                          "la facture non parvenue ne compte plus.")
            else:
                messages.success(request, f"Facture reçue rattachée ({facture.montant} €). Elle compte en {facture.date.year}, "
                                          "où la facture non parvenue est extournée.")
        return redirect(ici)
    liste = list(fnp.du_dossier(dossier, annee))
    for f in liste:
        f.candidates = fnp.factures_candidates(dossier, f)
        f.libelle_rubrique = PieceComptable.LIBELLES_RUBRIQUES.get(f.rubrique, f.rubrique)
    precedentes = list(fnp.du_dossier(dossier, annee - 1))
    for f in precedentes:
        f.libelle_rubrique = PieceComptable.LIBELLES_RUBRIQUES.get(f.rubrique, f.rubrique)
    deja = fnp.deja_comptees(dossier, annee)
    c = {"d": {**dossier, **dossiers.resume_liens(dossier, annee)}, "annee": annee, "annees": _annees(), "liste": liste,
         "total": fnp.total(dossier, annee), "precedentes": precedentes,
         "total_extourne": sum((f.montant for f in precedentes if not f.neutralisee), Decimal(0)),
         "deja": deja, "total_deja": sum((x["montant"] for x in deja), Decimal(0)), "categories": fnp.CATEGORIES,
         "biens_dossier": biens, "fin": date(annee, 12, 31), "cloturee": cloturee, "peut_modifier": peut_modifier, "ici": ici,
         "fournisseurs": sorted(set(PieceComptable.objects.filter(bien__in=biens).exclude(fournisseur="")
                                    .values_list("fournisseur", flat=True)))[:300],
         "onglets": dossiers.onglets(dossier, "fnp", annee), "libelle_regime": dossier["titre"],
         "title": f"Factures non parvenues · {dossier['titre']}"}
    return render(request, "patrimoine/factures_non_parvenues.html", {**admin.site.each_context(request), **c})


@staff_member_required
def compte_exploitant(request, code):
    """LMNP : compte de l'exploitant de l'année, comme les comptes courants d'associés (ouverture, apports,
    prélèvements, solde)."""
    from django.utils import timezone

    from .. import compte_exploitant as ce

    dossier = dossiers.trouver(code)
    if not ce.concerne(dossier) or not droits.niveau(request.user, "compta"):
        raise Http404
    annee = annee_fiscale(request)
    t = ce.tableau(dossier, annee)
    c = {"d": {**dossier, **dossiers.resume_liens(dossier, annee)}, "annee": annee, "annees": _annees(), "t": t,
         "en_cours": annee >= timezone.localdate().year, "annees_connues": ce.annees(dossier, timezone.localdate().year),
         "onglets": dossiers.onglets(dossier, "exploitant", annee), "libelle_regime": dossier["titre"],
         "title": f"Compte de l'exploitant · {dossier['titre']}"}
    return render(request, "patrimoine/compte_exploitant.html", {**admin.site.each_context(request), **c})
