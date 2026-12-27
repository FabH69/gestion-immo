#!/bin/bash
# Règle la copie de la sauvegarde de chaque nuit HORS du serveur, dans un conteneur Object Storage S3 d'OVH (privé).
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_sauvegarde_externe.sh
# Avant, dans l'espace client OVH › Public Cloud : créer un utilisateur Object Storage (rôle « ObjectStore operator »),
# noter sa clé d'accès et sa clé secrète, puis créer un conteneur Object Storage S3 (Standard, région GRA, privé).
# La copie est CHIFFRÉE avant de partir (rclone crypt) : OVH ne voit que des fichiers illisibles. La phrase secrète est
# affichée une seule fois : sans elle, les copies hors serveur ne peuvent pas être relues (à ranger dans Bitwarden).
set -e
source "$(dirname "$(readlink -f "$0")")/commun.sh"
doit_etre_root
read -r -p "Nom du conteneur (ex. kozilou-sauvegardes) : " CONTENEUR
read -r -p "Région du conteneur [gra] : " REGION
REGION="${REGION:-gra}"
read -r -p "Clé d'accès (Access key) : " CLE_ACCES
read -r -s -p "Clé secrète (Secret key, ne s'affiche pas) : " CLE_SECRETE; echo
read -r -p "Nombre de jours de sauvegardes à garder hors serveur [30] : " JOURS
JOURS="${JOURS:-30}"
[ -n "$CONTENEUR" ] && [ -n "$CLE_ACCES" ] && [ -n "$CLE_SECRETE" ] || { echo "Tout est obligatoire, rien n'a changé."; exit 1; }

# Phrase secrète du chiffrement : celle déjà réglée sur ce serveur est gardée (sinon les copies déjà envoyées
# deviendraient illisibles) ; sur un nouveau serveur, on retape celle de Bitwarden ; sinon on en crée une.
PHRASE_OBSCURCIE="$(awk '/^\[horsserveur\]/{dans=1;next} /^\[/{dans=0} dans && /^password *=/{sub(/^password *= */,"");print}' \
  "$KOZ_ETC/rclone.conf" 2>/dev/null || true)"
if [ -n "$PHRASE_OBSCURCIE" ]; then
  echo "Chiffrement : la phrase secrète déjà réglée sur ce serveur est gardée."
else
  read -r -s -p "Phrase secrète déjà rangée dans Bitwarden (laisser vide pour en créer une) : " PHRASE; echo
  if [ -z "$PHRASE" ]; then
    PHRASE="$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | cut -c1-32)"
    echo
    echo "  ┌──────────────────────────────────────────────────────────────────────┐"
    echo "  │ Phrase secrète des sauvegardes hors serveur (affichée une seule fois) :"
    echo "  │     $PHRASE"
    echo "  │ Rangez-la MAINTENANT dans Bitwarden (« Kozilou, sauvegardes »)."
    echo "  │ Sans elle, personne (ni vous) ne pourra relire les copies chez OVH."
    echo "  └──────────────────────────────────────────────────────────────────────┘"
    REPONSE=""
    while [ "$REPONSE" != "OUI" ]; do read -r -p "Tapez OUI quand elle est rangée : " REPONSE; done
  fi
  PHRASE_OBSCURCIE="$(rclone obscure "$PHRASE")"
  unset PHRASE
fi

# « s3ovh » = le conteneur OVH tel quel ; « horsserveur » = le même, vu à travers le chiffrement (ce que
# nuit.sh utilise). Noms de fichiers lisibles (…zip.bin) pour s'y retrouver, contenu chiffré.
cat > "$KOZ_ETC/rclone.conf" <<CONF
[s3ovh]
type = s3
provider = Other
access_key_id = $CLE_ACCES
secret_access_key = $CLE_SECRETE
endpoint = https://s3.$REGION.io.cloud.ovh.net
region = $REGION
acl = private

[horsserveur]
type = crypt
remote = s3ovh:
filename_encryption = off
directory_name_encryption = false
password = $PHRASE_OBSCURCIE
CONF
printf 'CONTENEUR=%s\nJOURS_A_GARDER=%s\n' "$CONTENEUR" "$JOURS" > "$KOZ_ETC/sauvegarde-externe"
chown root:"$KOZ_UTILISATEUR" "$KOZ_ETC/rclone.conf" "$KOZ_ETC/sauvegarde-externe"
chmod 640 "$KOZ_ETC/rclone.conf" "$KOZ_ETC/sauvegarde-externe"
echo "Essai : envoi d'une sauvegarde maintenant…"
kozilou_manage shell -c "from patrimoine import sauvegarde; print(sauvegarde.creer('manuelle').name)" >/dev/null
derniere="$(ls -t "$KOZ_APPLI"/sauvegardes/sauvegarde-gestion-immo-*.zip | head -1)"
if sudo -u "$KOZ_UTILISATEUR" rclone --config "$KOZ_ETC/rclone.conf" copy "$derniere" "horsserveur:$CONTENEUR/"; then
  echo "Réussi : $(basename "$derniere") est dans le conteneur $CONTENEUR, chiffrée. Ce sera fait chaque nuit, $JOURS jours gardés."
  echo "Pour vérifier qu'elle se relit : sudo bash $KOZ_APPLI/deploiement/vps/recuperer_sauvegarde_externe.sh"
else
  echo "ÉCHEC de l'envoi : vérifiez le nom du conteneur, la région et les clés, puis relancez ce script."
  exit 1
fi
