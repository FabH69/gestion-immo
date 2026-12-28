"""Envoi de SMS (code de signature électronique) par Brevo ou OVH, réglés dans /etc/kozilou/env.

Sans réglage, aucun SMS ne part : l'appli envoie le code par mail. Réglages :
- Brevo : SMS_FOURNISSEUR=brevo, SMS_BREVO_CLE (clé API, Brevo › SMTP & API › Clés API), SMS_EXPEDITEUR (11 lettres max) ;
- OVH : SMS_FOURNISSEUR=ovh, SMS_OVH_CLE_APPLI, SMS_OVH_SECRET_APPLI, SMS_OVH_CLE_CLIENT, SMS_OVH_COMPTE (ex. sms-ab12345-1),
  SMS_EXPEDITEUR (expéditeur déclaré chez OVH ; vide = numéro court OVH).
"""
import hashlib
import json
import logging
import re
import time

from django.conf import settings

journal = logging.getLogger(__name__)
DELAI = 15


def fournisseur():
    """« brevo », « ovh » ou "" quand les SMS ne sont pas réglés."""
    choix = (getattr(settings, "SMS_FOURNISSEUR", "") or "").lower()
    if choix == "brevo" and getattr(settings, "SMS_BREVO_CLE", ""):
        return "brevo"
    if choix == "ovh" and all(getattr(settings, n, "") for n in ("SMS_OVH_CLE_APPLI", "SMS_OVH_SECRET_APPLI", "SMS_OVH_CLE_CLIENT", "SMS_OVH_COMPTE")):
        return "ovh"
    return ""


def actif():
    return bool(fournisseur())


def numero_international(telephone):
    """« 06 12 34 56 78 » → « +33612345678 » ; numéro étranger en +… gardé ; renvoie "" si ce n'est pas un portable lisible."""
    chiffres = re.sub(r"[^\d+]", "", telephone or "")
    if chiffres.startswith("00"):
        chiffres = "+" + chiffres[2:]
    if chiffres.startswith("0") and len(chiffres) == 10:
        chiffres = "+33" + chiffres[1:]
    if not re.fullmatch(r"\+\d{8,15}", chiffres):
        return ""
    if chiffres.startswith("+33") and chiffres[3] not in "67":
        return ""  # fixe français : pas de SMS
    return chiffres


def masquer(numero):
    return numero[:-6] + " •• •• " + numero[-2:] if len(numero) > 8 else numero


def envoyer(telephone, texte):
    """Envoie le SMS ; True si le fournisseur l'a accepté. Jamais d'exception : en cas d'échec, le mail prend le relais."""
    from . import base_essai

    numero = numero_international(telephone)
    choix = fournisseur()
    if not numero or not choix:
        return False
    if base_essai.en_essai():
        return True  # mode test : rien ne part
    try:
        return _brevo(numero, texte) if choix == "brevo" else _ovh(numero, texte)
    except Exception:
        journal.exception("SMS non envoyé (%s)", choix)
        return False


def _brevo(numero, texte):
    import requests

    r = requests.post("https://api.brevo.com/v3/transactionalSMS/send", timeout=DELAI,
                      headers={"api-key": settings.SMS_BREVO_CLE, "accept": "application/json", "content-type": "application/json"},
                      json={"sender": (settings.SMS_EXPEDITEUR or "Kozilou")[:11], "recipient": numero.lstrip("+"), "content": texte,
                            "type": "transactional"})
    if r.status_code >= 300:
        journal.warning("Brevo SMS refusé : %s %s", r.status_code, r.text[:300])
    return r.status_code < 300


def _ovh(numero, texte):
    """API OVH : POST /sms/{compte}/jobs, requête signée (clé d'application, secret, clé client, horodatage)."""
    import requests

    base = "https://eu.api.ovh.com/1.0"
    url = f"{base}/sms/{settings.SMS_OVH_COMPTE}/jobs"
    corps = {"message": texte, "receivers": [numero], "noStopClause": True, "priority": "high", "charset": "UTF-8"}
    if settings.SMS_EXPEDITEUR:
        corps["sender"] = settings.SMS_EXPEDITEUR
    else:
        corps["senderForResponse"] = True
    donnees = json.dumps(corps)
    try:
        horodatage = str(int(requests.get(f"{base}/auth/time", timeout=DELAI).text))
    except (ValueError, requests.RequestException):
        horodatage = str(int(time.time()))
    a_signer = "+".join([settings.SMS_OVH_SECRET_APPLI, settings.SMS_OVH_CLE_CLIENT, "POST", url, donnees, horodatage])
    r = requests.post(url, data=donnees, timeout=DELAI, headers={
        "X-Ovh-Application": settings.SMS_OVH_CLE_APPLI, "X-Ovh-Consumer": settings.SMS_OVH_CLE_CLIENT,
        "X-Ovh-Timestamp": horodatage, "X-Ovh-Signature": "$1$" + hashlib.sha1(a_signer.encode()).hexdigest(),
        "Content-Type": "application/json"})
    if r.status_code >= 300:
        journal.warning("OVH SMS refusé : %s %s", r.status_code, r.text[:300])
    return r.status_code < 300
