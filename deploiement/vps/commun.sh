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
