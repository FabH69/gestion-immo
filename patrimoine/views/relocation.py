"""Candidatures (formulaire public et mails), photos et annonces."""
import io
import zipfile
from datetime import date

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST
from ..models import PieceCandidature, Candidature, Lot
from .communs import _pdf


PIECES_SELECTION = ["identite", "domicile", "activite", "salaires", "impots", "kbis", "bilans", "visale", "caf", "autre"]
PIECES_PARTICULIER = {"domicile", "activite", "salaires", "impots", "caf"}  # une société joint son Kbis et ses bilans
PIECES_SOCIETE = {"kbis", "bilans"}
PIECES_BAIL = ["visa", "assurance"]  # pas de RIB : c'est le bailleur qui transmet le sien
DOUBLE_CLIC = 120  # secondes : un second envoi aussi rapproché ne redéclenche pas de mail


def _verifier_pieces(request, types=None):
    """Justificatifs : 10 Mo maximum par fichier, PDF ou photo ; renvoie les erreurs par type de pièce."""
    from ..forms import EXTENSIONS_PIECE, TAILLE_MAX_PIECE

    erreurs = {}
    for type_piece in types or PieceCandidature.Type.values:
        for f in request.FILES.getlist(f"piece-{type_piece}"):
            if f.size > TAILLE_MAX_PIECE:
                erreurs[type_piece] = f"« {f.name} » est trop lourd : 10 Mo maximum par fichier."
            elif not f.name.lower().endswith(EXTENSIONS_PIECE):
                erreurs[type_piece] = f"« {f.name} » : formats acceptés PDF, JPG, PNG, HEIC."
    return erreurs


def _remplacer_pieces(request, candidature, types):
    """Dernier envoi retenu : les fichiers redéposés pour un type remplacent les précédents de ce type ; les autres restent."""
    for type_piece in types:
        fichiers = request.FILES.getlist(f"piece-{type_piece}")
        if fichiers:
            candidature.pieces.filter(type=type_piece).delete()
            for f in fichiers:
                PieceCandidature.objects.create(candidature=candidature, type=type_piece, fichier=f)


def _types_pieces(candidature, types, erreurs):
    libelles = dict(PieceCandidature.Type.choices)
    return [{"code": c, "libelle": libelles[c], "erreur": erreurs.get(c), "deja": candidature.pieces.filter(type=c).count(),
             "pour": "particulier" if c in PIECES_PARTICULIER else "societe" if c in PIECES_SOCIETE else ""}
            for c in types]


def _remplacer(formset, anciens, garder_fichier=None):
    """Remplace les lignes déjà reçues (garants, cotitulaires) par celles du dernier envoi, sans doublon.
    Un fichier non redéposé est repris de la ligne de même rang."""
    nouveaux = [f.save(commit=False) for f in formset.forms if f.has_changed() and f.is_valid() and f.cleaned_data]
    for i, obj in enumerate(nouveaux):
        if garder_fichier and not getattr(obj, garder_fichier) and i < len(anciens) and getattr(anciens[i], garder_fichier):
            setattr(obj, garder_fichier, getattr(anciens[i], garder_fichier).name)
    for a in anciens:
        a.delete()
    for obj in nouveaux:
        obj.pk = None
        obj.candidature = formset.instance
        obj.save()


def _garant_etape_1(candidature):
    """Ce que le candidat a déjà dit de son garant (1re étape ou fiche), pour ne pas le lui faire ressaisir."""
    c = candidature
    v = {"lien": c.garant_lien, "profession": c.garant_profession, "revenus_mensuels": c.garant_revenus,
         "email": c.garant_email, "telephone": c.garant_telephone}
    mots = c.garant_nom.split()
    if mots:
        # « nom et prénom » : le mot tout en majuscules est le nom, sinon le dernier mot
        nom = [m for m in mots if m.isupper() and len(m) > 1] or mots[-1:]
        v["nom"] = " ".join(nom)
        v["prenom"] = " ".join(m for m in mots if m not in nom)
    v.update(adresse_rue=c.garant_adresse_rue, code_postal=c.garant_code_postal, ville=c.garant_ville)
    return {k: x for k, x in v.items() if x not in ("", None)}


def _normaliser_telephone(numero):
    chiffres = "".join(c for c in numero or "" if c.isdigit())
    if chiffres.startswith("33") and len(chiffres) == 11:
        chiffres = "0" + chiffres[2:]
    return chiffres


