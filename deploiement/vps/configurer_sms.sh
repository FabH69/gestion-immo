#!/bin/bash
# Règle l'envoi du code de signature électronique par SMS (sans ce réglage, le code part par mail).
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_sms.sh
# Brevo : SMTP et API › Clés API › générer une clé API (commence par xkeysib-), puis acheter un pack de SMS.
# OVH : commander un compte SMS (Télécom › SMS), puis créer des clés d'API sur https://eu.api.ovh.com/createToken/
#       avec les droits GET /sms/* et POST /sms/* (clé d'application, secret d'application, clé client).
set -e
source "$(dirname "$(readlink -f "$0")")/commun.sh"
doit_etre_root
read -r -p "Fournisseur de SMS (brevo / ovh / aucun) : " FOURNISSEUR
case "$FOURNISSEUR" in
  brevo)
    read -r -s -p "Clé API Brevo (commence par xkeysib-, ne s'affiche pas) : " CLE; echo
    [ -n "$CLE" ] || { echo "Clé obligatoire, rien n'a changé."; exit 1; }
    regler SMS_BREVO_CLE "$CLE" ;;
  ovh)
    read -r -p "Nom du compte SMS OVH (ex. sms-ab12345-1) : " COMPTE
    read -r -p "Clé d'application OVH : " APPLI
    read -r -s -p "Secret d'application OVH (ne s'affiche pas) : " SECRET; echo
    read -r -s -p "Clé client OVH (consumer key, ne s'affiche pas) : " CLIENT; echo
    [ -n "$COMPTE" ] && [ -n "$APPLI" ] && [ -n "$SECRET" ] && [ -n "$CLIENT" ] || { echo "Les 4 valeurs sont obligatoires, rien n'a changé."; exit 1; }
    regler SMS_OVH_COMPTE "$COMPTE"; regler SMS_OVH_CLE_APPLI "$APPLI"; regler SMS_OVH_SECRET_APPLI "$SECRET"; regler SMS_OVH_CLE_CLIENT "$CLIENT" ;;
  aucun) FOURNISSEUR="" ;;
  *) echo "Répondez brevo, ovh ou aucun. Rien n'a changé."; exit 1 ;;
esac
if [ -n "$FOURNISSEUR" ]; then
  read -r -p "Nom d'expéditeur affiché (11 lettres max) [Kozilou] : " EXPEDITEUR
  regler SMS_EXPEDITEUR "${EXPEDITEUR:-Kozilou}"
fi
regler SMS_FOURNISSEUR "$FOURNISSEUR"
systemctl restart kozilou
if [ -n "$FOURNISSEUR" ]; then echo "C'est réglé : les codes de signature partiront par SMS ($FOURNISSEUR), le mail reste en secours."
else echo "SMS coupés : les codes de signature partent par mail."; fi
