"""Onglet « Plaquette des comptes » des dossiers LMNP (2031) et sociétés : contrôles, choix des parties, PDF gardé à chaque
édition, montants de la liasse à recopier en EFI et affectation du résultat."""
from decimal import Decimal, InvalidOperation

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.files.base import ContentFile
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from .. import dossiers, immos_en_cours, plaquette as pq, plaquette_pdf
from ..declarations import annee_fiscale
from ..models import ClotureExercice, EditionPlaquette


def _dossier(code):
    d = dossiers.trouver(code)
    if d is None or d["formulaire"] not in ("2031", "societe"):
        raise Http404
    return d


def _montant(texte):
    t = (texte or "").replace(" ", "").replace(" ", "").replace("€", "").replace(",", ".").replace("−", "-")
    return Decimal(t or "0").quantize(Decimal("0.01"))


def valider_affectation(dossier, annee, post, resultat):
    """Enregistre l'affectation du résultat de l'année (passée dans le bilan au 1er janvier suivant)."""
    c, _ = ClotureExercice.objects.get_or_create(dossier=dossier["code"], annee=annee)
    c.resultat = resultat
    if pq.est_lmnp(dossier):
        c.exploitant, c.reserve_legale, c.reserves, c.report_a_nouveau, c.distribution = resultat, 0, 0, 0, 0
    else:
        c.reserve_legale = _montant(post.get("reserve_legale"))
        c.reserves = _montant(post.get("reserves"))
        c.distribution = _montant(post.get("distribution"))
        c.report_a_nouveau = resultat - c.reserve_legale - c.reserves - c.distribution
        c.exploitant = 0
        if resultat < 0 and (c.reserve_legale or c.reserves or c.distribution):
            raise ValueError("une perte va en report à nouveau (ou s'impute sur les réserves existantes) : pas de réserve ni de distribution")
    c.validee_le = timezone.now()
    c.save()
    return c


