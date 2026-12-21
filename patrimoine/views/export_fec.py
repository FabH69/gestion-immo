"""Onglet « Export FEC » des dossiers LMNP (2031) et sociétés : contrôles, balance, aperçu des écritures et
téléchargement du fichier des écritures comptables (article A47 A-1 du LPF). Le calcul est dans patrimoine/export_fec.py."""
import re

from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404, HttpResponse

from django.shortcuts import render

from .. import dossiers, export_fec as ef
from ..declarations import annee_fiscale


@staff_member_required
def export_fec(request, code):
    dossier = dossiers.trouver(code)
    if dossier is None or not ef.possible(dossier):
        raise Http404
    annee = annee_fiscale(request)
    numero = re.sub(r"\D", "", request.GET.get("siren", ""))[:9] or ef.siren(dossier)
    x = ef.exporter(dossier, annee)
    cloture = ef.cloture_de(dossier, annee)
    provisoire = cloture is None
    if request.GET.get("telecharger"):
        nom = ef.nom_fichier(numero, annee, provisoire)
        r = HttpResponse(ef.fichier(x, ef.date_validation(dossier, annee)), content_type="text/plain; charset=iso-8859-15")
        r["Content-Disposition"] = f'attachment; filename="{nom}"'
        return r
    c = {**admin.site.each_context(request), "d": {**dossier, **dossiers.resume_liens(dossier, annee)}, "annee": annee,
         "onglets": dossiers.onglets(dossier, "export_fec", annee), "libelle_regime": dossier["titre"],
         "title": f"Export FEC {annee} · {dossier['titre']}", "x": x, "cloture": cloture, "provisoire": provisoire,
         "siren": numero, "nom_fichier": ef.nom_fichier(numero, annee, provisoire), "balance": x.balance(),
         "journaux": x.par_journal(), "apercu": x.ecritures[:40], "nb_ecritures": len(x.ecritures),
         "nb_lignes": sum(len(e.lignes) for e in x.ecritures)}
    from .compta import _annees

    c["annees"] = _annees()
    return render(request, "patrimoine/export_fec.html", c)
