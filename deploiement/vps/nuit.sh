#!/bin/bash
# Lancé chaque nuit vers 3 h par le minuteur kozilou-nuit (sous l'utilisateur kozilou) :
# sauvegarde complète, loyers du jour, mails des rappels, calendriers, banques, puis copie de la sauvegarde hors du serveur.
# Pour le lancer à la main : sudo systemctl start kozilou-nuit   (compte rendu : sudo journalctl -u kozilou-nuit -n 30)
source "$(dirname "$(readlink -f "$0")")/commun.sh"
cd "$KOZ_APPLI" || exit 1
code=0
"$KOZ_VENV/bin/python" manage.py taches_de_nuit || code=1

# copie hors du serveur (Object Storage OVH), si elle a été réglée par configurer_sauvegarde_externe.sh
if [ -f "$KOZ_ETC/rclone.conf" ] && [ -f "$KOZ_ETC/sauvegarde-externe" ]; then
  . "$KOZ_ETC/sauvegarde-externe"
  derniere="$(ls -t sauvegardes/sauvegarde-gestion-immo-*.zip 2>/dev/null | head -1)"
  if [ -n "$derniere" ] && rclone --config "$KOZ_ETC/rclone.conf" copy "$derniere" "horsserveur:$CONTENEUR/"; then
    echo "Copie hors serveur : $(basename "$derniere") envoyée dans $CONTENEUR"
    rclone --config "$KOZ_ETC/rclone.conf" delete --min-age "${JOURS_A_GARDER:-30}d" "horsserveur:$CONTENEUR/" || true
  else
    echo "Copie hors serveur : ÉCHEC"
    code=1
  fi
else
  echo "Copie hors serveur : pas encore réglée (sudo bash $KOZ_APPLI/deploiement/vps/configurer_sauvegarde_externe.sh)"
fi
exit $code