@staff_member_required
def plaquette(request, code):
    dossier = _dossier(code)
    annee = annee_fiscale(request)
    ici = f"{reverse('plaquette', args=[code])}?annee={annee}"
    if request.method == "POST":
        action = request.POST.get("action")
        calc = pq.calculer(dossier, annee)
        if action == "editer" and not calc["incomplet"]["vide"] and not request.POST.get("quand_meme"):
            m = calc["incomplet"]
            reste = [f"{m['nb_lignes']} ligne{'s' if m['nb_lignes'] > 1 else ''} du relevé de banque"] if m["nb_lignes"] else []
            reste += [f"{m['nb_factures']} facture{'s' if m['nb_factures'] > 1 else ''}"] if m["nb_factures"] else []
            messages.error(request, f"Plaquette {annee} non éditée : {' et '.join(reste)} encore à saisir. Saisissez-les d'abord, "
                                    "ou cochez « Éditer quand même un projet » (le PDF sera marqué « Provisoire »).")
            return redirect(ici)
        if action == "editer":
            parties = [p for p, _ in plaquette_pdf.PARTIES if request.POST.get("partie_" + p)]
            ctx = plaquette_pdf.contexte(calc, parties, request.POST.get("commentaire"))
            ctx["provisoire"] = not calc["incomplet"]["vide"]
            from weasyprint import HTML

            pdf = HTML(string=render_to_string("patrimoine/plaquette_pdf.html", ctx)).write_pdf()
            nom = slugify(f"plaquette-{dossier['titre']}-{annee}") + ".pdf"
            ed = EditionPlaquette(dossier=code, annee=annee, parties=",".join(parties))
            ed.fichier.save(nom, ContentFile(pdf), save=True)
            return FileResponse(ed.fichier.open("rb"), content_type="application/pdf", filename=nom)
        if action == "garder_en_cours":
            reste = immos_en_cours.a_decider(dossier, annee)
            ids = {x for v in request.POST.getlist("acomptes") for x in v.split(",")}  # un chantier coché : tous ses acomptes
            choisis = [a for a in reste if str(a.pk) in ids]
            immos_en_cours.garder_en_cours(choisis, annee)
            messages.success(request, f"{len(choisis)} acompte(s) gardé(s) en immobilisations en cours au 31/12/{annee}.")
            return redirect(ici + "#immos-en-cours")
        if action == "affectation" and immos_en_cours.a_decider(dossier, annee):
            n = len(immos_en_cours.a_decider(dossier, annee))
            messages.error(request, f"Affectation non validée : {n} acompte{'s' if n > 1 else ''} sur immobilisation encore en cours au "
                                    f"31/12/{annee}. Pour chacun, créez l'immo (bien en service) ou gardez-le en cours, puis validez.")
            return redirect(ici + "#immos-en-cours")
        if action == "affectation":
            try:
                valider_affectation(dossier, annee, request.POST, calc["resultat_affecte"])
                messages.success(request, f"Affectation du résultat {annee} validée : elle est passée dans le bilan au 01/01/{annee + 1}.")
            except (ValueError, InvalidOperation) as e:
                messages.error(request, f"Rien n'a été enregistré : {e}." if isinstance(e, ValueError) else "Un montant est illisible.")
        elif action == "annuler_affectation":
            ClotureExercice.objects.filter(dossier=code, annee=annee).update(validee_le=None)
            messages.success(request, "Affectation remise à l'état proposé.")
        elif action == "efi_fait":
            c, _ = ClotureExercice.objects.get_or_create(dossier=code, annee=annee)
            c.efi_declaree_le = timezone.localdate()
            c.save()
            messages.success(request, f"Liasse {annee} notée comme déclarée en EFI.")
        return redirect(ici)
    calc = pq.calculer(dossier, annee)
    aff = calc["affectation"]
    c = {**admin.site.each_context(request), "title": f"Plaquette des comptes · {dossier['titre']} {annee}",
         "d": {**dossier, **dossiers.resume_liens(dossier, annee)}, "annee": annee, "dossiers": dossiers.tous(),
         "onglets": dossiers.onglets(dossier, "plaquette", annee), "libelle_regime": dossier["titre"],
         "calc": calc, "parties": plaquette_pdf.PARTIES, "par_defaut": plaquette_pdf.PAR_DEFAUT,
         "commentaire": plaquette_pdf.commentaire_propose(calc), "aff": aff, "lmnp": pq.est_lmnp(dossier),
         "cloture": aff["cloture"], "en_cours_a_decider": immos_en_cours.chantiers(immos_en_cours.a_decider(dossier, annee)), "editions": EditionPlaquette.objects.filter(dossier=code)[:10],
         "annees": list(range(timezone.localdate().year, timezone.localdate().year - 6, -1))}
    from .compta import _annees

    c["annees"] = _annees()
    return render(request, "patrimoine/plaquette.html", c)


@staff_member_required
def plaquette_edition(request, pk):
    ed = get_object_or_404(EditionPlaquette, pk=pk)
    return FileResponse(ed.fichier.open("rb"), content_type="application/pdf", filename=ed.fichier.name.rsplit("/", 1)[-1])


@staff_member_required
def plaquette_efi(request, code):
    """Montants de la 2031 et des 2033 à recopier dans l'espace professionnel (mode EFI), avec un bouton Copier par case."""
    dossier = _dossier(code)
    annee = annee_fiscale(request)
    calc = pq.calculer(dossier, annee)
    c = {**admin.site.each_context(request), "title": f"Déclarer en EFI · {dossier['titre']} {annee}",
         "d": {**dossier, **dossiers.resume_liens(dossier, annee)}, "annee": annee,
         "onglets": dossiers.onglets(dossier, "plaquette", annee), "libelle_regime": dossier["titre"], "calc": calc,
         "cloture": ClotureExercice.objects.filter(dossier=code, annee=annee).first()}
    return render(request, "patrimoine/plaquette_efi.html", c)