def _coordonnees_distinctes(form, cotitulaires, garants):
    """Chaque signataire (locataire, deuxième titulaire, garants) a son propre e-mail et son propre portable :
    l'e-mail sert à la signature électronique du bail. Un doublon est signalé sous le champ et bloque l'envoi."""
    personnes = [("du locataire", form)]
    personnes += [("du deuxième titulaire", f) for f in cotitulaires.forms if f.has_changed()]
    if garants is not None:
        personnes += [("du garant" if i == 0 else "du second garant", f) for i, f in enumerate(garants.forms)
                      if i == 0 or f.has_changed()]
    ok = True
    for champ, normaliser, quoi, suite in (
            ("email", lambda v: (v or "").strip().lower(), "Cet e-mail",
             "chaque personne doit avoir le sien (l'e-mail sert à la signature électronique du bail)."),
            ("telephone", _normaliser_telephone, "Ce numéro", "chaque personne doit avoir son propre portable.")):
        vus = {}
        for qui, f in personnes:
            valeur = normaliser(f.cleaned_data.get(champ))
            if not valeur:
                continue
            if valeur in vus:
                f.add_error(champ, f"{quoi} est déjà celui {vus[valeur]} : {suite}")
                ok = False
            else:
                vus[valeur] = qui
    return ok


def _initial(objets, champs):
    return [{c: getattr(o, c) for c in champs} for o in objets]


def candidature_publique(request, jeton):
    """1re étape, envoyée au futur locataire : accessible sans compte, via un lien personnel.
    Un nouvel envoi remplace le précédent (réponses, garants, justificatifs du même type)."""
    from ..forms import CandidatureForm

    candidature = get_object_or_404(Candidature.objects.select_related("lot__bien"), jeton=jeton)
    if candidature.statut == Candidature.Statut.RETENUE:
        return redirect("candidature_bail", jeton=jeton)
    lot = candidature.lot
    ferme = candidature.statut == Candidature.Statut.REFUSEE
    deja = candidature.recue_le
    if request.method == "POST" and not ferme:
        form = CandidatureForm(request.POST, instance=candidature)
        erreurs_pieces = _verifier_pieces(request, PIECES_SELECTION)
        if (candidature.type_garantie or request.POST.get("type_garantie")) == "visale" \
                and not request.FILES.getlist("piece-visale") and not candidature.pieces.filter(type="visale").exists():
            erreurs_pieces["visale"] = "Joignez votre visa ou votre attestation Visale."
        if form.is_valid() and not erreurs_pieces:
            candidature = form.save(commit=False)
            candidature.statut = Candidature.Statut.RECUE
            candidature.recue_le = timezone.now()
            if candidature.type_garantie != "garant":
                candidature.garant_lien = candidature.garant_profession = ""
                candidature.garant_revenus = None
            candidature.save()
            _remplacer_pieces(request, candidature, PIECES_SELECTION)
            from .. import mails

            if not deja or (candidature.recue_le - deja).total_seconds() > DOUBLE_CLIC:
                mails.dossier_recu(candidature, request, mise_a_jour=bool(deja))
                from .. import notifications

                notifications.candidature_recue(candidature)
            return render(request, "patrimoine/candidature_merci.html", {"candidature": candidature, "lot": lot, "mise_a_jour": bool(deja)})
    else:
        form = CandidatureForm(instance=candidature)
        erreurs_pieces = {}
    types_pieces = _types_pieces(candidature, PIECES_SELECTION, erreurs_pieces)
    # le document Visale se dépose dans le bloc Visale de la garantie, avec le n° de visa
    piece_visale = next(p for p in types_pieces if p["code"] == "visale")
    return render(request, "patrimoine/candidature_formulaire.html", {
        "form": form, "types_pieces": [p for p in types_pieces if p["code"] != "visale"], "piece_visale": piece_visale,
        "candidature": candidature,
        "lot": lot, "bien": lot.bien, "ferme": ferme, "deja": deja, "loyer_indicatif": candidature.loyer_affiche,
        "champs_societe": ["denomination", "forme_juridique", "siren", "representant_qualite"],
        "champs_vous": ["civilite", "prenom", "nom", "email", "telephone"],
        "champs_situation": ["situation", "employeur", "revenus_mensuels", "cotitulaire_revenus", "aides_logement", "nb_occupants",
                             "date_entree_souhaitee"],
        "champs_particulier": ["situation", "employeur", "revenus_mensuels", "cotitulaire_revenus", "aides_logement"],
    })


