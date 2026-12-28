"""Signature électronique du bail : écrans du bailleur (préparer, suivre) et page publique du signataire (lien personnel)."""
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from .. import mails, sms
from .. import signature as logique
from ..models import Bail, DemandeSignature, ReglageSignature, Signataire


def _rendu(request, gabarit, contexte):
    return render(request, gabarit, {**admin.site.each_context(request), **contexte})


def _droit(request):
    if not request.user.has_perm("patrimoine.change_bail"):
        raise PermissionDenied


@staff_member_required
def signature_preparer(request, pk):
    """Depuis la fiche du bail : choix du modèle, vérification des adresses, signature du bailleur, envoi des liens."""
    _droit(request)
    bail = get_object_or_404(Bail.objects.select_related("lot__bien__proprietaire"), pk=pk)
    en_cours = bail.demandes_signature.filter(statut=DemandeSignature.Statut.EN_COURS).first()
    if en_cours:
        return redirect("signature_suivi", bail.pk)
    modeles = logique.modeles_bail(bail)
    garants = list(bail.garants.all())
    proprietaire = bail.lot.bien.proprietaire
    nom_bailleur = request.POST.get("nom_bailleur", "").strip() or (
        f"{proprietaire.nom_bailleur}, représenté par {proprietaire.representant_bailleur}" if proprietaire.representant_bailleur
        else proprietaire.nom_bailleur)
    avec_caution = (request.POST.get("caution") == "1") if request.method == "POST" else bool(garants)
    if request.method == "POST":
        modele = next((m for m in modeles if str(m.pk) == request.POST.get("modele")), None)
        if modele is None:
            messages.error(request, "Choisissez le modèle de bail à faire signer.")
        elif not mails.reglage():
            messages.error(request, "Remplissez d'abord les Paramètres › Mails : les liens de signature partent par mail.")
        else:
            try:
                demandes = logique.creer(bail, modele, request.POST.get("signature", ""), nom_bailleur, request, avec_caution)
            except logique.Refus as e:
                messages.error(request, str(e))
            else:
                envoyes, rates = logique.inviter_tous(demandes, request)
                if envoyes:
                    messages.success(request, "Bail signé de votre côté et envoyé pour signature à " + ", ".join(s.nom for s in envoyes) + ".")
                if rates:
                    messages.warning(request, "L'invitation n'est pas partie pour " + ", ".join(s.nom for s in rates)
                                     + " : vérifiez les Paramètres › Mails puis « Renvoyer l'invitation ».")
                return redirect("signature_suivi", bail.pk)
    personnes = [("Locataire", l, l.email, l.telephone) for l in bail.locataires.all()]
    personnes += [("Garant", g, g.email, g.telephone) for g in garants]
    return _rendu(request, "patrimoine/signature_preparer.html", {
        "title": "Envoyer le bail pour signature électronique", "bail": bail, "modeles": modeles, "garants": garants,
        "personnes": [{"role": r, "nom": str(p), "email": e, "telephone": t,
                       "sms": sms.actif() and bool(sms.numero_international(t))} for r, p, e, t in personnes],
        "erreurs": logique.manquants(bail, avec_caution), "nom_bailleur": nom_bailleur, "avec_caution": avec_caution,
        "sms_actif": sms.actif(), "mails_ok": bool(mails.reglage()),
        "retour": reverse("admin:patrimoine_bail_change", args=[bail.pk]),
    })


@staff_member_required
def signature_suivi(request, pk):
    """Où en est la signature : qui a signé, quand, par quel canal ; renvoyer une invitation, annuler, télécharger."""
    if not request.user.has_perm("patrimoine.view_bail"):
        raise PermissionDenied
    bail = get_object_or_404(Bail.objects.select_related("lot__bien"), pk=pk)
    groupes = []
    for d in bail.demandes_signature.prefetch_related("signataires", "evenements__signataire").order_by("-cree_le"):
        if not groupes or groupes[-1]["groupe"] != d.groupe:
            groupes.append({"groupe": d.groupe, "demandes": [], "en_cours": False})
        d.est_integre = logique.integre(d)
        groupes[-1]["demandes"].append(d)
        groupes[-1]["en_cours"] |= d.en_cours
        groupes[-1]["relances_actives"] = groupes[-1].get("relances_actives", False) or d.relances_actives
    if not groupes:
        return redirect("signature_preparer", bail.pk)
    for g in groupes:
        g["demandes"].sort(key=lambda d: d.pk)  # le bail d'abord, puis l'acte de cautionnement
    return _rendu(request, "patrimoine/signature_suivi.html", {
        "title": "Signature électronique du bail", "bail": bail, "groupes": groupes, "reglage": ReglageSignature.actuel(),
        "retour": reverse("admin:patrimoine_bail_change", args=[bail.pk]),
    })


