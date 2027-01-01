"""Signature électronique du bail dans l'appli (signature « simple » au sens du règlement eIDAS, art. 1366-1367 du Code civil).

Parcours : le bailleur choisit son modèle de bail, signe au doigt et envoie. Chaque locataire reçoit un lien personnel, chaque
garant un lien vers l'acte de cautionnement (signé à part, mention recopiée de sa main au clavier, art. 2297 du Code civil),
avec le bail à lire. Chacun demande un code (SMS si réglé, sinon mail), le tape, puis signe. Quand tout le monde a signé,
l'appli ajoute au PDF une page de signatures et le fichier de preuve (journal horodaté, adresses IP, empreintes SHA-256),
envoie à chacun son exemplaire et note le bail comme signé (premier loyer créé)."""
import difflib
import hashlib
import hmac
import io
import re
import secrets
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from . import mails, sms
from .models import DemandeSignature, DocumentLocataire, EvenementSignature, ModeleDocument, Signataire

VALIDITE_CODE = timedelta(minutes=15)
VALIDITE_CODE_TAPE = timedelta(minutes=30)  # après le bon code, temps laissé pour lire et signer
ESSAIS_CODE = 5
ATTENTE_RENVOI = timedelta(seconds=60)
TYPES_BAIL = ("bail_nu", "bail_meuble", "bail_garage", "bail_societe")
PREFIXE_SIGNATURE = "data:image/png;base64,"


class Refus(Exception):
    """Action impossible : le message est montré tel quel à la personne."""


# --- documents ---------------------------------------------------------------------------------------------------------

def modeles_bail(bail):
    """Modèles Word de bail actifs adaptés à ce bail (nu, meublé, garage, société), le plus récent d'abord."""
    return [m for m in ModeleDocument.objects.filter(actif=True, type__in=TYPES_BAIL).order_by("-modifie_le") if m.convient(bail)]


def pdf_bail(bail, modele):
    from . import champs
    from .annexes_bail import adaptateur
    from .pdf_word import docx_en_pdf
    from .word import remplir_docx

    with modele.fichier.open("rb") as f:
        contenu = remplir_docx(f, champs.valeurs(bail), adapter=adaptateur(bail))
    return docx_en_pdf(contenu)


def pdfs_caution(bail):
    """[(titre, pdf, [garants])] : avec le modèle Word d'acte de cautionnement, un acte pour tous les garants ;
    sans modèle, l'acte de l'appli, un par garant."""
    from . import champs
    from .caution import adaptateur_caution
    from .documents import duree_texte
    from .pdf_word import docx_en_pdf
    from .views.communs import _contexte_bail
    from .word import remplir_docx

    garants = list(bail.garants.select_related("locataire"))
    if not garants:
        return []
    modele = ModeleDocument.objects.filter(type=ModeleDocument.Type.CAUTION, actif=True).order_by("-modifie_le").first()
    if modele:
        with modele.fichier.open("rb") as f:
            contenu = remplir_docx(f, champs.valeurs(bail), adapter=adaptateur_caution(garants))
        return [("Acte de cautionnement", docx_en_pdf(contenu), garants)]
    from weasyprint import HTML

    actes = []
    for g in garants:
        contexte = _contexte_bail(bail)
        contexte.update(g=g, montant=g.montant_garanti(), duree_texte=duree_texte(bail))
        pdf = HTML(string=render_to_string("patrimoine/acte_cautionnement.html", contexte)).write_pdf()
        actes.append((f"Acte de cautionnement – {g}", pdf, [g]))
    return actes


def empreinte(contenu):
    return hashlib.sha256(contenu).hexdigest()


def _montant(m):
    texte = f"{m:,.2f}".replace(",", " ").replace(".", ",")
    return texte[:-3] if texte.endswith(",00") else texte