def candidature_bail(request, jeton):
    """2e étape, pour le candidat retenu : état civil, adresse, autres titulaires, garants détaillés, Visale, assurance, RIB.
    Comme la 1re étape, un nouvel envoi remplace le précédent."""
    from ..forms import CandidatureBailForm, CotitulairesFormSet, GarantsFormSet

    candidature = get_object_or_404(Candidature.objects.select_related("lot__bien"), jeton=jeton)
    if candidature.statut != Candidature.Statut.RETENUE:
        return redirect("candidature_publique", jeton=jeton)
    lot = candidature.lot
    ferme = bool(candidature.locataire_id)
    deja = candidature.complete_le
    avec_garant = candidature.type_garantie == "garant"
    garants_existants = list(candidature.garants.all())
    cotitulaires_existants = list(candidature.cotitulaires.all())
    vides = {"queryset": candidature.garants.none()}
    fichiers_garants = [bool(g.piece_identite_fichier) for g in garants_existants]
    if request.method == "POST" and not ferme:
        form = CandidatureBailForm(request.POST, instance=candidature)
        garants = GarantsFormSet(request.POST, request.FILES, instance=candidature, prefix="garants",
                                 fichiers_recus=fichiers_garants, **vides)
        cotitulaires = CotitulairesFormSet(request.POST, instance=candidature, prefix="cotitulaires",
                                           queryset=candidature.cotitulaires.none())
        if avec_garant:
            garants.forms[0].empty_permitted = False
        erreurs_pieces = _verifier_pieces(request, PIECES_BAIL)
        if form.is_valid() and (not avec_garant or garants.is_valid()) and cotitulaires.is_valid() and not erreurs_pieces \
                and _coordonnees_distinctes(form, cotitulaires, garants if avec_garant else None):
            candidature = form.save(commit=False)
            candidature.complete_le = timezone.now()
            candidature.save()
            if avec_garant:
                _remplacer(garants, garants_existants, "piece_identite_fichier")
            _remplacer(cotitulaires, cotitulaires_existants)
            _remplacer_pieces(request, candidature, PIECES_BAIL)
            from .. import mails

            if not deja or (candidature.complete_le - deja).total_seconds() > DOUBLE_CLIC:
                mails.dossier_bail_complete(candidature, request, mise_a_jour=bool(deja))
                from .. import notifications

                notifications.candidature_recue(candidature, etape="bail")
            return render(request, "patrimoine/candidature_merci.html", {"candidature": candidature, "lot": lot, "bail": True,
                                                                           "mise_a_jour": bool(deja)})
    else:
        form = CandidatureBailForm(instance=candidature)
        champs_g = ["civilite", "prenom", "nom", "date_naissance", "lieu_naissance", "adresse_rue", "code_postal", "ville",
                    "email", "telephone", "lien", "profession", "revenus_mensuels", "piece_identite_numero"]
        if garants_existants:
            initial = _initial(garants_existants, champs_g)
        else:
            initial = [_garant_etape_1(candidature)] if _garant_etape_1(candidature) else []
        garants = GarantsFormSet(instance=candidature, prefix="garants", initial=initial, fichiers_recus=fichiers_garants, **vides)
        cotitulaires = CotitulairesFormSet(instance=candidature, prefix="cotitulaires", queryset=candidature.cotitulaires.none(),
                                           initial=_initial(cotitulaires_existants, ["civilite", "prenom", "nom", "date_naissance",
                                                                                     "lieu_naissance", "email", "telephone"]))
        erreurs_pieces = {}
    return render(request, "patrimoine/candidature_bail.html", {
        "form": form, "garants": garants, "cotitulaires": cotitulaires, "avec_garant": avec_garant, "fichiers_garants": fichiers_garants,
        "types_pieces": _types_pieces(candidature, PIECES_BAIL, erreurs_pieces), "candidature": candidature, "lot": lot,
        "bien": lot.bien, "ferme": ferme, "deja": deja, "cotitulaire_attendu": bool(candidature.cotitulaire_revenus),
        "champs_societe": ["denomination", "forme_juridique", "siren", "rcs", "siege_rue", "siege_code_postal", "siege_ville"],
    })


