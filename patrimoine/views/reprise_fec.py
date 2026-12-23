"""Reprise d'un FEC dans un dossier comptable : dépôt du fichier, correspondance des comptes, simulation, enregistrement
et annulation. Le traitement est dans patrimoine/fec.py."""
import logging
from datetime import date
from decimal import Decimal

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .. import dossiers, fec
from ..declarations import annee_fiscale
from ..models import Immobilisation, ImportFEC

logger = logging.getLogger(__name__)


def _dossier(code):
    d = dossiers.trouver(code)
    if d is None or not dossiers.reprise_fec_possible(d):
        raise Http404
    return d


def _base(request, dossier, titre):
    annee = annee_fiscale(request)
    onglets = dossiers.onglets(dossier, "fec", annee)
    return {**admin.site.each_context(request), "d": {**dossier, **dossiers.resume_liens(dossier, annee)}, "annee": annee,
            "onglets": onglets, "libelle_regime": dossier["titre"], "title": titre,
            "url_liste": reverse("reprise_fec", args=[dossier["code"]])}


@staff_member_required
def reprise_fec(request, code):
    """Dépôt d'un FEC et liste des imports du dossier."""
    dossier = _dossier(code)
    if request.method == "POST":
        fichier = request.FILES.get("fichier")
        if not fichier:
            messages.error(request, "Choisissez le fichier FEC (.txt ou .csv) à importer.")
        else:
            try:
                imp = fec.preparer(dossier, fichier)
            except fec.ErreurFEC as e:
                messages.error(request, str(e))
            else:
                return redirect("reprise_fec_detail", code, imp.pk)
    c = _base(request, dossier, f"Reprise d'un FEC · {dossier['titre']}")
    c["imports"] = ImportFEC.objects.filter(dossier=code)
    return render(request, "patrimoine/reprise_fec.html", c)


def _lire_formulaire(imp, dossier, post):
    valeurs_cibles = {v for v, _ in fec.cibles(dossier)}
    valeurs_biens = {v for v, _ in fec.choix_biens(dossier)} | {""}
    for compte, c in imp.correspondances.items():
        cible, bien = post.get(f"c_{compte}"), post.get(f"b_{compte}")
        if cible in valeurs_cibles:
            c["cible"] = cible
        if bien in valeurs_biens:
            c["bien"] = bien
    categories = {v for v, _ in Immobilisation.Categorie.choices}
    for compte, r in fec.fiches(imp.reglages_immos).items():
        p = f"i_{compte}_"
        if f"{p}designation" not in post:
            continue
        r["inclure"] = f"{p}inclure" in post
        r["designation"] = (post.get(f"{p}designation") or r["designation"]).strip()[:200]
        if post.get(f"{p}categorie") in categories:
            r["categorie"] = post[f"{p}categorie"]
        if post.get(f"{p}bien") in valeurs_biens:
            r["bien"] = post[f"{p}bien"]
        try:
            mes = date.fromisoformat(post.get(f"{p}mise_en_service", ""))
            if mes.isoformat() != r["mise_en_service"]:
                r["mise_en_service"], r["mes_estimee"] = mes.isoformat(), False
        except ValueError:
            pass
        duree = post.get(f"{p}duree", "")
        if duree.isdigit() and int(duree) <= 100:
            r["duree"] = int(duree)
        if r["categorie"] == "terrain":
            r["duree"] = 0
        cumul = fec.montant_saisi(post.get(f"{p}cumul"))
        if cumul is not None and cumul != Decimal(r.get("cumul") or 0):
            r["cumul"], r["cumul_saisi"] = str(cumul), True
    fec.repartir_cumuls(imp.reglages_immos, fec.groupes_28(imp.reglages_immos), imp.date_cloture or imp.fin)
    annee = post.get("annee_reprise", "")
    if annee.isdigit() and 2000 <= int(annee) <= 2100:
        imp.options["annee_reprise"] = int(annee)
    imp.options["charges"] = "charges" in post
    imp.options["recettes"] = "recettes" in post
    if post.get("bien_defaut") in valeurs_biens:
        imp.options["bien_defaut"] = post["bien_defaut"]
    imp.save(update_fields=["correspondances", "reglages_immos", "options"])


