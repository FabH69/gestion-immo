"""Documents du bail : bail, états des lieux, inventaire, reçus de dépôt, acte de cautionnement, modèles Word."""
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone

from .. import modele_edl
from ..documents import INVENTAIRE_MEUBLE, duree_texte
from ..models import Bail, EtatDesLieux, Garant, MouvementDepot, PhotoEDL
from .communs import _contexte_bail, _pdf, _reponse_docx


@staff_member_required
def document_bail(request, pk):
    bail = get_object_or_404(Bail.objects.select_related("lot__bien__proprietaire"), pk=pk)
    contexte = _contexte_bail(bail)
    from ..annexes_bail import annexes_cochees

    from ..champs import _trimestre_texte, nombre_exemplaires

    contexte.update(duree_texte=duree_texte(bail), nb_exemplaires=nombre_exemplaires(contexte["locataires"], contexte["garants"]), annexes=annexes_cochees(bail),
                    irl_periode=_trimestre_texte(bail))
    return _pdf(render_to_string("patrimoine/bail.html", contexte), f"bail {bail.lot} {bail.date_debut:%Y-%m-%d}")


def _photo_pour_pdf(photo):
    """Photo réduite en ligne dans le PDF (data URI) : le fichier d'origine reste dans le stockage privé."""
    import base64
    import io

    from PIL import Image

    try:
        with photo.image.open("rb") as f:
            image = Image.open(f)
            image.thumbnail((900, 900))
            tampon = io.BytesIO()
            image.convert("RGB").save(tampon, "JPEG", quality=78)
    except (FileNotFoundError, OSError):
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(tampon.getvalue()).decode()


def _rendu_edl_detaille(bail, edl):
    from .. import edl as logique

    contexte = _contexte_bail(bail)
    liste = logique.pieces(edl)
    numero = 0
    photos_compteurs = []
    if edl.pk:
        libelles = dict(PhotoEDL.Compteur.choices)
        for code, photos in logique.photos_compteurs(edl).items():
            for p in photos:
                numero += 1
                p.numero, p.donnees, p.libelle = numero, _photo_pour_pdf(p), libelles.get(code, code)
                photos_compteurs.append(p)
    for _, elements in liste:
        for e in elements:
            e.liste_photos = list(e.photos.all())
            for p in e.liste_photos:
                numero += 1
                p.numero, p.donnees = numero, _photo_pour_pdf(p)
    sortie = edl.type == EtatDesLieux.Type.SORTIE
    contexte.update(edl=edl, pieces=liste, sortie=sortie, photos_compteurs=photos_compteurs, entree=edl.edl_entree() if sortie else None, nb_photos=numero,
                    differences=logique.differences(edl) if sortie else [])
    return _pdf(render_to_string("patrimoine/etat_des_lieux_detaille.html", contexte), f"etat des lieux {edl.get_type_display()} {bail.lot} {edl.date}")


def _rendu_edl(bail, edl):
    if edl.pk and edl.elements.exists():
        return _rendu_edl_detaille(bail, edl)
    contexte = _contexte_bail(bail)
    contexte.update(
        edl=edl,
        pieces=modele_edl.modele(bail.lot),
        meuble=bail.lot.meuble or bail.type in (Bail.Type.MEUBLE, Bail.Type.ETUDIANT, Bail.Type.MOBILITE),
        inventaire=INVENTAIRE_MEUBLE,
    )
    return _pdf(render_to_string("patrimoine/etat_des_lieux.html", contexte), f"etat des lieux {edl.get_type_display()} {bail.lot}")


@staff_member_required
def document_etat_des_lieux(request, pk):
    edl = get_object_or_404(EtatDesLieux.objects.select_related("bail__lot__bien__proprietaire"), pk=pk)
    return _rendu_edl(edl.bail, edl)


@staff_member_required
def document_etat_des_lieux_vierge(request, pk, type_edl):
    """Fiche pré-remplie depuis le bail, sans état des lieux enregistré (à imprimer avant le rendez-vous)."""
    bail = get_object_or_404(Bail.objects.select_related("lot__bien__proprietaire"), pk=pk)
    edl = EtatDesLieux(bail=bail, type=type_edl, date=None)
    edl.reprendre_index_du_bail()
    return _rendu_edl(bail, edl)


