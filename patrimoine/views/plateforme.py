"""Facture électronique : réglage des connexions à la plateforme agréée Super PDP (une par propriétaire) et liste des
factures reçues, à ranger dans un bien quand l'appli n'a pas pu le deviner."""
from django.conf import settings
from django.contrib import admin, messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .. import plateforme_agreee
from ..models import Bien, ConnexionPlateforme, ExecutionTache, FactureRecue, Proprietaire
from ..plateforme_agreee import ErreurPlateforme


def facture_electronique(request):
    """Réglages › Facture électronique : identifiant et secret Super PDP de chaque propriétaire, test, relève."""
    if request.method == "POST":
        action = request.POST.get("action", "")
        proprietaire = get_object_or_404(Proprietaire, pk=request.POST.get("proprietaire"))
        connexion = ConnexionPlateforme.objects.filter(proprietaire=proprietaire).first()
        if action == "enregistrer":
            connexion = connexion or ConnexionPlateforme(proprietaire=proprietaire)
            connexion.client_id = request.POST.get("client_id", "").strip()
            secret = request.POST.get("client_secret", "").strip()
            if secret:
                connexion.client_secret = secret
            connexion.environnement = (request.POST.get("environnement")
                                       if request.POST.get("environnement") in ConnexionPlateforme.Environnement.values
                                       else ConnexionPlateforme.Environnement.TEST)
            connexion.actif = bool(request.POST.get("actif"))
            if not connexion.client_id or not connexion.client_secret:
                messages.error(request, f"{proprietaire.nom} : indiquez l'identifiant (Client ID) et le secret (Client Secret).")
                return redirect("facture_electronique")
            connexion.save()
            messages.success(request, f"{proprietaire.nom} : connexion enregistrée. Cliquez sur « Tester » pour la vérifier.")
        elif connexion is None:
            messages.error(request, f"{proprietaire.nom} : enregistrez d'abord l'identifiant et le secret.")
        elif action == "tester":
            try:
                plateforme_agreee.verifier(connexion)
            except ErreurPlateforme as e:
                messages.error(request, f"{proprietaire.nom} : connexion impossible, {e}")
            else:
                attendu = plateforme_agreee.siren_du_proprietaire(proprietaire)
                texte = f"{proprietaire.nom} : connexion réussie, société « {connexion.societe} » (SIREN {connexion.siren or '?'})."
                if attendu and connexion.siren and connexion.siren != attendu:
                    messages.warning(request, texte + f" Attention : le SIRET du propriétaire commence par {attendu}, "
                                                      "ce n'est pas la même société. Vérifiez l'application choisie.")
                else:
                    messages.success(request, texte)
        elif action == "relever":
            try:
                bilan = plateforme_agreee.relever(connexion)
            except ErreurPlateforme as e:
                connexion.dernier_message = str(e)[:255]
                connexion.save(update_fields=["dernier_message"])
                messages.error(request, f"{proprietaire.nom} : relève impossible, {e}")
            else:
                messages.success(request, f"{proprietaire.nom} : {plateforme_agreee.resume(bilan)}")
                if bilan["a_ranger"]:
                    return redirect("factures_recues")
        elif action == "supprimer":
            connexion.delete()
            messages.success(request, f"{proprietaire.nom} : connexion supprimée (les factures déjà rangées restent).")
        return redirect("facture_electronique")
    connexions = {c.proprietaire_id: c for c in ConnexionPlateforme.objects.all()}
    # seulement les entités concernées : un SIREN (SIRET rempli sur la fiche) ou une connexion déjà enregistrée
    proprietaires, masques = [], []
    for p in Proprietaire.objects.order_by("nom"):
        p.connexion = connexions.get(p.pk)
        p.siren = plateforme_agreee.siren_du_proprietaire(p)
        (proprietaires if p.siren or p.connexion else masques).append(p)
    contexte = {**admin.site.each_context(request), "title": "Facture électronique", "proprietaires": proprietaires,
                "masques": masques,
                "environnements": ConnexionPlateforme.Environnement.choices, "domaine": plateforme_agreee.DOMAINE,
                "nb_a_ranger": plateforme_agreee.nombre_a_ranger(),
                "tache": ExecutionTache.objects.filter(code="quotidienne").first(),
                "sur_vps": getattr(settings, "HEBERGEMENT", "") == "vps"}
    return render(request, "patrimoine/facture_electronique.html", contexte)


def factures_recues(request):
    """Factures › Reçues (plateforme) : celles qui attendent un bien, et les dernières reçues."""
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "relever":
            lignes = plateforme_agreee.relever_tout()
            for l in lignes:
                messages.info(request, l)
            if not lignes:
                messages.warning(request, "Aucune connexion active à la plateforme : réglez-la dans Facture électronique.")
            return redirect("factures_recues")
        recue = get_object_or_404(FactureRecue.objects.select_related("connexion__proprietaire"), pk=request.POST.get("facture"))
        if action == "ignorer":
            recue.etat = FactureRecue.Etat.IGNOREE
            recue.save(update_fields=["etat"])
            messages.success(request, f"« {recue} » ignorée : elle ne sera pas ajoutée aux factures.")
        elif action == "ranger":
            bien = Bien.objects.filter(pk=request.POST.get("bien") or 0).first()
            if not bien:
                messages.error(request, "Choisissez le bien de la facture.")
                return redirect("factures_recues")
            try:
                piece = plateforme_agreee.ranger(recue, bien)
            except ErreurPlateforme as e:
                messages.error(request, f"« {recue} » : {e}")
            else:
                if piece:
                    messages.success(request, f"« {recue} » rangée dans {bien.nom} : elle est dans « À classer », "
                                              "vérifiez la rubrique proposée.")
                else:
                    messages.warning(request, f"« {recue} » : {recue.message}")
        return redirect("factures_recues")
    a_ranger = list(FactureRecue.objects.filter(etat=FactureRecue.Etat.A_RANGER)
                    .select_related("connexion__proprietaire", "proprietaire").order_by("recue_le", "pk"))
    biens_par_proprio = {}
    for b in Bien.objects.filter(vendu=False).order_by("nom"):
        biens_par_proprio.setdefault(b.proprietaire_id, []).append(b)
    for r in a_ranger:
        r.biens = biens_par_proprio.get(r.destinataire.pk, [])
    autres = (FactureRecue.objects.exclude(etat=FactureRecue.Etat.A_RANGER)
              .select_related("connexion__proprietaire", "proprietaire", "piece__bien")[:50])
    contexte = {**admin.site.each_context(request), "title": "Factures reçues de la plateforme", "a_ranger": a_ranger,
                "autres": autres, "connexions": ConnexionPlateforme.objects.filter(actif=True).count(),
                "url_reglages": reverse("facture_electronique"),
                "url_a_classer": reverse("admin:patrimoine_piececomptable_changelist") + "?a_codifier=oui"}
    return render(request, "patrimoine/factures_recues.html", contexte)