def mention_caution(garant):
    """Mention que le garant recopie lui-même (art. 2297 du Code civil) : montant en lettres et en chiffres."""
    from .champs import euros_en_lettres

    bail = garant.bail
    proprietaire = bail.lot.bien.proprietaire
    montant = garant.montant_garanti()
    locataire = str(garant.locataire) if garant.locataire_id else ", ".join(str(l) for l in bail.locataires.all())
    duree = f"pour une durée de {garant.duree_mois} mois" if garant.duree_mois else "pour une durée indéterminée"
    texte = (f"Je m'engage en qualité de caution à payer à {proprietaire.nom_bailleur} ce que lui doit {locataire} en cas de "
             f"défaillance de celui-ci, dans la limite de la somme de {euros_en_lettres(montant)} ({_montant(montant)} €) "
             f"couvrant le paiement du principal et des accessoires, {duree}.")
    if garant.type_caution == "solidaire":
        texte += " Je reconnais ne pouvoir exiger du bailleur qu'il poursuive d'abord le locataire ou l'une des autres cautions."
    return texte


def _normaliser(texte):
    texte = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", texte).strip()


def mention_conforme(tapee, attendue):
    """La mention tapée reprend celle demandée (petites fautes de frappe tolérées), montant en chiffres compris."""
    a, b = _normaliser(tapee), _normaliser(attendue)
    chiffres = re.findall(r"\d+", b)
    return bool(a) and all(c in a.split() for c in chiffres) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.9


# --- création ----------------------------------------------------------------------------------------------------------

def adresse_ip(request):
    """Adresse ajoutée par Caddy (la dernière de X-Forwarded-For), comme pour la protection de la connexion."""
    from .connexion_protegee import adresse_ip as ip_de

    return ip_de(request) or None


def _trace(demande, quoi, request=None, signataire=None):
    EvenementSignature.objects.create(demande=demande, signataire=signataire, quoi=quoi[:300],
                                      adresse_ip=adresse_ip(request) if request else None)


def signature_valide(donnees):
    return isinstance(donnees, str) and donnees.startswith(PREFIXE_SIGNATURE) and 200 < len(donnees) < 400_000


def manquants(bail, avec_caution=True):
    """Ce qui empêche l'envoi : adresse mail absente ou partagée (chacun doit avoir la sienne, c'est elle qui l'identifie)."""
    erreurs, vues = [], {}
    personnes = [("locataire", l) for l in bail.locataires.all()]
    if avec_caution:
        personnes += [("garant", g) for g in bail.garants.all()]
    if not personnes or not any(r == "locataire" for r, _ in personnes):
        erreurs.append("Ajoutez d'abord le locataire au bail.")
    for role, p in personnes:
        email = (p.email or "").strip().lower()
        if not email:
            erreurs.append(f"Adresse e-mail manquante pour {p} ({role}) : complétez sa fiche.")
        elif email in vues:
            erreurs.append(f"{p} et {vues[email]} ont la même adresse e-mail : chacun doit avoir la sienne.")
        else:
            vues[email] = p
    return erreurs


