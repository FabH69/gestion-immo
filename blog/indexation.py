"""Paramètres › Indexation Google : état d'indexation des pages du plan du site (réservé à l'administrateur du site)."""
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from . import search_console
from .views import adresses_du_plan


def _reserve_site(request):
    if not (request.user.is_authenticated and request.user.is_superuser and getattr(request, "espace", None) is None):
        raise PermissionDenied("Réservé à l'administrateur du site.")


def indexation_google(request):
    _reserve_site(request)
    adresses = [a for a, _ in adresses_du_plan(settings.SEARCH_CONSOLE_SITE)]
    if request.method == "POST" and request.POST.get("action") == "vu":
        search_console.marquer_vues()
        suite = request.POST.get("next", "")
        return redirect(suite if suite.startswith("/") and not suite.startswith("//") else "indexation_google")
    if request.method == "POST" and request.POST.get("action") == "verifier":
        try:
            etat = search_console.verifier(adresses)
        except search_console.ErreurGoogle as e:
            messages.error(request, f"Vérification impossible : {e}")
        else:
            n = sum(1 for p in etat["pages"] if p["etat"] == search_console.INDEXEE)
            messages.success(request, f"Vérification faite : {n} page{'s' if n > 1 else ''} indexée{'s' if n > 1 else ''} "
                                      f"sur {len(etat['pages'])}.")
        return redirect("indexation_google")

    email, erreur_cle = search_console.configuration()
    return render(request, "blog/indexation_google.html", {
        **admin.site.each_context(request), "title": "Indexation Google",
        "email": email, "erreur_cle": erreur_cle, "chemin_cle": search_console.chemin_cle(),
        "propriete": search_console.propriete(), "domaine": search_console.propriete().removeprefix("sc-domain:"),
        "site": settings.SEARCH_CONSOLE_SITE, "nb_adresses": len(adresses), "delai": search_console.DELAI_NOUVELLE_PAGE,
        "etat": search_console.pour_affichage(search_console.dernier_etat(), set(adresses)),
    })
