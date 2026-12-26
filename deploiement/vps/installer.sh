#!/bin/bash
# Installe Kozilou sur un VPS Ubuntu 24.04 neuf (OVH VPS-1). À lancer UNE fois, avec sudo ; relancé, il ne casse rien.
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/installer.sh kozilou.fr
# Ce que fait le script :
#   - mises à jour de sécurité automatiques (redémarrage la nuit si nécessaire), fuseau Europe/Paris, mémoire d'appoint ;
#   - pare-feu (seuls SSH, http et https sont ouverts) et blocage des essais de mots de passe (fail2ban) ;
#   - l'appli (Python, Gunicorn) lancée au démarrage, Caddy devant avec le certificat HTTPS automatique ;
#   - le minuteur de nuit (3 h) : sauvegarde, loyers du jour, mails des rappels, calendriers, banques ;
#   - la commande « sudo kozilou-maj » pour les mises à jour suivantes.
set -e
DOMAINE="${1:-kozilou.fr}"
BRANCHE="${BRANCHE:-etape-6-candidatures}"
DEPOT="https://github.com/fabh69/gestion-immo.git"
ICI="$(dirname "$(readlink -f "$0")")"
source "$ICI/commun.sh"
doit_etre_root
export DEBIAN_FRONTEND=noninteractive

echo "1/8 Mises à jour du système (quelques minutes)…"
timedatectl set-timezone Europe/Paris 2>/dev/null || ln -sf /usr/share/zoneinfo/Europe/Paris /etc/localtime
apt-get update -q
apt-get upgrade -y -q
apt-get install -y -q sudo curl git python3 python3-venv python3-dev build-essential sqlite3 unzip rsync rclone \
  caddy ufw fail2ban unattended-upgrades \
  libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 libjpeg-turbo8 libopenjp2-7 libffi-dev \
  fonts-dejavu-core fonts-liberation libreoffice-writer-nogui

echo "2/8 Mises à jour de sécurité automatiques…"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT
cat > /etc/apt/apt.conf.d/52kozilou <<'APT'
// Redémarre seul, la nuit, quand une mise à jour de sécurité l'exige (noyau…)
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:30";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
APT
systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true

echo "3/8 Pare-feu et protection SSH…"
# (certains VPS « conteneurs », OpenVZ/Virtuozzo, refusent le pare-feu : on continue sans, l'hébergeur filtre déjà)
if ufw allow OpenSSH >/dev/null && ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null && ufw --force enable >/dev/null; then
  echo "  • Pare-feu : actif (SSH, http, https)"
else
  echo "  • Pare-feu : non disponible sur ce type de serveur, on continue sans"
  ufw --force disable >/dev/null 2>&1 || true
fi
systemctl enable --now fail2ban >/dev/null 2>&1 || true
# mémoire d'appoint (2 Go) : évite un arrêt brutal pendant une grosse installation
# (inutile si le serveur en a déjà, ex. « vSwap » des VPS conteneurs, où elle ne peut d'ailleurs pas être créée)
if [ -z "$(swapon --show --noheadings 2>/dev/null)" ] && [ ! -f /swapfile ]; then
  if fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile 2>/dev/null; then
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  else
    rm -f /swapfile
    echo "  • Mémoire d'appoint : non disponible sur ce serveur, on continue sans"
  fi
fi

echo "4/8 Utilisateur et code de l'appli…"
id "$KOZ_UTILISATEUR" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$KOZ_RACINE" --shell /bin/bash "$KOZ_UTILISATEUR"
mkdir -p "$KOZ_RACINE"
if [ ! -d "$KOZ_APPLI/.git" ]; then
  git clone -q -b "$BRANCHE" "$DEPOT" "$KOZ_APPLI"
fi
chown -R "$KOZ_UTILISATEUR:$KOZ_UTILISATEUR" "$KOZ_RACINE"
chmod 750 "$KOZ_RACINE"
usermod -aG "$KOZ_UTILISATEUR" caddy   # Caddy lit les photos (media) directement
[ -d "$KOZ_VENV" ] || sudo -u "$KOZ_UTILISATEUR" -H python3 -m venv "$KOZ_VENV"

echo "5/8 Réglages de l'appli (/etc/kozilou/env)…"
mkdir -p "$KOZ_ETC"
chown root:"$KOZ_UTILISATEUR" "$KOZ_ETC"
chmod 750 "$KOZ_ETC"
grep -q '^DJANGO_SECRET_KEY=' "$KOZ_ENV" 2>/dev/null || regler DJANGO_SECRET_KEY "$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
regler DJANGO_DEBUG 0
regler DJANGO_ALLOWED_HOSTS "$DOMAINE,www.$DOMAINE"
regler DJANGO_HEBERGEMENT vps
regler DJANGO_SQLITE_WAL 1
regler DJANGO_SAUVEGARDES_A_GARDER 14
regler DJANGO_CACHE_DOSSIER "$KOZ_RACINE/cache"