@staff_member_required
@require_POST
def signature_action(request, pk):
    """Renvoyer une invitation, annuler une signature en cours, renvoyer les exemplaires signés."""
    _droit(request)
    bail = get_object_or_404(Bail, pk=pk)
    action, retour = request.POST.get("action", ""), redirect("signature_suivi", bail.pk)
    if action == "renvoyer":
        s = get_object_or_404(Signataire, pk=request.POST.get("signataire"), demande__bail=bail)
        if logique.inviter(s, request):
            messages.success(request, f"Invitation renvoyée à {s.nom} ({s.email}).")
        else:
            messages.error(request, "L'invitation n'est pas partie : vérifiez les Paramètres › Mails et l'adresse du signataire.")
    elif action == "annuler":
        n = logique.annuler(request.POST.get("groupe", ""), request)
        messages.success(request, "Signature annulée : les liens envoyés ne fonctionnent plus." if n else "Rien à annuler.")
        if n:
            return redirect("admin:patrimoine_bail_change", bail.pk)
    elif action in ("relances_couper", "relances_reprendre"):
        actives = action == "relances_reprendre"
        n = bail.demandes_signature.filter(groupe=request.POST.get("groupe", "")).update(relances_actives=actives)
        if n:
            messages.success(request, "Relances automatiques reprises pour ce bail." if actives else "Relances automatiques coupées pour ce bail.")
    elif action == "exemplaires":
        demandes = list(bail.demandes_signature.filter(groupe=request.POST.get("groupe", ""), statut=DemandeSignature.Statut.SIGNE))
        if demandes and logique.envoyer_exemplaires(demandes, request):
            messages.success(request, "Exemplaires signés renvoyés à chaque signataire.")
        else:
            messages.error(request, "Les exemplaires ne sont pas partis : vérifiez les Paramètres › Mails.")
    return retour


@staff_member_required
def signature_fichier(request, pk, quel):
    if not request.user.has_perm("patrimoine.view_bail"):
        raise PermissionDenied
    d = get_object_or_404(DemandeSignature, pk=pk)
    return _servir(d, quel)


def _servir(d, quel):
    fichier = d.pdf_signe if quel == "signe" else d.pdf
    if not fichier:
        raise Http404
    nom = f"{slugify(d.titre)}{'-signe' if quel == 'signe' else ''}.pdf"
    return FileResponse(fichier.open("rb"), content_type="application/pdf", filename=nom, as_attachment=False)


# --- page publique du signataire ---------------------------------------------------------------------------------------

def _signataire(jeton):
    s = Signataire.objects.select_related("demande__bail__lot__bien__proprietaire", "garant__locataire").filter(jeton=jeton).first()
    if s is None or s.role == Signataire.Role.BAILLEUR:
        raise Http404
    return s


def signature_document(request, jeton):
    """Le document à lire (ou, une fois signé par tous, l'exemplaire signé) ; ?bail=1 pour le garant : le bail garanti."""
    s = _signataire(jeton)
    d = s.demande
    if d.statut == DemandeSignature.Statut.ANNULE:
        raise Http404
    if request.GET.get("bail") == "1" and s.role == Signataire.Role.GARANT:
        d = DemandeSignature.objects.filter(groupe=d.groupe, document=DemandeSignature.Document.BAIL).first() or d
    return _servir(d, "signe" if d.pdf_signe else "origine")


def signature_publique(request, jeton):
    s = _signataire(jeton)
    d = s.demande
    lot = d.bail.lot
    if request.method == "POST" and d.en_cours and not s.a_signe:
        action = request.POST.get("action", "")
        try:
            if action == "code":
                messages.success(request, logique.envoyer_code(s, request, par_mail=request.POST.get("canal") == "mail"))
            elif action == "verifier":
                logique.verifier_code(s, request.POST.get("code", ""), request)
            elif action == "signer":
                logique.signer(s, request.POST.get("signature", ""), request.POST.get("mention", ""), request.POST.get("lu") == "1", request)
        except logique.Refus as e:
            messages.error(request, str(e))
        return redirect(request.path)
    s.refresh_from_db()
    d.refresh_from_db()
    bail_du_groupe = (DemandeSignature.objects.filter(groupe=d.groupe, document=DemandeSignature.Document.BAIL).first()
                      if s.role == Signataire.Role.GARANT else None)
    etape = "fini" if s.a_signe or not d.en_cours else ("signer" if logique.code_confirme(s) else ("code" if s.code_envoye_le else "lire"))
    return render(request, "patrimoine/signature_publique.html", {
        "s": s, "d": d, "lot": lot, "bien": lot.bien, "etape": etape, "annule": d.statut == DemandeSignature.Statut.ANNULE,
        "sms_possible": logique.canal_sms_possible(s), "numero": sms.masquer(sms.numero_international(s.telephone)),
        "mention": logique.mention_caution(s.garant) if s.role == Signataire.Role.GARANT and s.garant_id else "",
        "bail_du_groupe": bail_du_groupe, "autres": d.signataires.exclude(pk=s.pk),
    })


@staff_member_required
def signature_reglages(request):
    """Paramètres › Signature électronique : relances automatiques (délais, nombre)."""
    from django import forms

    class Formulaire(forms.ModelForm):
        class Meta:
            model = ReglageSignature
            fields = ["relances_actives", "premiere_relance_jours", "intervalle_jours", "relances_max"]

    reglage = ReglageSignature.actuel()
    if request.method == "POST":
        _droit(request)
        form = Formulaire(request.POST, instance=reglage)
        if form.is_valid():
            form.save()
            messages.success(request, "Réglage des relances enregistré.")
            return redirect("signature_reglages")
    else:
        form = Formulaire(instance=reglage)
    return _rendu(request, "patrimoine/signature_reglages.html", {
        "title": "Signature électronique", "form": form, "sms_actif": sms.actif(), "envoi_mail": bool(mails.reglage())})