@staff_member_required
@require_POST
def creer_bail_candidature(request, pk):
    """Candidat retenu : crée le locataire (avec garants, pièces et autres titulaires), puis ouvre un bail pré-rempli.
    Une seule création : un second clic rouvre le bail pré-rempli avec le même locataire."""
    from urllib.parse import urlencode

    from django.urls import reverse

    c = get_object_or_404(Candidature.objects.select_related("lot__bien"), pk=pk)
    if c.statut != Candidature.Statut.RETENUE:
        messages.warning(request, "Retenez d'abord ce candidat.")
        return redirect("admin:patrimoine_candidature_change", pk)
    nouveau = not c.locataire_id
    locataire = c.creer_locataire()
    autres = c.creer_cotitulaires() if nouveau else []
    if nouveau:
        messages.success(request, f"Locataire {locataire} créé avec ses garants et ses pièces. Vérifiez le bail pré-rempli puis enregistrez.")
    return redirect(reverse("admin:patrimoine_bail_add") + "?" + urlencode(c.valeurs_bail(locataire, autres)))


def texte_premier_loyer(p):
    """« Premier loyer (du 26/12/2026 au 31/12/2026, 6 jours sur 31) : 135,48 € (loyer 116,13 € + charges 19,35 €) »."""
    from ..mails import _montant

    quand = (f"du {p['du']:%d/%m/%Y} au {p['au']:%d/%m/%Y}, {p['jours']} jour{'s' if p['jours'] > 1 else ''} sur {p['nb_jours']}"
             if p["prorata"] else f"mois complet de {p['periode']:%m/%Y}")
    detail = f"loyer {_montant(p['loyer_hc'])} + charges {_montant(p['charges'])}" if p["charges"] else "hors charges"
    return f"Premier loyer ({quand}) : {_montant(p['total'])} ({detail})"


@staff_member_required
@require_POST
def bail_signe_candidature(request, pk):
    """Bouton « Bail signé » du suivi du dossier : la signature (électronique, faite hors de l'appli) est notée sur le bail
    et le premier loyer, au prorata si l'entrée a lieu en cours de mois, est créé tout de suite."""
    from datetime import datetime

    c = get_object_or_404(Candidature, pk=pk)
    bail = c.bail_cree()
    if bail is None:
        messages.warning(request, "Créez et enregistrez d'abord le bail.")
        return redirect("admin:patrimoine_candidature_change", pk)
    try:
        quand = datetime.strptime(request.POST.get("date_signature", ""), "%Y-%m-%d").date()
    except ValueError:
        quand = timezone.localdate()
    p, _ = bail.marquer_signe(quand)
    messages.success(request, f"Bail signé le {quand:%d/%m/%Y}. {texte_premier_loyer(p)}, à demander au locataire. "
                              "Le loyer est créé dans Loyers.")
    return redirect("admin:patrimoine_candidature_change", pk)


