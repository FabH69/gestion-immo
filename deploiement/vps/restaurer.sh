#!/bin/bash
# Remet sur le VPS une sauvegarde de l'appli (le .zip téléchargé depuis Paramètres › Sauvegardes, sur PythonAnywhere
# ou sur ce serveur) : base de données, photos (media) et pièces privées.
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/restaurer.sh ~/sauvegarde-gestion-immo-AAAA-MM-JJ-….zip
# La base actuelle du serveur est d'abord mise de côté dans /srv/kozilou/avant-restauration-<date>/.
set -e
source "$(dirname "$(readlink -f "$0")")/commun.sh"
doit_etre_root
ZIP="$1"
if [ -z "$ZIP" ] || [ ! -f "$ZIP" ]; then
  echo "Indiquez le fichier de sauvegarde, par exemple : sudo bash $0 ~/sauvegarde-gestion-immo-2026-12-17-20h00-00.zip"
  ls -1 ~/sauvegarde-gestion-immo-*.zip /home/*/sauvegarde-gestion-immo-*.zip 2>/dev/null | sed 's/^/  trouvé : /' || true
  exit 1
fi
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "1/4 Lecture de la sauvegarde…"
unzip -q "$ZIP" -d "$TMP"
[ -f "$TMP/db.sqlite3" ] || { echo "ERREUR : ce fichier ne contient pas de base (db.sqlite3)."; exit 1; }
sqlite3 "$TMP/db.sqlite3" "PRAGMA integrity_check;" | grep -qx ok || { echo "ERREUR : la base de la sauvegarde est abîmée."; exit 1; }

echo "2/4 Mise de côté de la base actuelle et remplacement…"
systemctl stop kozilou
COTE="$KOZ_RACINE/avant-restauration-$(date +%Y-%m-%d-%Hh%M)"
mkdir -p "$COTE"
for f in db.sqlite3 donnees-espaces media prive; do [ -e "$KOZ_APPLI/$f" ] && mv "$KOZ_APPLI/$f" "$COTE/"; done
rm -f "$KOZ_APPLI/db.sqlite3-wal" "$KOZ_APPLI/db.sqlite3-shm"
cp "$TMP/db.sqlite3" "$KOZ_APPLI/db.sqlite3"
mkdir -p "$KOZ_APPLI/media" "$KOZ_APPLI/prive"
[ -d "$TMP/media" ] && rsync -a "$TMP/media/" "$KOZ_APPLI/media/"
[ -d "$TMP/prive" ] && rsync -a "$TMP/prive/" "$KOZ_APPLI/prive/"
mkdir -p "$KOZ_APPLI/donnees-espaces"
[ -d "$TMP/donnees-espaces" ] && rsync -a "$TMP/donnees-espaces/" "$KOZ_APPLI/donnees-espaces/"
chown -R "$KOZ_UTILISATEUR:$KOZ_UTILISATEUR" "$KOZ_APPLI" "$COTE"
chmod -R g+rX,o-rwx "$KOZ_APPLI/media"
chmod -R go-rwx "$KOZ_APPLI/prive" "$KOZ_APPLI/donnees-espaces" "$KOZ_APPLI/db.sqlite3" "$COTE"

echo "3/4 Mise à niveau de la base…"
sudo -u "$KOZ_UTILISATEUR" -H bash "$KOZ_APPLI/deploiement/vps/etapes_appli.sh" --reprises-deja-faites

echo "4/4 Redémarrage…"
systemctl start kozilou
sleep 2
systemctl is-active --quiet kozilou || { echo "ERREUR : l'appli ne redémarre pas (sudo journalctl -u kozilou -n 50)"; exit 1; }
echo
kozilou_manage shell -c "
from patrimoine.models import Bail, Bien, Echeance
from django.contrib.auth.models import User
print(f'Restauration terminée : {Bien.objects.count()} biens, {Bail.objects.count()} baux, {Echeance.objects.count()} loyers, comptes : ' + ', '.join(User.objects.values_list('username', flat=True)))
"
echo "Connectez-vous avec vos identifiants habituels. Ancienne base du serveur mise de côté dans $COTE"
