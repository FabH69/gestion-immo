"""Menu Juridique : assemblée annuelle d'une société pour l'année choisie, documents Word et calendrier."""
from datetime import datetime

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.text import slugify

from .. import juridique as jur
from ..declarations import annee_fiscale
from ..models import ClotureExercice
from .communs import _reponse_docx


def _choix(request):
    liste = jur.societes()
    code = request.GET.get("dossier") or request.POST.get("dossier")
    dossier = next((d for d in liste if d["code"] == code), liste[0] if liste else None)
    return liste, dossier, annee_fiscale(request)


def _date(texte):
    texte = (texte or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texte, fmt).date()
        except ValueError:
            pass
    return None


@staff_member_required
def juridique(request):
    liste, dossier, annee = _choix(request)
    if dossier and request.method == "POST":
        c, _ = ClotureExercice.objects.get_or_create(dossier=dossier["code"], annee=annee)
        c.date_ag = _date(request.POST.get("date_ag"))
        c.heure_ag = request.POST.get("heure_ag", "")[:10]
        c.lieu_ag = request.POST.get("lieu_ag", "")[:200]
        c.president = request.POST.get("president", "")[:120]
        c.quitus = bool(request.POST.get("quitus"))
        c.conventions = request.POST.get("conventions", "")
        c.faits_marquants = request.POST.get("faits_marquants", "")
        c.date_poursuite = _date(request.POST.get("date_poursuite"))
        c.poursuite = True if request.POST.get("poursuite") else None
        c.depot_greffe_le = _date(request.POST.get("depot_greffe_le"))
        c.save()
        messages.success(request, "Assemblée enregistrée : les documents reprennent ces informations.")
        return redirect(f"{reverse('juridique')}?dossier={dossier['code']}&annee={annee}")
    d = jur.donnees(dossier, annee) if dossier else None
    docs = []
    if d:
        docs = [x for x in jur.DOCUMENTS if x[0] != "pv_poursuite" or (d["sarl"] and d["capital"])]
    from .compta import _annees

    c = {**admin.site.each_context(request), "title": "Juridique", "societes": liste, "dossier": dossier, "annee": annee,
         "annees": _annees(), "j": d, "documents": docs, "calendrier": jur.calendrier(d) if d else []}
    return render(request, "patrimoine/juridique.html", c)


@staff_member_required
def juridique_document(request, doc):
    liste, dossier, annee = _choix(request)
    if dossier is None or doc not in jur.GENERATEURS:
        raise Http404
    d = jur.donnees(dossier, annee)
    nom = dict((k, t) for k, t, _ in jur.DOCUMENTS)[doc]
    return _reponse_docx(jur.GENERATEURS[doc](d), slugify(f"{nom} {dossier['titre']} {annee}"))