@staff_member_required
def photos_zip(request, pk):
    """Toutes les photos du lot dans un fichier zip, numérotées dans l'ordre, prêtes à déposer sur l'annonce."""
    lot = get_object_or_404(Lot, pk=pk)
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as archive:
        for i, photo in enumerate(lot.photos.all(), start=1):
            extension = photo.image.name.rsplit(".", 1)[-1].lower()
            nom = slugify(photo.legende) or "photo"
            with photo.image.open("rb") as f:
                archive.writestr(f"{i:02d}-{nom}.{extension}", f.read())
    response = HttpResponse(tampon.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="photos-{slugify(str(lot))}.zip"'
    return response


@staff_member_required
def preparer_mail_candidature(request, pk):
    """Brouillon .eml mis en forme : Outlook l'ouvre comme un nouveau mail prêt à envoyer (en-tête X-Unsent)."""
    from email.message import EmailMessage as Brouillon
    from email.policy import SMTP

    from .. import mails

    c = get_object_or_404(Candidature.objects.select_related("lot__bien"), pk=pk)
    lien = mails.lien_candidature(c, request)
    brouillon = Brouillon(policy=SMTP)
    brouillon["Subject"] = mails.objet_invitation(c)
    if c.email:
        brouillon["To"] = c.email
    brouillon["X-Unsent"] = "1"
    brouillon.set_content(mails.texte_invitation(c, lien))
    brouillon.add_alternative(mails.html_invitation(c, lien), subtype="html")
    reponse = HttpResponse(brouillon.as_bytes(), content_type="message/rfc822")
    reponse["Content-Disposition"] = f'attachment; filename="invitation-candidature-{c.pk}.eml"'
    return reponse


@staff_member_required
@require_POST
def envoyer_lien_candidature(request, pk):
    from .. import mails

    c = get_object_or_404(Candidature.objects.select_related("lot__bien"), pk=pk)
    email = request.POST.get("email", "").strip() or c.email
    if email and email != c.email:
        c.email = email
        c.save(update_fields=["email"])
    lien = mails.lien_candidature(c, request)
    relance = mails.est_relance(c)  # confirmation déjà envoyée : petit rappel de ce qui est demandé
    if relance:
        texte = mails.texte_relance(c, lien)
        message = (mails.objet_relance(c), texte, None, False, mails.html_texte(texte))
    else:
        message = (mails.objet_invitation(c), mails.texte_invitation(c, lien), None, False, mails.html_invitation(c, lien))
    if not email:
        messages.error(request, "Renseignez d'abord l'e-mail du candidat.")
    elif mails.envoyer([email], *message):
        from django.utils import timezone

        if relance:
            c.relance_le = timezone.now()  # « Relancer le candidat » du suivi du dossier
            c.save(update_fields=["relance_le"])
        elif c.statut == Candidature.Statut.ENVOYEE:
            c.lien_envoye_le = timezone.now()  # le statut passe de « Lien à envoyer » à « Lien envoyé »
            c.save(update_fields=["lien_envoye_le"])
        messages.success(request, f"Relance envoyée à {email}." if relance else f"Lien envoyé à {email}.")
    else:
        messages.error(request, "Le mail n'est pas parti : vérifiez les Paramètres › Mails (adresse et mot de passe d'application).")
    return redirect("admin:patrimoine_candidature_change", pk)


@staff_member_required
@require_POST
def lien_candidature_envoye(request, pk):
    """« Marquer comme envoyé » : lien envoyé hors de l'appli (Outlook, SMS, Leboncoin…), que l'appli ne peut pas voir."""
    from django.utils import timezone

    c = get_object_or_404(Candidature, pk=pk)
    if not c.lien_envoye_le:
        c.lien_envoye_le = timezone.now()
        c.save(update_fields=["lien_envoye_le"])
    messages.success(request, "Lien noté comme envoyé au candidat.")
    return redirect("admin:patrimoine_candidature_change", pk)


@staff_member_required
def annonce_pdf(request, pk):
    """Annonce en PDF : titre, chiffres clés, photos du lot et texte (pour l'imprimer ou l'envoyer)."""
    from pathlib import Path

    from ..models import Annonce

    a = get_object_or_404(Annonce.objects.select_related("lot__bien"), pk=pk)
    photos = [Path(p.image.path).as_uri() for p in a.lot.photos.all()[:7] if p.image and Path(p.image.path).exists()]
    html = render_to_string("patrimoine/annonce_pdf.html", {"a": a, "lot": a.lot, "bien": a.lot.bien, "photos": photos})
    return _pdf(html, f"annonce {a.lot.bien.ville or a.lot}")


@staff_member_required
@require_POST
def lot_dpe_ademe(request, pk):
    """Complète la fiche du lot depuis la base de l'ADEME : classes énergie et GES, date et fin de validité du DPE."""
    from .. import dpe

    lot = get_object_or_404(Lot, pk=pk)
    retour = redirect("admin:patrimoine_lot_change", lot.pk)
    numero = dpe.normaliser_numero(request.POST.get("numero_dpe") or lot.numero_dpe)
    if not dpe.numero_valide(numero):
        messages.error(request, "Saisissez d'abord le n° du DPE (13 caractères, ex. 2369E0123456X), puis recommencez.")
        return retour
    try:
        fiche = dpe.chercher(numero)
    except dpe.DpeIndisponible as e:
        messages.error(request, f"{e} {dpe.lien_observatoire(numero)}")
        return retour
    if not fiche:
        messages.error(request, f"Le DPE n° {numero} est introuvable dans la base de l'ADEME. Vérifiez le numéro.")
        return retour
    lot.numero_dpe = numero
    if fiche["classe"] in dpe.CLASSES:
        lot.classe_dpe = fiche["classe"]
    if fiche["ges"] in dpe.CLASSES:
        lot.classe_ges = fiche["ges"]
    for champ, cle in (("date_dpe", "date_etablissement"), ("fin_validite_dpe", "date_fin_validite")):
        try:
            setattr(lot, champ, date.fromisoformat(fiche[cle]))
        except ValueError:
            pass
    lot.save(update_fields=["numero_dpe", "classe_dpe", "classe_ges", "date_dpe", "fin_validite_dpe"])
    fin = lot.dpe_fin_validite
    messages.success(request, f"DPE n° {numero} trouvé : classe {lot.classe_dpe or '?'}, GES {lot.classe_ges or '?'}"
                              + (f", valable jusqu'au {fin:%d/%m/%Y}." if fin else "."))
    return retour