@staff_member_required
def document_inventaire(request, pk, type_edl):
    bail = get_object_or_404(Bail.objects.select_related("lot__bien__proprietaire"), pk=pk)
    contexte = _contexte_bail(bail)
    contexte.update(type_edl=type_edl, pieces=bail.lot.liste_pieces(), inventaire=INVENTAIRE_MEUBLE, lignes_libres=range(5))
    return _pdf(render_to_string("patrimoine/inventaire.html", contexte), f"inventaire {type_edl} {bail.lot}")


@staff_member_required
def document_recu_depot(request, pk):
    m = get_object_or_404(MouvementDepot.objects.select_related("bail__lot__bien__proprietaire"), pk=pk, type=MouvementDepot.Type.ENCAISSEMENT)
    contexte = _contexte_bail(m.bail)
    contexte.update(m=m, aujourdhui=timezone.localdate())
    return _pdf(render_to_string("patrimoine/recu_depot.html", contexte), f"recu depot garantie {m.bail.lot}")


CIVILITES_LONGUES = {"M.": "Monsieur", "Mme": "Madame"}


def _montant_fr(montant):
    texte = f"{montant:,.2f}".replace(",", " ").replace(".", ",")
    return texte[:-3] if texte.endswith(",00") else texte


def _recu_depot_word(bail, montant):
    from .. import champs
    from ..models import ModeleDocument
    from ..word import remplir_docx

    locataires = list(bail.locataires.all())
    valeurs = champs.valeurs(bail)
    if len(locataires) > 1:
        valeurs.update({"Civilité_Loc": "Madame, Monsieur", "Prénom_Loc": "",
                        "Nom_Loc": " et ".join(f"{l.prenom} {l.nom}".strip() for l in locataires)})
    valeurs.update({"Dépôt_Gar": _montant_fr(montant), "Dépôt_Gar_lettres": champs.euros_en_lettres(montant)})
    modele = ModeleDocument.objects.filter(type="recu_depot", actif=True).order_by("-modifie_le").first()
    contenu = remplir_docx(modele.fichier.open("rb") if modele else "recu_depot_garantie.docx", valeurs)
    return contenu, f"Reçu dépôt de garantie {bail.lot} {valeurs['Nom_Loc']}"


def _recu_depot_reponse(request, bail, montant):
    contenu, nom = _recu_depot_word(bail, montant)
    return _reponse_word_ou_pdf(request, contenu, nom)


def _bail_et_montant_du_recu(request, pk):
    """Bail du reçu et montant : celui d'un encaissement précis (?mouvement=) ou, à défaut, le dépôt prévu au bail."""
    bail = get_object_or_404(Bail.objects.select_related("lot__bien__proprietaire"), pk=pk)
    mouvement = request.GET.get("mouvement") or request.POST.get("mouvement")
    if mouvement:
        m = get_object_or_404(MouvementDepot, pk=mouvement, bail=bail, type=MouvementDepot.Type.ENCAISSEMENT)
        return bail, m.montant, m
    return bail, bail.depot_garantie, None


@staff_member_required
def envoyer_recu_depot(request, pk):
    """Envoie le reçu du dépôt de garantie en PDF au(x) locataire(s), depuis l'appli (Paramètres › Mails) :
    destinataires, objet et message pré-remplis, modifiables avant l'envoi."""
    from django.urls import reverse
    from django.utils.text import slugify

    from .. import mails
    from ..pdf_word import docx_en_pdf

    bail, montant, mouvement = _bail_et_montant_du_recu(request, pk)
    from django.utils.http import url_has_allowed_host_and_scheme

    suivant = request.POST.get("next") or request.GET.get("next") or ""
    retour = suivant if url_has_allowed_host_and_scheme(suivant, allowed_hosts={request.get_host()}) \
        else reverse("admin:patrimoine_bail_change", args=[bail.pk])
    if not montant:
        messages.warning(request, "Indiquez d'abord le montant du dépôt de garantie sur le bail.")
        return redirect(retour)
    locataires = list(bail.locataires.all())
    reglage = mails.reglage()
    emails = request.POST.get("emails", ", ".join(l.email for l in locataires if l.email)).strip()
    objet = request.POST.get("objet", mails.objet_recu_depot(bail))
    texte = request.POST.get("texte") or mails.texte_recu_depot(bail, locataires, montant)
    copie = request.POST.get("copie") == "1" if request.method == "POST" else True
    suffixe = f"?mouvement={mouvement.pk}" if mouvement else ""
    if request.method == "POST":
        adresses = [a.strip() for a in emails.replace(";", ",").split(",") if "@" in a][:5]
        if not adresses:
            messages.error(request, "Indiquez l'adresse e-mail du locataire (ou renseignez-la sur sa fiche).")
        elif not reglage:
            messages.error(request, "Remplissez d'abord les Paramètres › Mails pour envoyer depuis l'appli.")
        else:
            contenu, _ = _recu_depot_word(bail, montant)
            joint = f"recu-depot-de-garantie-{slugify(bail.lot.bien.ville or 'logement')}.pdf"
            if mails.envoyer(adresses, objet, texte, reglage, html=mails.html_texte(texte),
                             pieces_jointes=[(joint, docx_en_pdf(contenu), "application/pdf")],
                             copie=[reglage.adresse] if copie else ()):
                messages.success(request, f"Reçu du dépôt de garantie envoyé à {', '.join(adresses)}"
                                          + (" (copie dans votre boîte)." if copie else "."))
                return redirect(retour)
            messages.error(request, "Le mail n'est pas parti : vérifiez les Paramètres › Mails.")
    return render(request, "patrimoine/envoyer_recu_depot.html", {
        **admin.site.each_context(request), "title": "Envoyer le reçu du dépôt de garantie", "bail": bail, "montant": montant,
        "mouvement": mouvement, "emails": emails, "objet": objet, "texte": texte, "copie": copie, "envoi_possible": bool(reglage),
        "adresse_copie": reglage.adresse if reglage else "", "retour": retour, "suivant": retour if suivant else "",
        "apercu": reverse("recu_depot_bail", args=[bail.pk]) + (suffixe + "&" if suffixe else "?") + "format=pdf"})


