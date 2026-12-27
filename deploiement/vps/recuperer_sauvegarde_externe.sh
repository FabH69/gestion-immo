#!/bin/bash
# Récupère une sauvegarde de la copie HORS serveur (Object Storage OVH, chiffrée), la déchiffre et la vérifie,
# SANS toucher à l'appli en ligne. Sert au test de restauration (tous les 6 mois) et à repartir sur un nouveau serveur.
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/recuperer_sauvegarde_externe.sh            (la plus récente)
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/recuperer_sauvegarde_externe.sh <nom.zip>  (une précise)
# Sur un serveur où la copie n'est pas réglée (nouveau serveur), il demande le conteneur, les clés OVH et la phrase
# secrète (Bitwarden), sans rien enregistrer. Le fichier déchiffré est posé dans le dossier de root (~).
# Pour remettre ensuite cette sauvegarde en service : sudo bash …/restaurer.sh ~/<nom.zip>
set -e
source "$(dirname "$(readlink -f "$0")")/commun.sh"
doit_etre_root
command -v rclone >/dev/null || apt-get install -y -q rclone sqlite3 unzip >/dev/null
NOM="$1"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [ -f "$KOZ_ETC/rclone.conf" ] && [ -f "$KOZ_ETC/sauvegarde-externe" ] && grep -q '^type = crypt' "$KOZ_ETC/rclone.conf"; then
  CONF="$KOZ_ETC/rclone.conf"
  . "$KOZ_ETC/sauvegarde-externe"
else
  echo "Copie hors serveur non réglée sur ce serveur : indiquez ses informations (rien ne sera enregistré)."
  read -r -p "Nom du conteneur [kozilou-sauvegardes] : " CONTENEUR
  CONTENEUR="${CONTENEUR:-kozilou-sauvegardes}"
  read -r -p "Région du conteneur [gra] : " REGION
  REGION="${REGION:-gra}"
  read -r -p "Clé d'accès (Access key) : " CLE_ACCES
  read -r -s -p "Clé secrète (Secret key, ne s'affiche pas) : " CLE_SECRETE; echo
  read -r -s -p "Phrase secrète des sauvegardes (Bitwarden, ne s'affiche pas) : " PHRASE; echo
  [ -n "$CLE_ACCES" ] && [ -n "$CLE_SECRETE" ] && [ -n "$PHRASE" ] || { echo "Tout est obligatoire."; exit 1; }
  CONF="$TMP/rclone.conf"
  cat > "$CONF" <<CONF
[s3ovh]
type = s3
provider = Other
access_key_id = $CLE_ACCES
secret_access_key = $CLE_SECRETE
endpoint = https://s3.$REGION.io.cloud.ovh.net
region = $REGION

[horsserveur]
type = crypt
remote = s3ovh:
filename_encryption = off
directory_name_encryption = false
password = $(rclone obscure "$PHRASE")
CONF
  unset PHRASE CLE_SECRETE
fi

echo "1/3 Sauvegardes présentes hors serveur (les 5 plus récentes) :"
LISTE="$(rclone --config "$CONF" lsf --format "tp" --separator ";" --files-only "horsserveur:$CONTENEUR/" | sort -r)"
[ -n "$LISTE" ] || { echo "   Aucune sauvegarde trouvée dans $CONTENEUR (ou clés incorrectes)."; exit 1; }
echo "$LISTE" | head -5 | sed 's/^\([^;]*\);/   \1  /'
[ -n "$NOM" ] || NOM="$(echo "$LISTE" | head -1 | cut -d';' -f2)"

echo "2/3 Téléchargement et déchiffrement de $NOM…"
DEST="$HOME/$NOM"
rm -f "$DEST"  # sinon rclone garderait un fichier déjà là, sans rien déchiffrer
if ! rclone --config "$CONF" copyto "horsserveur:$CONTENEUR/$NOM" "$DEST"; then
  echo "ÉCHEC : fichier introuvable, ou phrase secrète différente de celle utilisée pour l'envoyer."
  exit 1
fi

echo "3/3 Vérification (l'appli en ligne n'est pas touchée)…"
unzip -tq "$DEST" >/dev/null || { echo "ÉCHEC : le fichier est abîmé (zip illisible). Mauvaise phrase secrète ?"; exit 1; }
unzip -q "$DEST" db.sqlite3 -d "$TMP"
sqlite3 "$TMP/db.sqlite3" "PRAGMA integrity_check;" | grep -qx ok || { echo "ÉCHEC : la base de cette sauvegarde est abîmée."; exit 1; }
compter() { sqlite3 "$TMP/db.sqlite3" "SELECT COUNT(*) FROM $1;" 2>/dev/null || echo "?"; }
PHOTOS="$(unzip -Z1 "$DEST" | grep -v '/$' | grep -c '^media/.' || true)"
PIECES="$(unzip -Z1 "$DEST" | grep -v '/$' | grep -c '^prive/.' || true)"
echo
echo "Sauvegarde lisible : $(compter patrimoine_bien) biens, $(compter patrimoine_bail) baux, $(compter patrimoine_echeance) loyers,"
echo "$PHOTOS fichiers de photos et $PIECES pièces privées. Taille : $(du -h "$DEST" | cut -f1)."
echo "Fichier déchiffré : $DEST"
echo "  • Simple test : supprimez-le ensuite (rm \"$DEST\"), il contient les données des locataires."
echo "  • Pour le remettre en service : sudo bash $KOZ_APPLI/deploiement/vps/restaurer.sh \"$DEST\""
