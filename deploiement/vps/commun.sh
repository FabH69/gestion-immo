# Réglages communs aux scripts du VPS (chargé par « source », ne se lance pas seul).
KOZ_UTILISATEUR="kozilou"
KOZ_RACINE="/srv/kozilou"
KOZ_APPLI="$KOZ_RACINE/gestion-immo"
KOZ_VENV="$KOZ_RACINE/venv"
KOZ_ETC="/etc/kozilou"
KOZ_ENV="$KOZ_ETC/env"
KOZ_FAIT="$KOZ_RACINE/.gestion-immo-maj"   # témoins des reprises de données déjà passées (même logique que PythonAnywhere)

doit_etre_root() {
  if [ "$(id -u)" != "0" ]; then
    echo "Lancez cette commande avec sudo devant (ex. : sudo bash $0 …)."
    exit 1
  fi
}

# Lance une commande Django avec les réglages du serveur, sous l'utilisateur de l'appli.
kozilou_manage() {
  sudo -u "$KOZ_UTILISATEUR" -H bash -c 'set -a; . "$1"; set +a; cd "$2" && exec "$3/bin/python" manage.py "${@:4}"' \
    _ "$KOZ_ENV" "$KOZ_APPLI" "$KOZ_VENV" "$@"
}

# Ajoute ou remplace une ligne CLE=valeur dans /etc/kozilou/env.
regler() {
  local cle="$1" valeur="$2"
  touch "$KOZ_ENV"
  grep -v "^$cle=" "$KOZ_ENV" > "$KOZ_ENV.tmp" || true
  printf '%s=%s\n' "$cle" "$valeur" >> "$KOZ_ENV.tmp"
  mv "$KOZ_ENV.tmp" "$KOZ_ENV"
  chown root:"$KOZ_UTILISATEUR" "$KOZ_ENV"
  chmod 640 "$KOZ_ENV"
}

# Minuteur des notifications sur le téléphone (Paramètres › Notifications) : toutes les heures, chacun reçoit son
# résumé du jour à l'heure qu'il a choisie. Créé par l'installation et par chaque mise à jour (sans effet s'il existe déjà).
installer_minuteur_notifications() {
  cat > /etc/systemd/system/kozilou-notifications.service <<UNIT
[Unit]
Description=Kozilou : résumé du jour sur les téléphones abonnés
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=$KOZ_UTILISATEUR
Group=$KOZ_UTILISATEUR
UMask=0027
WorkingDirectory=$KOZ_APPLI
EnvironmentFile=$KOZ_ENV
ExecStart=$KOZ_VENV/bin/python manage.py envoyer_notifications
UNIT
  cat > /etc/systemd/system/kozilou-notifications.timer <<UNIT
[Unit]
Description=Kozilou : notifications, toutes les heures

[Timer]
OnCalendar=*-*-* *:01:00
Persistent=false

[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable --now kozilou-notifications.timer >/dev/null 2>&1
}