@staff_member_required
def remplir_modele(request, pk, bail_pk):
    """Modèle Word de l'utilisateur rempli avec les données du bail (et du type d'état des lieux demandé)."""
    from .. import champs
    from ..models import ModeleDocument
    from ..word import remplir_docx

    modele = get_object_or_404(ModeleDocument, pk=pk)
    bail = get_object_or_404(Bail.objects.select_related("lot__bien__proprietaire"), pk=bail_pk)
    type_edl = request.GET.get("edl") if request.GET.get("edl") in ("entree", "sortie") else None
    adapter = None
    if modele.type in (ModeleDocument.Type.BAIL_NU, ModeleDocument.Type.BAIL_MEUBLE, ModeleDocument.Type.AUTRE):
        from ..annexes_bail import adaptateur  # annexes cochées sur le bail, colonne « LA CAUTION » seulement avec un garant

        adapter = adaptateur(bail)
    valeurs = champs.valeurs(bail, type_edl=type_edl)
    if modele.type == ModeleDocument.Type.CAUTION:
        from ..caution import adaptateur_caution  # « Je soussigné… » quand il n'y a qu'un garant

        adapter = adaptateur_caution(list(bail.garants.all()))
    with modele.fichier.open("rb") as f:
        contenu = remplir_docx(f, valeurs, adapter=adapter)
    noms = " ".join(l.nom for l in bail.locataires.all())
    suffixe = {"entree": " entrée", "sortie": " sortie"}.get(type_edl, "")
    return _reponse_word_ou_pdf(request, contenu, f"{modele.nom}{suffixe} {bail.lot} {noms}".strip())


def _reponse_word_ou_pdf(request, contenu, nom):
    """Le Word rempli, ou sa version PDF (même mise en page) avec ?format=pdf."""
    if request.GET.get("format") == "pdf":
        from django.http import HttpResponse
        from django.utils.text import slugify

        from ..pdf_word import docx_en_pdf

        reponse = HttpResponse(docx_en_pdf(contenu), content_type="application/pdf")
        reponse["Content-Disposition"] = f'inline; filename="{slugify(nom)}.pdf"'
        return reponse
    return _reponse_docx(contenu, nom)


@staff_member_required
def liste_champs(request):
    """Modèles › Liste des champs : nom à écrire entre accolades, description, et valeur pour un bail choisi."""
    from .. import champs
    from ..word import normaliser

    baux = Bail.objects.select_related("lot__bien").prefetch_related("locataires").order_by("-actif", "lot__bien__nom")
    bail = baux.filter(pk=request.GET.get("bail")).first() if request.GET.get("bail") else baux.filter(actif=True).first()
    exemple = {normaliser(k): v for k, v in champs.valeurs(bail).items()} if bail else {}
    groupes = [(titre, [(nom, desc, exemple.get(normaliser(nom), "")) for nom, desc in liste]) for titre, liste in champs.CHAMPS]
    return render(request, "patrimoine/liste_champs.html", {
        **admin.site.each_context(request), "title": "Champs des modèles Word", "groupes": groupes, "baux": baux, "bail": bail})