@transaction.atomic
def creer(bail, modele, signature_bailleur, nom_bailleur, request, avec_caution=True):
    """Crée la demande du bail (et des actes de cautionnement), avec la signature du bailleur déjà posée. Renvoie les demandes."""
    if not signature_valide(signature_bailleur):
        raise Refus("Signez dans le cadre avant d'envoyer.")
    erreurs = manquants(bail, avec_caution)
    if erreurs:
        raise Refus(" ".join(erreurs))
    if DemandeSignature.objects.filter(bail=bail, statut=DemandeSignature.Statut.EN_COURS).exists():
        raise Refus("Une signature est déjà en cours pour ce bail : annulez-la d'abord pour en envoyer une nouvelle.")
    groupe = secrets.token_hex(12)
    maintenant = timezone.now()
    ip, navigateur = adresse_ip(request), request.META.get("HTTP_USER_AGENT", "")[:300]
    locataires = list(bail.locataires.all())
    documents = [(DemandeSignature.Document.BAIL, f"Bail – {bail.lot.designation}", pdf_bail(bail, modele), [])]
    if avec_caution:
        documents += [(DemandeSignature.Document.CAUTION, f"{titre} – {bail.lot.designation}", pdf, garants)
                      for titre, pdf, garants in pdfs_caution(bail)]
    demandes = []
    for type_doc, titre, pdf, garants in documents:
        if not pdf:
            raise Refus("Le document n'a pas pu être converti en PDF : vérifiez le modèle Word.")
        d = DemandeSignature(bail=bail, document=type_doc, titre=titre[:200], groupe=groupe, empreinte=empreinte(pdf))
        d.pdf.save(f"{slugify(titre)[:80]}.pdf", ContentFile(pdf), save=False)
        d.save()
        _trace(d, f"Document créé à partir du modèle « {modele.nom} »" if type_doc == "bail" else "Acte de cautionnement créé", request)
        Signataire.objects.create(demande=d, role=Signataire.Role.BAILLEUR, nom=nom_bailleur[:200], ordre=0,
                                  email=(mails.reglage().adresse if mails.reglage() else ""), signature=signature_bailleur,
                                  signe_le=maintenant, adresse_ip=ip, navigateur=navigateur)
        _trace(d, f"Signé par le bailleur ({nom_bailleur}) depuis son compte connecté ({request.user.get_username()})", request)
        if type_doc == "bail":
            for i, l in enumerate(locataires, start=1):
                Signataire.objects.create(demande=d, role=Signataire.Role.LOCATAIRE, nom=str(l)[:200], email=l.email.strip(),
                                          telephone=l.telephone, locataire=l, ordre=i)
        else:
            for i, g in enumerate(garants, start=1):
                Signataire.objects.create(demande=d, role=Signataire.Role.GARANT, nom=str(g)[:200], email=g.email.strip(),
                                          telephone=g.telephone, garant=g, ordre=i)
        demandes.append(d)
    return demandes


# --- liens et mails ----------------------------------------------------------------------------------------------------

def _absolue(url, request):
    """Adresse complète : depuis la page ouverte, ou (tâche du jour, sans page) depuis le nom du site."""
    if request is not None:
        return request.build_absolute_uri(url)
    from .management.commands.rappels_par_mail import adresse_du_site

    return adresse_du_site() + url


def lien(signataire, request, nom="signature_publique"):
    """Adresse publique du signataire ; dans un espace séparé, précédée de /e/<n>/ (comme le lien de candidature)."""
    from espaces.aiguillage import actif

    url, espace = reverse(nom, args=[signataire.jeton]), actif()
    if espace is not None and not url.startswith(f"/e/{espace}/"):
        url = f"/e/{espace}{url}"
    return _absolue(url, request)


def _bailleur(demande):
    return demande.signataires.filter(role=Signataire.Role.BAILLEUR).first()


def _signature_mail():
    r = mails.reglage()
    return (r.nom_expediteur or "").strip() if r else ""


def inviter(signataire, request, relance=False):
    d = signataire.demande
    if not d.en_cours or signataire.a_signe or not signataire.email:
        return False
    bailleur = _bailleur(d)
    quoi = "le bail" if d.document == "bail" else "l'acte de cautionnement"
    debut = "Petit rappel : il vous reste à signer" if relance else "vous invite à signer"
    texte = (f"Bonjour,\n\n{bailleur.nom if bailleur else 'Le bailleur'} {debut} électroniquement {quoi} du logement "
             f"{d.bail.lot.designation}, {d.bail.lot.bien.adresse} {d.bail.lot.bien.code_postal} {d.bail.lot.bien.ville}.\n\n"
             f"Ouvrez ce lien personnel pour lire le document et le signer :\n{lien(signataire, request)}\n\n"
             "Un code de confirmation vous sera envoyé au moment de signer. Ce lien vous est réservé : ne le transférez pas.\n\n"
             f"Bien cordialement.\n\n{_signature_mail()}").rstrip()
    objet = f"{'Rappel – ' if relance else ''}À signer : {'bail' if d.document == 'bail' else 'acte de cautionnement'} – {d.bail.lot.designation}"
    if mails.envoyer([signataire.email], objet, texte, html=mails.html_texte(texte)):
        if relance:
            signataire.relances, signataire.relance_le = signataire.relances + 1, timezone.now()
            signataire.save(update_fields=["relances", "relance_le"])
            _trace(d, f"Relance automatique n° {signataire.relances} envoyée à {signataire.nom} ({signataire.email})", request, signataire)
        else:
            signataire.invite_le = timezone.now()
            signataire.save(update_fields=["invite_le"])
            _trace(d, f"Invitation envoyée à {signataire.nom} ({signataire.email})", request, signataire)
        return True
    return False


