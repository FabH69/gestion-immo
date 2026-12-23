#!/bin/bash
# Règle l'envoi des mails par Brevo, depuis une adresse du domaine (ex. contact@kozilou.fr).
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_mails.sh
# Avant : dans Brevo, domaine kozilou.fr authentifié (Expéditeurs, domaines et IP dédiées › Domaines), puis
# SMTP et API › onglet SMTP : noter l'identifiant (…@smtp-brevo.com) et générer une clé SMTP.
set -e
source "$(dirname "$(readlink -f "$0")")/commun.sh"
doit_etre_root
DOMAINE="$(grep '^DJANGO_ALLOWED_HOSTS=' "$KOZ_ENV" | cut -d= -f2 | cut -d, -f1)"
read -r -p "Identifiant SMTP Brevo (se termine par @smtp-brevo.com) : " IDENTIFIANT
read -r -s -p "Clé SMTP Brevo (commence par xsmtpsib-, ne s'affiche pas) : " CLE; echo
read -r -p "Adresse d'envoi [contact@${DOMAINE:-kozilou.fr}] : " ADRESSE
ADRESSE="${ADRESSE:-contact@${DOMAINE:-kozilou.fr}}"
[ -n "$IDENTIFIANT" ] && [ -n "$CLE" ] || { echo "Identifiant et clé obligatoires, rien n'a changé."; exit 1; }
regler MAIL_SMTP_HOTE smtp-relay.brevo.com
regler MAIL_SMTP_PORT 587
regler MAIL_SMTP_IDENTIFIANT "$IDENTIFIANT"
regler MAIL_SMTP_MOT_DE_PASSE "$CLE"
regler MAIL_ADRESSE_ENVOI "$ADRESSE"
systemctl restart kozilou
echo "C'est réglé : les mails partiront de $ADRESSE (réponses vers l'adresse de Paramètres › Mails)."
echo "Vérifiez dans l'appli : Paramètres › Mails › « M'envoyer un mail de test »."
