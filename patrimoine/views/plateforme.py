"""Facture électronique : réglage des connexions à la plateforme agréée Super PDP (une par propriétaire) et liste des
factures reçues, à ranger dans un bien quand l'appli n'a pas pu le deviner."""
from django.conf import settings
from django.db import models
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
    """Factures › Suivi factures électroniques : celles qui attendent un bien, puis toutes les factures reçues avec leur
    statut sur la plateforme (cycle de vie) et les statuts à envoyer au fournisseur."""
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
        retour = reverse("factures_recues") + ("?" + request.POST["filtres"] if request.POST.get("filtres") else "")
        if action == "statut":
            try:
                numero = int(request.POST.get("code", "0"))
                plateforme_agreee.envoyer_statut(recue, numero, request.POST.get("motif", ""))
            except (ValueError, ErreurPlateforme) as e:
                messages.error(request, f"« {recue} » : statut non envoyé, {e}")
            else:
                messages.success(request, f"« {recue} » : statut « {plateforme_agreee.STATUTS[numero]} » envoyé au fournisseur.")
            return redirect(retour)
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
    # suivi : toutes les factures reçues, filtrées par statut sur la plateforme, propriétaire ou recherche
    suivi = FactureRecue.objects.select_related("connexion__proprietaire", "proprietaire", "piece__bien")
    statut, proprio, q = request.GET.get("statut", ""), request.GET.get("proprietaire", ""), request.GET.get("q", "").strip()
    if statut == "aucun":
        suivi = suivi.filter(statut_code="")
    elif statut.isdigit():
        suivi = suivi.filter(statut_code__endswith=statut)
    if proprio.isdigit():
        suivi = suivi.filter(models.Q(proprietaire_id=proprio) | models.Q(proprietaire__isnull=True, connexion__proprietaire_id=proprio))
    if q:
        suivi = suivi.filter(models.Q(fournisseur__icontains=q) | models.Q(numero__icontains=q))
    autres = list(suivi[:200])
    compteurs = {}
    for code in FactureRecue.objects.values_list("statut_code", flat=True):
        n = plateforme_agreee.numero_statut(code)
        compteurs[n] = compteurs.get(n, 0) + 1
    filtres_statut = [{"valeur": str(n), "libelle": plateforme_agreee.STATUTS[n], "n": compteurs[n]}
                      for n in sorted(k for k in compteurs if k in plateforme_agreee.STATUTS)]
    if compteurs.get(None):
        filtres_statut.append({"valeur": "aucun", "libelle": "Sans statut", "n": compteurs[None]})
    contexte = {**admin.site.each_context(request), "title": "Suivi des factures électroniques reçues", "a_ranger": a_ranger,
                "autres": autres, "filtres_statut": filtres_statut, "statut": statut, "proprio": proprio, "q": q,
                "filtres": request.GET.urlencode(),
                "proprietaires": Proprietaire.objects.filter(pk__in=ConnexionPlateforme.objects.values("proprietaire")).order_by("nom"),
                "actions": sorted(plateforme_agreee.ACTIONS_ACHETEUR.items()), "connexions": ConnexionPlateforme.objects.filter(actif=True).count(),
                "url_reglages": reverse("facture_electronique"),
                "url_a_classer": reverse("admin:patrimoine_piececomptable_changelist") + "?a_codifier=oui"}
    return render(request, "patrimoine/factures_recues.html", contexte)