def relancer(aujourdhui=None):
    """Tâche du jour : relance ceux qui n'ont pas signé (Paramètres › Signature électronique), puis, une fois les relances
    épuisées et un intervalle passé sans signature, prévient le bailleur une fois. Renvoie (relances envoyées, alertes)."""
    from .models import ReglageSignature

    reglage = ReglageSignature.actuel()
    aujourdhui = aujourdhui or timezone.localdate()
    envoyees, alertes = 0, 0
    if not reglage.relances_actives:
        return envoyees, alertes
    for d in DemandeSignature.objects.filter(statut=DemandeSignature.Statut.EN_COURS, relances_actives=True).select_related("bail__lot__bien"):
        attente = [s for s in d.signataires.exclude(role=Signataire.Role.BAILLEUR) if not s.a_signe and s.invite_le]
        avant = envoyees
        for s in attente:
            if s.relances >= reglage.relances_max:
                continue
            depuis = timezone.localdate(s.relance_le or s.invite_le)
            delai = reglage.premiere_relance_jours if s.relances == 0 else reglage.intervalle_jours
            if (aujourdhui - depuis).days >= delai and inviter(s, None, relance=True):
                envoyees += 1
        if attente and envoyees == avant and not d.alerte_le and all(s.relances >= reglage.relances_max for s in attente):
            derniere = max(timezone.localdate(s.relance_le or s.invite_le) for s in attente)
            if (aujourdhui - derniere).days >= reglage.intervalle_jours and _alerter_bailleur(d, attente):
                alertes += 1
    return envoyees, alertes


def _alerter_bailleur(demande, attente):
    r = mails.reglage()
    if not r or not r.adresse:
        return False
    suivi = _absolue(reverse("signature_suivi", args=[demande.bail_id]), None)
    noms = ", ".join(f"{s.nom} ({s.email})" for s in attente)
    n = max(s.relances for s in attente)
    texte = (f"Bonjour,\n\n« {demande.titre} » attend toujours la signature de : {noms}, malgré {n} relance{'s' if n > 1 else ''}. "
             f"Les relances automatiques s'arrêtent là.\n\nVous pouvez renvoyer le lien à la main ou annuler la "
             f"signature depuis le suivi :\n{suivi}").rstrip()
    if mails.envoyer([r.adresse], f"Signature en attente – {demande.bail.lot.designation}", texte, html=mails.html_texte(texte)):
        demande.alerte_le = timezone.now()
        demande.save(update_fields=["alerte_le"])
        _trace(demande, "Bailleur prévenu : toujours pas signé après la dernière relance")
        return True
    return False


def inviter_tous(demandes, request):
    """Renvoie (envoyés, non partis)."""
    envoyes, rates = [], []
    for d in demandes:
        for s in d.signataires.exclude(role=Signataire.Role.BAILLEUR):
            (envoyes if inviter(s, request) else rates).append(s)
    return envoyes, rates


# --- code de confirmation ----------------------------------------------------------------------------------------------

def _empreinte_code(signataire, code):
    return hmac.new(settings.SECRET_KEY.encode(), f"{signataire.jeton}:{code}".encode(), hashlib.sha256).hexdigest()


def _masquer_mail(email):
    nom, _, domaine = email.partition("@")
    return f"{nom[:2]}•••@{domaine}"


def canal_sms_possible(signataire):
    return sms.actif() and bool(sms.numero_international(signataire.telephone))


