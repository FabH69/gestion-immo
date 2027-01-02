"""Envoi des mails : par le compte Gmail réglé dans Paramètres › Mails (smtp.gmail.com, autorisé par PythonAnywhere),
ou, sur le VPS, par le serveur SMTP du domaine (Brevo, réglages MAIL_SMTP_* dans /etc/kozilou/env)."""
import logging

from django.core.mail import EmailMultiAlternatives, get_connection
from django.utils import timezone
from django.utils.html import escape

journal = logging.getLogger(__name__)


def reglage():
    from .models import ParametresMail

    return ParametresMail.objects.filter(pk=1).first()


def par_smtp_du_domaine():
    """True quand les mails partent par le serveur SMTP du domaine (Brevo) et non par Gmail."""
    from django.conf import settings

    return bool(getattr(settings, "MAIL_SMTP_HOTE", "") and getattr(settings, "MAIL_ADRESSE_ENVOI", ""))


def envoyer(destinataires, sujet, texte, reglage_mail=None, lever=False, html=None, pieces_jointes=(), copie=(), repondre_a=None, nom_expediteur=None):
    """Envoie un mail texte (et sa version mise en forme si html) ; renvoie True si parti. Sans réglage, ne fait rien.
    copie : adresses en copie cachée (ex. le bailleur, pour garder une trace des envois automatiques).
    nom_expediteur : nom affiché à la place de celui de Paramètres › Mails (ex. « Contact Kozilou »).
    repondre_a : adresse de réponse à la place de celle de Paramètres › Mails (ex. le visiteur du formulaire de contact)."""
    r = reglage_mail or reglage()
    if not r:
        return False
    from django.conf import settings

    from . import base_essai

    backend = getattr(settings, "ENVOI_MAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
    if base_essai.en_essai():  # mode test : aucun mail ne part vraiment
        backend = "django.core.mail.backends.locmem.EmailBackend"
    if par_smtp_du_domaine():
        connexion = get_connection(backend, host=settings.MAIL_SMTP_HOTE, port=settings.MAIL_SMTP_PORT, use_tls=True,
                                   username=settings.MAIL_SMTP_IDENTIFIANT, password=settings.MAIL_SMTP_MOT_DE_PASSE, timeout=20)
        adresse_envoi = settings.MAIL_ADRESSE_ENVOI
    else:
        connexion = get_connection(backend, host="smtp.gmail.com", port=587, use_tls=True,
                                   username=r.adresse, password=r.mot_de_passe, timeout=20)
        adresse_envoi = r.adresse
    nom = nom_expediteur or r.nom_expediteur
    expediteur = f"{nom} <{adresse_envoi}>" if nom else adresse_envoi
    message = EmailMultiAlternatives(sujet, texte, expediteur, [d for d in destinataires if d], reply_to=[repondre_a or r.adresse],
                                     bcc=[c for c in copie if c], connection=connexion)
    if html:
        message.attach_alternative(html, "text/html")
    for nom, contenu, type_mime in pieces_jointes:
        message.attach(nom, contenu, type_mime)
    try:
        message.send()
        return True
    except Exception:
        journal.exception("Envoi du mail impossible : %s", sujet)
        if lever:
            raise
        return False


def lien_candidature(candidature, request):
    from django.urls import reverse

    from espaces.aiguillage import actif

    nom = "candidature_bail" if candidature.statut == "retenue" else "candidature_publique"
    url, espace = reverse(nom, args=[candidature.jeton]), actif()
    if espace is not None and not url.startswith(f"/e/{espace}/"):
        url = f"/e/{espace}{url}"  # espace séparé : le lien public dit dans quel espace chercher la candidature
    return request.build_absolute_uri(url)


def objet_invitation(candidature):
    if candidature.statut == "retenue":
        return f"Votre dossier est retenu – {candidature.lot.designation}"
    return f"Votre dossier de location – {candidature.lot.designation}"


def _paragraphes_invitation(candidature):
    """Texte du mail selon l'étape : 1re (étude du dossier) ou 2e (candidat retenu, éléments du bail)."""
    if candidature.statut == "retenue":
        return ("Bonne nouvelle : votre candidature est retenue. Pour préparer le bail, je vous invite à compléter votre dossier "
                "en ligne (date et lieu de naissance, adresse actuelle, deuxième titulaire du bail, garants, attestation d'assurance) :",
                "Compléter mon dossier de bail")
    return ("Afin d'étudier votre candidature, je vous invite à compléter votre dossier en ligne "
            "et à y déposer vos justificatifs (pièce d'identité, justificatifs de revenus, etc.) :", "Compléter mon dossier")


def _signature():
    r = reglage()
    return (r.nom_expediteur if r and r.nom_expediteur else "").strip()


def texte_invitation(candidature, url):
    """Version texte du mail d'invitation (rédigée comme un vrai message, pour ne pas finir en spam)."""
    lot = candidature.lot
    bonjour = f"Bonjour {candidature.prenom}," if candidature.prenom else "Bonjour,"
    adresse = ", ".join(x for x in [lot.bien.adresse, lot.bien.ville] if x)
    signature = _signature()
    texte, _ = _paragraphes_invitation(candidature)
    return (f"{bonjour}\n\n"
            f"Merci pour l'intérêt que vous portez au logement {lot.designation}"
            f"{f' situé {adresse}' if adresse else ''}.\n\n"
            f"{texte}\n\n"
            f"{url}\n\n"
            "Ce lien vous est personnel. Si vous avez la moindre question, il vous suffit de répondre à ce message.\n\n"
            f"Bien cordialement,\n{signature}").rstrip()


def html_invitation(candidature, url):
    """Version mise en forme du même mail, avec un bouton."""
    lot = candidature.lot
    bonjour = f"Bonjour {escape(candidature.prenom)}," if candidature.prenom else "Bonjour,"
    adresse = ", ".join(x for x in [lot.bien.adresse, lot.bien.ville] if x)
    situe = f" situé {escape(adresse)}" if adresse else ""
    signature = escape(_signature())
    lien = escape(url)
    texte, bouton = _paragraphes_invitation(candidature)
    texte = escape(texte.rstrip(" :"))
    return f"""<!doctype html><html lang="fr"><body style="font-family:Arial,Helvetica,sans-serif;font-size:15px;color:#222;line-height:1.5">
<p>{bonjour}</p>
<p>Merci pour l'intérêt que vous portez au logement <strong>{escape(lot.designation)}</strong>{situe}.</p>
<p>{texte}.</p>
<p style="margin:24px 0"><a href="{lien}" style="background:#1f5f5b;color:#fff;padding:12px 22px;border-radius:6px;text-decoration:none;font-weight:bold">{bouton}</a></p>
<p style="font-size:13px;color:#555">Si le bouton ne fonctionne pas, copiez ce lien dans votre navigateur :<br><a href="{lien}">{lien}</a></p>
<p>Ce lien vous est personnel. Si vous avez la moindre question, il vous suffit de répondre à ce message.</p>
<p>Bien cordialement,<br>{signature}</p>
</body></html>"""


def _montant(valeur):
    return f"{valeur:,.2f}".replace(",", " ").replace(".", ",").replace(",00", "") + " €"


def objet_confirmation(candidature):
    return f"Votre candidature est retenue – {candidature.lot.designation}"


def _qualite_signataire(proprietaire):
    """« représentant de la SCI ALFAB » quand le bien appartient à une société ; rien pour une personne physique."""
    if not proprietaire or proprietaire.type == proprietaire.Type.NOM_PROPRE:
        return ""
    nom = proprietaire.nom_bailleur.strip()
    forme = {"sci_ir": "SCI", "sci_is": "SCI", "sarl_famille": "SARL"}.get(proprietaire.type)
    if forme and not nom.upper().startswith(forme):
        nom = f"{forme} {nom}"
    for f in ("SCI", "SARL", "SAS", "SA "):
        if nom.upper().startswith(f):
            return f"représentant de la {nom}"
    return f"représentant de {nom}"


def _appel(c):
    """« Madame ILEKTI, » ; à défaut prénom et nom, ou « Madame, Monsieur, »."""
    titre = {"M.": "Monsieur", "Mme": "Madame"}.get(c.civilite)
    nom = (c.nom or "").upper()
    if titre and nom:
        return f"{titre} {nom},"
    return (" ".join(x for x in [c.prenom, nom] if x) or "Madame, Monsieur") + ","


def est_relance(candidature):
    """Le candidat retenu a déjà reçu le message de confirmation : « Relancer le candidat » envoie le rappel."""
    return candidature.statut == "retenue" and bool(candidature.confirmation_envoyee_le)


def objet_relance(candidature):
    return f"Rappel – votre dossier de bail pour {candidature.lot.designation}"


def texte_relance(candidature, url):
    """Petit rappel au candidat retenu qui n'a pas encore complété son dossier de bail : ce qui est demandé et le lien."""
    c = candidature
    bien = c.lot.bien
    adresse = ", ".join(x for x in [bien.adresse, f"{bien.code_postal} {bien.ville}".strip()] if x)
    debut = c.date_debut_proposee()
    demandes = ["votre état civil complet (date et lieu de naissance) et votre adresse actuelle ;"]
    if c.type_garantie == "garant":
        demandes.append("les éléments de votre garant (identité, adresse, pièce d'identité) ;")
    demandes.append("votre attestation d'assurance habitation" + (f" à partir du {debut:%d/%m/%Y}" if debut else "")
                    + " (elle peut être transmise plus tard, au moment de l'état des lieux d'entrée).")
    signature = "\n".join(x for x in [_signature(), _qualite_signataire(bien.proprietaire)] if x)
    return (f"{_appel(c)}\n\n"
            f"Je reviens vers vous au sujet du logement{f' situé {adresse}' if adresse else f' {c.lot.designation}'}, "
            "pour lequel votre candidature a été retenue. Pour que je puisse préparer le bail"
            f"{f' avant votre entrée prévue le {debut:%d/%m/%Y}' if debut else ''}, il me manque encore votre dossier "
            "complété :\n"
            + "\n".join(f"- {d}" for d in demandes) + "\n\n"
            f"Vous pouvez le compléter ici :\n{url}\n\n"
            "Si vous rencontrez une difficulté ou si votre projet a changé, n'hésitez pas à me le dire en répondant à ce message.\n\n"
            f"Bien cordialement.\n\n{signature}").rstrip()


def texte_confirmation(candidature, url):
    """Message au candidat retenu, pré-rempli (civilité et nom, adresse du bien, début du bail, dépôt, assurance) et
    modifiable avant l'envoi. L'IBAN n'y figure pas : il est transmis séparément. Avec un garant, il demande en plus de
    compléter les éléments du garant via le lien de la 2e étape ; l'état civil complet est demandé dans tous les cas."""
    c = candidature
    bien = c.lot.bien
    a_preciser = "[à préciser]"
    appel = _appel(c)
    adresse = ", ".join(x for x in [bien.adresse, f"{bien.code_postal} {bien.ville}".strip()] if x) or a_preciser
    debut = c.date_debut_proposee()
    debut = f"{debut:%d/%m/%Y}" if debut else a_preciser
    depot = c.depot_propose()
    hc = c.loyer_hc_propose()
    mois = round(depot / hc) if depot and hc else (2 if c.lot.meuble else 1)
    if c.type_garantie == "garant":
        elements = ("Pour préparer le bail, merci de compléter en ligne les éléments de votre garant (identité, adresse, "
                    "pièce d'identité), ainsi que votre état civil complet.")
    else:
        elements = "Pour préparer le bail, merci de compléter en ligne votre état civil complet."
    signature = "\n".join(x for x in [_signature(), _qualite_signataire(bien.proprietaire)] if x)
    return (f"{appel}\n\n"
            f"J'ai le plaisir de vous informer que votre candidature a été retenue pour la location du logement situé {adresse}.\n\n"
            f"Je vous propose de rédiger le bail avec une date de début au {debut} et de vous l'envoyer pour signature "
            "électronique.\n\n"
            "Dès la signature, je vous remercie :\n"
            f"- de virer le dépôt de garantie, égal à {mois} mois de loyer hors charges, soit {_montant(depot) if depot else a_preciser}, "
            "sur le compte IBAN que je vais vous transmettre séparément ;\n"
            f"- de me transmettre une attestation d'assurance habitation du logement à partir du {debut} "
            "(elle peut être transmise plus tard, au moment de l'état des lieux d'entrée).\n\n"
            f"{elements}\n\n"
            f"Vous trouverez ci-dessous le lien pour compléter les éléments demandés:\n{url}\n\n"
            "Merci de me confirmer que tout est en ordre de votre côté avant que je vous envoie l'ensemble des documents. "
            "N'hésitez pas à revenir vers moi si vous avez des questions.\n\n"
            f"Bien cordialement.\n\n{signature}").rstrip()


def html_texte(texte):
    """Version mise en forme d'un texte saisi : paragraphes, liens cliquables."""
    import re

    paragraphes = []
    for bloc in texte.strip().split("\n\n"):
        bloc = escape(bloc)
        bloc = re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', bloc)
        paragraphes.append(f"<p>{bloc.replace(chr(10), '<br>')}</p>")
    return ('<!doctype html><html lang="fr"><body style="font-family:Arial,Helvetica,sans-serif;font-size:15px;color:#222;'
            f'line-height:1.5">{"".join(paragraphes)}</body></html>')


def objet_edl(edl):
    bien = edl.bail.lot.bien
    quoi = "d'entrée" if edl.type == "entree" else "de sortie"
    return f"État des lieux {quoi} du {edl.date:%d/%m/%Y} – {bien.adresse or edl.bail.lot}"


def texte_edl(edl, locataires):
    """Mail au locataire avec le PDF de l'état des lieux signé."""
    bien = edl.bail.lot.bien
    quoi = "d'entrée" if edl.type == "entree" else "de sortie"
    adresse = ", ".join(x for x in (bien.adresse, f"{bien.code_postal or ''} {bien.ville or ''}".strip()) if x) or str(edl.bail.lot)
    signature = _signature()
    return (f"{_bonjour_locataires(locataires)}\n\n"
            f"Veuillez trouver ci-joint l'état des lieux {quoi} du logement situé {adresse}, établi le {edl.date:%d/%m/%Y} "
            f"et signé par les deux parties le {timezone.localtime(edl.signe_le):%d/%m/%Y}.\n\n"
            "Je vous invite à le conserver avec votre bail.\n\n"
            f"Bien cordialement,\n\n{signature}").rstrip()


def objet_recu_depot(bail):
    bien = bail.lot.bien
    return f"Reçu de votre dépôt de garantie – {bien.adresse or bail.lot}"


def texte_recu_depot(bail, locataires, montant):
    """Mail au locataire avec le reçu du dépôt de garantie en PDF."""
    bien = bail.lot.bien
    adresse = ", ".join(x for x in (bien.adresse, f"{bien.code_postal or ''} {bien.ville or ''}".strip()) if x) or str(bail.lot)
    somme = f"{montant:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00")
    return (f"{_bonjour_locataires(locataires)}\n\n"
            f"Veuillez trouver ci-joint le reçu du dépôt de garantie de {somme} € versé pour le logement situé {adresse}.\n\n"
            "Je vous invite à le conserver avec votre bail : ce dépôt vous sera restitué à votre départ, "
            "déduction faite des sommes éventuellement dues.\n\n"
            f"Bien cordialement,\n\n{_signature()}").rstrip()