@staff_member_required
def recu_depot_mouvement(request, pk):
    m = get_object_or_404(MouvementDepot.objects.select_related("bail__lot__bien__proprietaire"), pk=pk, type=MouvementDepot.Type.ENCAISSEMENT)
    return _recu_depot_reponse(request, m.bail, m.montant)


@staff_member_required
def recu_depot_bail(request, pk):
    bail, montant, _ = _bail_et_montant_du_recu(request, pk)
    return _recu_depot_reponse(request, bail, montant)


@staff_member_required
def acte_cautionnement(request, pk):
    garant = get_object_or_404(Garant.objects.select_related("locataire", "bail__lot__bien__proprietaire"), pk=pk)
    if not garant.bail:
        messages.error(request, "Rattachez d'abord le garant à un bail pour générer l'acte de cautionnement.")
        return redirect("admin:patrimoine_garant_change", garant.pk)
    from ..models import ModeleDocument

    # l'acte se fait avec le modèle Word de l'utilisateur (Paramètres › Modèles location) ; en Word ou, avec ?format=pdf, en PDF
    modele = ModeleDocument.objects.filter(type=ModeleDocument.Type.CAUTION, actif=True).order_by("-modifie_le").first()
    if modele and request.GET.get("resume") != "1":
        return remplir_modele(request, modele.pk, garant.bail_id)
    contexte = _contexte_bail(garant.bail)
    contexte.update(g=garant, montant=garant.montant_garanti(), duree_texte=duree_texte(garant.bail))
    return _pdf(render_to_string("patrimoine/acte_cautionnement.html", contexte), f"acte cautionnement {garant}")


@staff_member_required
def annexe_bail(request, pk):
    """Paramètres › Documents annexes : le fichier d'une annexe (PDF fourni par l'appli ou fichier choisi)."""
    from urllib.parse import quote

    from django.http import FileResponse, Http404

    from ..models import DocumentAnnexe

    annexe = get_object_or_404(DocumentAnnexe, pk=pk)
    ouvert = annexe.ouvrir()
    if not ouvert:
        raise Http404("Aucun fichier pour cette annexe.")
    f, nom = ouvert
    reponse = FileResponse(f, content_type="application/pdf" if nom.lower().endswith(".pdf") else "application/octet-stream")
    reponse["Content-Disposition"] = f"inline; filename*=UTF-8''{quote(nom)}"
    return reponse


@staff_member_required
def lot_fichier_dpe(request, pk, champ):
    """Fiche du lot : le DPE ou l'attestation ADEME déposés (stockage privé), ouverts dans le navigateur."""
    from urllib.parse import quote

    from django.http import FileResponse, Http404

    from ..annexes_bail import ouvrir_piece_dpe
    from ..models import Lot

    lot = get_object_or_404(Lot.objects.select_related("bien"), pk=pk)
    ouvert = ouvrir_piece_dpe(lot, champ)
    if not ouvert:
        raise Http404("Aucun document déposé.")
    f, nom = ouvert
    types = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
    reponse = FileResponse(f, content_type=types.get(nom[nom.rfind("."):].lower(), "application/octet-stream"))
    reponse["Content-Disposition"] = f"inline; filename*=UTF-8''{quote(nom)}"
    return reponse


@staff_member_required
def annexes_du_bail_zip(request, bail_pk):
    """Toutes les annexes cochées sur le bail (celles qui ont un fichier), dans un seul .zip à remettre au locataire."""
    import io
    import zipfile
    from urllib.parse import quote

    from django.http import Http404, HttpResponse

    from ..annexes_bail import annexes_cochees, ouvrir_piece_dpe, pieces_dpe_du_lot

    bail = get_object_or_404(Bail.objects.select_related("lot__bien"), pk=bail_pk)
    tampon = io.BytesIO()
    nb = 0
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        ouvertures = [a.ouvrir for a in annexes_cochees(bail)]
        ouvertures += [lambda c=champ: ouvrir_piece_dpe(bail.lot, c) for champ, _ in pieces_dpe_du_lot(bail)]
        for ouvrir in ouvertures:
            ouvert = ouvrir()
            if not ouvert:
                continue
            f, nom = ouvert
            with f:
                z.writestr(nom, f.read())
            nb += 1
    if not nb:
        raise Http404("Aucune annexe avec un fichier n'est cochée sur ce bail.")
    reponse = HttpResponse(tampon.getvalue(), content_type="application/zip")
    reponse["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(f'Annexes du bail {bail.lot}.zip'.replace('/', '-'))}"
    return reponse