def envoyer_code(signataire, request, par_mail=False):
    """Envoie un code à 6 chiffres : par SMS si un fournisseur est réglé et le portable connu, sinon (ou si demandé) par mail.
    Renvoie le texte à afficher (« Code envoyé par SMS au +33 6 •• •• 78 »)."""
    d = signataire.demande
    if not d.en_cours or signataire.a_signe:
        raise Refus("Ce document n'est plus à signer.")
    maintenant = timezone.now()
    if signataire.code_envoye_le and maintenant - signataire.code_envoye_le < ATTENTE_RENVOI:
        raise Refus("Un code vient de partir : attendez une minute avant d'en demander un autre.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    texte_sms = f"Kozilou : votre code de signature est {code}. Il est valable 15 minutes. Ne le communiquez à personne."
    canal = ""
    if not par_mail and canal_sms_possible(signataire) and sms.envoyer(signataire.telephone, texte_sms):
        canal, destination = "sms", sms.masquer(sms.numero_international(signataire.telephone))
    elif signataire.email:
        texte = (f"Bonjour,\n\nVotre code pour signer « {d.titre} » : {code}\n\nIl est valable 15 minutes. "
                 "Si vous n'avez rien demandé, ignorez ce message.").rstrip()
        if mails.envoyer([signataire.email], f"Votre code de signature : {code}", texte, html=mails.html_texte(texte)):
            canal, destination = "mail", _masquer_mail(signataire.email)
    if not canal:
        raise Refus("Le code n'a pas pu partir. Réessayez dans un instant ou prévenez le bailleur.")
    signataire.code_empreinte, signataire.code_envoye_le, signataire.code_essais = _empreinte_code(signataire, code), maintenant, 0
    signataire.code_canal, signataire.code_destination, signataire.code_valide_le = canal, destination, None
    signataire.save(update_fields=["code_empreinte", "code_envoye_le", "code_essais", "code_canal", "code_destination", "code_valide_le"])
    _trace(d, f"Code envoyé par {'SMS' if canal == 'sms' else 'mail'} à {destination}", request, signataire)
    return f"Code envoyé par {'SMS au' if canal == 'sms' else 'mail à'} {destination}."


def verifier_code(signataire, code, request):
    d = signataire.demande
    code = re.sub(r"\D", "", code or "")
    if not signataire.code_empreinte or not signataire.code_envoye_le:
        raise Refus("Demandez d'abord votre code.")
    if timezone.now() - signataire.code_envoye_le > VALIDITE_CODE:
        raise Refus("Ce code a expiré : demandez-en un nouveau.")
    if signataire.code_essais >= ESSAIS_CODE:
        raise Refus("Trop d'essais : demandez un nouveau code.")
    if not hmac.compare_digest(_empreinte_code(signataire, code), signataire.code_empreinte):
        signataire.code_essais += 1
        signataire.save(update_fields=["code_essais"])
        _trace(d, "Code erroné", request, signataire)
        reste = ESSAIS_CODE - signataire.code_essais
        raise Refus(f"Code incorrect. {reste} essai{'s' if reste > 1 else ''} restant{'s' if reste > 1 else ''}." if reste
                    else "Code incorrect. Demandez un nouveau code.")
    signataire.code_valide_le = timezone.now()
    signataire.save(update_fields=["code_valide_le"])
    _trace(d, f"Code confirmé (reçu par {'SMS' if signataire.code_canal == 'sms' else 'mail'})", request, signataire)


def code_confirme(signataire):
    return bool(signataire.code_valide_le) and timezone.now() - signataire.code_valide_le <= VALIDITE_CODE_TAPE


# --- signature ---------------------------------------------------------------------------------------------------------

def signer(signataire, image, mention, lu, request):
    d = signataire.demande
    if not d.en_cours or signataire.a_signe:
        raise Refus("Ce document n'est plus à signer.")
    if not code_confirme(signataire):
        raise Refus("Confirmez d'abord le code reçu (il reste valable 30 minutes après l'avoir tapé).")
    if not lu:
        raise Refus("Cochez la case pour confirmer que vous avez lu le document.")
    if signataire.role == Signataire.Role.GARANT and signataire.garant_id:
        if not mention_conforme(mention, mention_caution(signataire.garant)):
            raise Refus("Recopiez la mention telle qu'elle est écrite, montant compris : c'est elle qui vous engage comme caution.")
        signataire.mention = mention.strip()[:3000]
    if not signature_valide(image):
        raise Refus("Signez dans le cadre avant de valider.")
    signataire.signature, signataire.signe_le = image, timezone.now()
    signataire.adresse_ip, signataire.navigateur = adresse_ip(request), request.META.get("HTTP_USER_AGENT", "")[:300]
    signataire.save(update_fields=["mention", "signature", "signe_le", "adresse_ip", "navigateur"])
    _trace(d, f"Signé par {signataire.nom} ({signataire.get_role_display().lower()})", request, signataire)
    if not d.signataires.filter(signe_le__isnull=True).exists():
        finaliser(d)
        terminer_groupe(d.groupe, request)


def _image_pour_pdf(donnees):
    return donnees if signature_valide(donnees) else ""


def page_preuve(demande):
    """Page(s) ajoutée(s) à la fin du PDF : signatures, puis fichier de preuve (journal horodaté)."""
    from weasyprint import HTML

    signataires = list(demande.signataires.all())
    for s in signataires:
        s.image = _image_pour_pdf(s.signature)
    contexte = {"d": demande, "bail": demande.bail, "signataires": signataires, "evenements": demande.evenements.select_related("signataire"),
                "maintenant": timezone.now()}
    return HTML(string=render_to_string("patrimoine/signature_preuve_pdf.html", contexte)).write_pdf()


def finaliser(demande):
    """Document signé = PDF d'origine (inchangé) + pages de signatures et de preuve ; empreinte notée ; bail noté signé."""
    from pypdf import PdfReader, PdfWriter

    with demande.pdf.open("rb") as f:
        origine = f.read()
    if empreinte(origine) != demande.empreinte:
        raise Refus("Le document à signer a été modifié depuis l'envoi : signature arrêtée.")
    maintenant = timezone.now()
    demande.statut, demande.termine_le = DemandeSignature.Statut.SIGNE, maintenant
    demande.save(update_fields=["statut", "termine_le"])
    _trace(demande, f"Toutes les signatures sont réunies sur le document d'origine (empreinte SHA-256 {demande.empreinte})")
    ecrivain = PdfWriter()
    for source in (origine, page_preuve(demande)):
        for page in PdfReader(io.BytesIO(source)).pages:
            ecrivain.add_page(page)
    ecrivain.add_metadata({"/Title": demande.titre, "/Subject": f"Document signé électroniquement – empreinte d'origine {demande.empreinte}"})
    tampon = io.BytesIO()
    ecrivain.write(tampon)
    final = tampon.getvalue()
    demande.pdf_signe.save(f"{slugify(demande.titre)[:80]}-signe.pdf", ContentFile(final), save=False)
    demande.empreinte_signee = empreinte(final)
    demande.save(update_fields=["pdf_signe", "empreinte_signee"])
    bail = demande.bail
    for s in demande.signataires.exclude(role=Signataire.Role.BAILLEUR):
        locataire = s.locataire or (s.garant.locataire if s.garant_id and s.garant.locataire_id else None)
        if locataire and not DocumentLocataire.objects.filter(locataire=locataire, titre=demande.titre[:150]).exists():
            DocumentLocataire.objects.create(
                locataire=locataire, type=DocumentLocataire.Type.BAIL if demande.document == "bail" else DocumentLocataire.Type.CAUTION,
                titre=demande.titre[:150], fichier=ContentFile(final, name=f"{slugify(demande.titre)[:80]}-signe.pdf"),
                date=timezone.localdate())
    if demande.document == DemandeSignature.Document.BAIL and not bail.signe_le:
        bail.marquer_signe(timezone.localdate())
    return final


def integre(demande):
    """Le PDF signé conservé a toujours l'empreinte notée à la signature."""
    if not demande.pdf_signe:
        return None
    with demande.pdf_signe.open("rb") as f:
        return empreinte(f.read()) == demande.empreinte_signee


def terminer_groupe(groupe, request):
    """Quand tous les documents envoyés ensemble sont signés : chacun reçoit ses exemplaires, avec les annexes du bail.
    Les garants reçoivent aussi le bail signé (art. 22-1 de la loi de 1989)."""
    demandes = list(DemandeSignature.objects.filter(groupe=groupe).exclude(statut=DemandeSignature.Statut.ANNULE).select_related("bail"))
    if not demandes or any(d.statut != DemandeSignature.Statut.SIGNE for d in demandes) or all(d.envoye_le for d in demandes):
        return False
    return envoyer_exemplaires(demandes, request)


def _pieces(demande):
    with demande.pdf_signe.open("rb") as f:
        return (f"{slugify(demande.titre)[:80]}-signe.pdf", f.read(), "application/pdf")


def _annexes(bail):
    from .annexes_bail import annexes_cochees, ouvrir_piece_dpe, pieces_dpe_du_lot

    pieces = []
    ouvertures = [a.ouvrir for a in annexes_cochees(bail)]
    ouvertures += [lambda c=champ: ouvrir_piece_dpe(bail.lot, c) for champ, _ in pieces_dpe_du_lot(bail)]
    for ouvrir in ouvertures:
        ouvert = ouvrir()
        if ouvert:
            f, nom = ouvert
            with f:
                pieces.append((nom, f.read(), "application/octet-stream"))
    return pieces


def envoyer_exemplaires(demandes, request):
    bail_signe = next((d for d in demandes if d.document == "bail"), None)
    bail = demandes[0].bail
    annexes = _annexes(bail)
    destinataires = {}  # adresse → (nom, [pièces])
    for d in demandes:
        piece = _pieces(d)
        for s in d.signataires.exclude(role=Signataire.Role.BAILLEUR):
            nom, pieces = destinataires.setdefault(s.email.lower(), (s.nom, []))
            pieces.append(piece)
            if s.role == Signataire.Role.GARANT and bail_signe and bail_signe is not d:
                pieces.append(_pieces(bail_signe))
    tout_bien = True
    for adresse, (nom, pieces) in destinataires.items():
        texte = (f"Bonjour,\n\nTout le monde a signé. Vous trouverez ci-joint votre exemplaire signé"
                 f"{' et les annexes du bail' if annexes else ''}, pour le logement {bail.lot.designation}.\n\n"
                 "Chaque document signé se termine par une page de signatures et un fichier de preuve (dates, heures et empreinte "
                 "du document). Gardez ce mail.\n\n"
                 f"Bien cordialement.\n\n{_signature_mail()}").rstrip()
        uniques = list({p[0]: p for p in pieces + annexes}.values())
        tout_bien &= mails.envoyer([adresse], f"Documents signés – {bail.lot.designation}", texte, html=mails.html_texte(texte),
                                   pieces_jointes=uniques)
    r = mails.reglage()
    if r and r.adresse:
        texte = (f"Toutes les signatures sont réunies pour le logement {bail.lot.designation}. Les exemplaires signés sont joints "
                 "et rangés sur la fiche de chaque locataire (onglet Documents).")
        mails.envoyer([r.adresse], f"Signé par tous – {bail.lot.designation}", texte, pieces_jointes=[_pieces(d) for d in demandes] + annexes)
    if tout_bien:
        maintenant = timezone.now()
        for d in demandes:
            d.envoye_le = maintenant
            d.save(update_fields=["envoye_le"])
            _trace(d, "Exemplaires signés envoyés par mail à chaque signataire", request)
    return tout_bien


def annuler(groupe, request):
    n = 0
    for d in DemandeSignature.objects.filter(groupe=groupe, statut=DemandeSignature.Statut.EN_COURS):
        d.statut = DemandeSignature.Statut.ANNULE
        d.save(update_fields=["statut"])
        _trace(d, f"Signature annulée par le bailleur ({request.user.get_username()})", request)
        n += 1
    return n


def etat_bail(bail):
    """Pour la fiche du bail : dernière signature (en cours ou terminée) et son avancement."""
    d = bail.demandes_signature.exclude(statut=DemandeSignature.Statut.ANNULE).order_by("-cree_le").first()
    if not d:
        return None
    groupe = list(DemandeSignature.objects.filter(groupe=d.groupe).prefetch_related("signataires"))
    signataires = [s for g in groupe for s in g.signataires.all()]
    return {"demande": d, "en_cours": any(g.en_cours for g in groupe), "faits": sum(1 for s in signataires if s.a_signe),
            "total": len(signataires), "termine_le": max((g.termine_le for g in groupe if g.termine_le), default=None)}