def _bonjour_locataires(locataires):
    if len(locataires) == 1 and locataires[0].civilite:
        return f"Bonjour {locataires[0].civilite} {locataires[0].nom.title()},"
    return "Bonjour,"


def texte_quittance(echeance, locataires, mois, est_quittance=True):
    """Texte d'accompagnement de la quittance (ou du reçu de paiement partiel, ou de l'avis d'échéance si rien n'est payé)."""
    lot = echeance.bail.lot
    ville = lot.bien.ville or ""
    logement = (f"le logement d'{ville}" if ville[:1].lower() in "aeiouyéèêâh" else f"le logement de {ville}") if ville \
        else f"le logement {lot.designation}"
    de_mois = f"d'{mois}" if mois[:1] in "aeiouéèêâ" else f"de {mois}"
    if est_quittance:
        corps = (f"Veuillez trouver ci-joint la quittance de loyer du mois {de_mois} pour {logement}."
                 "\n\nJe vous remercie pour votre règlement.")
    elif echeance.montant_paye > 0:
        corps = (f"Veuillez trouver ci-joint le reçu de votre paiement partiel du loyer du mois {de_mois} pour {logement} "
                 f"({f'{echeance.montant_paye:.2f}'.replace('.', ',')} € reçus). "
                 f"Il reste {f'{echeance.reste_du:.2f}'.replace('.', ',')} € à régler.")
    else:
        corps = (f"Veuillez trouver ci-joint l'avis d'échéance du mois {de_mois} pour {logement}, "
                 f"d'un montant de {f'{echeance.total:.2f}'.replace('.', ',')} €.")
    # pas de signature : celle d'Outlook s'ajoute à l'envoi
    return (f"{_bonjour_locataires(locataires)}\n\n{corps}\n\n"
            "Je reste à votre disposition pour toute question.\n\nBien cordialement,")