@staff_member_required
def reprise_fec_detail(request, code, pk):
    """Correspondance des comptes et simulation ; enregistrement de la reprise."""
    dossier = _dossier(code)
    imp = get_object_or_404(ImportFEC, pk=pk, dossier=code)
    url = reverse("reprise_fec_detail", args=[code, pk])
    if request.method == "POST":
        if imp.etat != ImportFEC.Etat.BROUILLON:
            messages.error(request, "Cet import est déjà enregistré ou annulé : déposez à nouveau le fichier pour le refaire.")
            return redirect(url)
        _lire_formulaire(imp, dossier, request.POST)
        if request.POST.get("action") == "enregistrer":
            try:
                r = fec.enregistrer(imp, dossier)
            except fec.ErreurFEC as e:
                messages.error(request, str(e))
            else:
                messages.success(request, f"Reprise enregistrée : {r['factures']} facture{'s' if r['factures'] > 1 else ''}, "
                                          f"{r['loyers']} mois de loyers, {r['immobilisations']} immobilisation"
                                          f"{'s' if r['immobilisations'] > 1 else ''} et {r['soldes']} solde{'s' if r['soldes'] > 1 else ''} de bilan.")
                return redirect(url)
        else:
            messages.info(request, "Simulation recalculée : rien n'est encore enregistré.")
        return redirect(f"{url}#simulation")
    try:
        s = fec.simuler(imp, dossier)
    except fec.ErreurFEC as e:
        messages.error(request, str(e))
        return redirect("reprise_fec", code)
    except Exception as e:  # fichier introuvable, donnée inattendue… : dire pourquoi plutôt qu'une page d'erreur muette
        logger.exception("Simulation de la reprise FEC %s impossible", imp.pk)
        messages.error(request, f"La simulation de « {imp.nom_fichier} » a échoué ({type(e).__name__} : {e}). "
                                "Rien n'a été enregistré : envoyez ce message pour correction, ou abandonnez l'import et redéposez le fichier.")
        return redirect("reprise_fec", code)
    a = s["analyse"]
    comptes = []
    for compte, corr in imp.correspondances.items():
        x = a["comptes"].get(compte)
        if x:
            net = x["debit"] - x["credit"] if x["classe"] == "6" else x["credit"] - x["debit"]
            comptes.append({"compte": compte, "libelle": x["libelle"], "nb": x["nb"], "net": net, "classe": x["classe"], **corr})
    c = _base(request, dossier, f"Reprise du FEC {imp.nom_fichier}")
    annee = c["annee"]
    c.update({"imp": imp, "s": s, "a": a, "comptes": comptes, "cibles": fec.cibles(dossier), "choix_biens": fec.choix_biens(dossier),
              "categories": Immobilisation.Categorie.choices, "amortissable": dossiers.amortissable(dossier),
              "brouillon": imp.etat == ImportFEC.Etat.BROUILLON,
              "lien_immos": reverse("immobilisations", args=[code]) + f"?annee={s['annee_reprise']}" if dossiers.amortissable(dossier) else "",
              "lien_reprise_immos": reverse("reprise_immobilisations", args=[code]) if dossier["formulaire"] == "2031" else "",
              "lien_factures": reverse("admin:patrimoine_piececomptable_changelist") + f"?dossier={code}&annee={a['fin'].year}",
              "bloquees": fec.verrous_annulation(imp) if imp.etat == ImportFEC.Etat.IMPORTE else [], "annee_page": annee})
    return render(request, "patrimoine/reprise_fec_detail.html", c)


@staff_member_required
@require_POST
def reprise_fec_annuler(request, code, pk):
    dossier = _dossier(code)
    imp = get_object_or_404(ImportFEC, pk=pk, dossier=dossier["code"])
    if imp.etat == ImportFEC.Etat.BROUILLON:
        imp.fichier.delete(save=False)
        imp.delete()
        messages.success(request, "Import abandonné : rien n'avait été enregistré.")
        return redirect("reprise_fec", code)
    try:
        fec.annuler(imp)
    except fec.ErreurFEC as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Import annulé : les factures, loyers, immobilisations et soldes qu'il avait créés sont supprimés.")
    return redirect("reprise_fec_detail", code, pk)


@staff_member_required
def bilan_ouverture(request, code):
    """Reprise de l'historique : bilan d'ouverture du dossier (LMNP, société), saisi ou repris des soldes d'un FEC."""
    from django.utils import timezone

    from .. import bilan_ouverture as bo

    dossier = dossiers.trouver(code)
    if not bo.concerne(dossier):
        raise Http404
    existantes = bo.annees(dossier)
    try:
        annee = int(request.GET.get("annee") or request.POST.get("annee") or 0)
    except ValueError:
        annee = 0
    if not 2000 <= annee <= timezone.localdate().year + 1:
        annee = existantes[0] if existantes else annee_fiscale(request)
    ici = f"{reverse('bilan_ouverture', args=[code])}?annee={annee}"
    if request.method == "POST":
        try:
            if request.POST.get("action") == "fec":
                imp = get_object_or_404(ImportFEC, pk=request.POST.get("import_fec"), dossier=code, etat=ImportFEC.Etat.IMPORTE)
                n = bo.depuis_fec(dossier, imp, annee)
                messages.success(request, f"{n} solde(s) de bilan repris du FEC {imp.nom_fichier}. Vérifiez les rubriques et "
                                          f"choisissez le compte bancaire de chaque ligne « Banque ».")
            else:
                creees, modifiees, supprimees = bo.enregistrer(dossier, annee, request.POST)
                messages.success(request, f"Bilan d'ouverture enregistré : {creees} ligne(s) ajoutée(s), {modifiees} modifiée(s), "
                                          f"{supprimees} supprimée(s).")
        except bo.Verrouille as e:
            messages.error(request, f"Rien n'a été modifié : {e}.")
        except ArithmeticError:
            messages.error(request, "Un montant est illisible : écrivez par exemple 1 234,56.")
        return redirect(ici)
    c = _base(request, dossier, f"Bilan d'ouverture · {dossier['titre']}")
    c["onglets"] = dossiers.onglets(dossier, "ouverture", annee)
    c.update({"b": bo.bilan(dossier, annee), "annee_bilan": annee, "annees_existantes": existantes,
              "choix_annees": range(timezone.localdate().year + 1, timezone.localdate().year - 15, -1)})
    return render(request, "patrimoine/bilan_ouverture.html", c)
