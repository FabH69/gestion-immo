#!/bin/bash
# Met l'appli à jour sur le VPS après la fusion d'une PR (remplace deploiement/installer_pythonanywhere.sh).
# Commande à taper dans la console du serveur :
#     sudo kozilou-maj
set -e
source "$(dirname "$(readlink -f "$0")")/commun.sh"
doit_etre_root
echo "1/3 Récupération du nouveau code…"
sudo -u "$KOZ_UTILISATEUR" -H git -C "$KOZ_APPLI" pull --ff-only
if ! command -v soffice >/dev/null; then  # versions PDF des documents Word (bail, reçu de dépôt…) avec la mise en page du modèle
  echo "   Installation de LibreOffice (une seule fois, 1 à 2 minutes)…"
  apt-get install -y -q --no-install-recommends libreoffice-writer-nogui >/dev/null || echo "   (LibreOffice non installé : PDF simplifiés)"
fi
echo "2/3 Mise à jour de l'appli…"
sudo -u "$KOZ_UTILISATEUR" -H bash "$KOZ_APPLI/deploiement/vps/etapes_appli.sh" "$@"
echo "3/3 Redémarrage…"
systemctl restart kozilou
# commun.sh relu : la version d'avant la mise à jour ne connaît peut-être pas encore cette étape
source "$KOZ_APPLI/deploiement/vps/commun.sh" && installer_minuteur_notifications  # résumé du jour sur les téléphones (toutes les heures)
sleep 2
if systemctl is-active --quiet kozilou; then
  echo "Terminé : l'appli est à jour ($(git -C "$KOZ_APPLI" log -1 --format='%h, %cd' --date=format:'%d/%m/%Y %H:%M'))."
else
  echo "ERREUR : l'appli ne redémarre pas. Détail : sudo journalctl -u kozilou -n 50"
  exit 1
fi