def html_quittance(echeance, locataires, mois, est_quittance=True):
    paragraphes = texte_quittance(echeance, locataires, mois, est_quittance).split("\n\n")
    corps = "\n".join(f"<p>{escape(p).replace(chr(10), '<br>')}</p>" for p in paragraphes)
    return f"""<!doctype html><html lang="fr"><body style="font-family:Arial,Helvetica,sans-serif;font-size:15px;color:#222;line-height:1.5">
{corps}
</body></html>"""


def dossier_recu(candidature, request, mise_a_jour=False):
    """Après l'envoi du formulaire : alerte au propriétaire et accusé de réception au candidat.
    Un nouvel envoi (dossier corrigé) prévient seulement le propriétaire, avec « Dossier mis à jour »."""
    from django.urls import reverse

    r = reglage()
    if not r:
        return
    lot = candidature.lot
    qui = f"{candidature.prenom} {candidature.nom}".strip()
    if r.alerte_nouveau_dossier:
        url = request.build_absolute_uri(reverse("admin:patrimoine_candidature_change", args=[candidature.pk]))
        envoyer([r.adresse], f"{'Dossier mis à jour' if mise_a_jour else 'Nouveau dossier de candidature'} – {lot.designation} – {qui}",
                f"{qui} a {'corrigé' if mise_a_jour else 'rempli'} le dossier de candidature pour {lot.designation} ({lot.bien.ville}).\n"
                f"Revenus nets : {candidature.revenus_mensuels or '–'} € / mois. "
                + (f"Revenus de l'autre titulaire : {candidature.cotitulaire_revenus} € / mois. " if candidature.cotitulaire_revenus else "")
                + (f"Aides au logement : {candidature.aides_logement} € / mois. " if candidature.aides_logement else "") +
                f"Justificatifs déposés : {candidature.pieces.count()}.\n\nVoir le dossier : {url}", r)
    if r.accuse_au_candidat and candidature.email and not mise_a_jour:
        envoyer([candidature.email], f"Votre dossier de candidature – {lot.designation}",
                f"Bonjour {candidature.prenom},\n\nNous avons bien reçu votre dossier de candidature pour le logement "
                f"{lot.designation} ({lot.bien.ville}). Nous revenons vers vous rapidement.\n\nCordialement\n{r.nom_expediteur}".rstrip(), r)


def dossier_bail_complete(candidature, request, mise_a_jour=False):
    """2e étape remplie par le candidat retenu : alerte au propriétaire (le bail peut être créé)."""
    from django.urls import reverse

    r = reglage()
    if not r or not r.alerte_nouveau_dossier:
        return
    lot = candidature.lot
    qui = f"{candidature.prenom} {candidature.nom}".strip()
    url = request.build_absolute_uri(reverse("admin:patrimoine_candidature_change", args=[candidature.pk]))
    envoyer([r.adresse], f"{'Dossier de bail mis à jour' if mise_a_jour else 'Dossier de bail complété'} – {lot.designation} – {qui}",
            f"{qui} a {'corrigé' if mise_a_jour else 'complété'} son dossier pour le bail de {lot.designation} ({lot.bien.ville}).\n"
            f"Vous pouvez créer le bail depuis la candidature : {url}", r)