echo "6/8 Installation de l'appli (quelques minutes)…"
sudo -u "$KOZ_UTILISATEUR" -H bash "$KOZ_APPLI/deploiement/vps/etapes_appli.sh"

echo "7/8 Démarrage automatique, minuteur de nuit, HTTPS…"
cat > /etc/systemd/system/kozilou.service <<UNIT
[Unit]
Description=Kozilou (appli Django)
After=network.target

[Service]
User=$KOZ_UTILISATEUR
Group=$KOZ_UTILISATEUR
UMask=0027
WorkingDirectory=$KOZ_APPLI
EnvironmentFile=$KOZ_ENV
ExecStart=$KOZ_VENV/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 180 --access-logfile - --error-logfile -
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/kozilou-nuit.service <<UNIT
[Unit]
Description=Kozilou : tâches de nuit (sauvegarde, loyers, rappels, calendriers, banques)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=$KOZ_UTILISATEUR
Group=$KOZ_UTILISATEUR
UMask=0027
WorkingDirectory=$KOZ_APPLI
EnvironmentFile=$KOZ_ENV
ExecStart=/bin/bash $KOZ_APPLI/deploiement/vps/nuit.sh
UNIT
cat > /etc/systemd/system/kozilou-nuit.timer <<UNIT
[Unit]
Description=Kozilou : tâches de nuit à 3 h

[Timer]
OnCalendar=*-*-* 03:00:00
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
UNIT
cat > /etc/caddy/Caddyfile <<CADDY
# Kozilou — certificat HTTPS obtenu et renouvelé automatiquement par Caddy (Let's Encrypt)
$DOMAINE {
	encode zstd gzip
	request_body {
		max_size 100MB
	}
	header {
		Strict-Transport-Security "max-age=31536000"
		-Server
	}
	handle_path /media/* {
		root * $KOZ_APPLI/media
		file_server
	}
	handle {
		reverse_proxy 127.0.0.1:8000
	}
}

www.$DOMAINE {
	redir https://$DOMAINE{uri} permanent
}
CADDY
ln -sf "$KOZ_APPLI/deploiement/vps/mettre_a_jour.sh" /usr/local/bin/kozilou-maj
cat > /usr/local/bin/kozilou-manage <<'CMD'
#!/bin/bash
# Lance une commande de l'appli avec les réglages du serveur. Ex. : sudo kozilou-manage mesurer_pages
source /srv/kozilou/gestion-immo/deploiement/vps/commun.sh
doit_etre_root
kozilou_manage "$@"
CMD
chmod 755 /usr/local/bin/kozilou-manage "$KOZ_APPLI/deploiement/vps/"*.sh
systemctl daemon-reload
systemctl enable --now kozilou >/dev/null 2>&1
systemctl restart kozilou
systemctl enable --now kozilou-nuit.timer >/dev/null 2>&1
installer_minuteur_notifications
systemctl enable caddy >/dev/null 2>&1
systemctl restart caddy

echo "8/8 Vérifications…"
sleep 3
systemctl is-active --quiet kozilou && echo "  • Appli : démarrée" || echo "  • Appli : ERREUR (sudo journalctl -u kozilou -n 50)"
systemctl is-active --quiet caddy && echo "  • Caddy (HTTPS) : démarré" || echo "  • Caddy : ERREUR (sudo journalctl -u caddy -n 50)"
IP="$(curl -4 -s https://api.ipify.org || true)"
DNS="$(getent ahostsv4 "$DOMAINE" | awk 'NR==1{print $1}')"
if [ -n "$IP" ] && [ "$IP" = "$DNS" ]; then
  echo "  • DNS : $DOMAINE pointe bien vers ce serveur ($IP)"
else
  echo "  • DNS : $DOMAINE pointe vers « ${DNS:-rien} », ce serveur est $IP. Le certificat HTTPS sera pris dès que le DNS sera à jour."
fi
echo
echo "Installation terminée."
if ! kozilou_manage shell -c "from django.contrib.auth.models import User; exit(0 if User.objects.exists() else 1)" 2>/dev/null; then
  echo "La base est vide : transférez maintenant votre sauvegarde PythonAnywhere (étape suivante du guide :"
  echo "    sudo bash $KOZ_APPLI/deploiement/vps/restaurer.sh ~/sauvegarde-gestion-immo-….zip )"
else
  echo "Ouvrez https://$DOMAINE"
fi
