#!/bin/bash
# Règle la copie de la sauvegarde de chaque nuit HORS du serveur, dans un conteneur Object Storage S3 d'OVH (privé).
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_sauvegarde_externe.sh
# Avant, dans l'espace client OVH › Public Cloud : créer un utilisateur Object Storage (rôle « ObjectStore operator »),
# noter sa clé d'accès et sa clé secrète, puis créer un conteneur Object Storage S3 (Standard, région GRA, privé).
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
cat > "$KOZ_ETC/rclone.conf" <<CONF
[horsserveur]
type = s3
provider = Other
access_key_id = $CLE_ACCES
secret_access_key = $CLE_SECRETE
endpoint = https://s3.$REGION.io.cloud.ovh.net
region = $REGION
acl = private
CONF
printf 'CONTENEUR=%s\nJOURS_A_GARDER=%s\n' "$CONTENEUR" "$JOURS" > "$KOZ_ETC/sauvegarde-externe"
chown root:"$KOZ_UTILISATEUR" "$KOZ_ETC/rclone.conf" "$KOZ_ETC/sauvegarde-externe"
chmod 640 "$KOZ_ETC/rclone.conf" "$KOZ_ETC/sauvegarde-externe"
echo "Essai : envoi d'une sauvegarde maintenant…"
kozilou_manage shell -c "from patrimoine import sauvegarde; print(sauvegarde.creer('manuelle').name)" >/dev/null
derniere="$(ls -t "$KOZ_APPLI"/sauvegardes/sauvegarde-gestion-immo-*.zip | head -1)"
if sudo -u "$KOZ_UTILISATEUR" rclone --config "$KOZ_ETC/rclone.conf" copy "$derniere" "horsserveur:$CONTENEUR/"; then
  echo "Réussi : $(basename "$derniere") est dans le conteneur $CONTENEUR. Ce sera fait chaque nuit, $JOURS jours gardés."
else
  echo "ÉCHEC de l'envoi : vérifiez le nom du conteneur, la région et les clés, puis relancez ce script."
  exit 1
fi
