#!/bin/bash
# Relie Kozilou à Google Search Console (Paramètres › Indexation Google) : range la clé du compte de service Google.
#     sudo bash /srv/kozilou/gestion-immo/deploiement/vps/configurer_search_console.sh /root/cle-google.json
# Avant : clé .json créée dans Google Cloud et envoyée sur le serveur par scp (pas à pas sur la page de l'appli).
# La clé va dans /etc/kozilou (propriétaire root, lisible par l'appli seule, hors du dépôt et des sauvegardes) ;
# la copie envoyée est effacée.
set -e
source "$(dirname "$(readlink -f "$0")")/commun.sh"
doit_etre_root
SOURCE="$1"
CIBLE="$KOZ_ETC/google-search-console.json"
if [ -z "$SOURCE" ] || [ ! -f "$SOURCE" ]; then
  echo "Donnez le fichier envoyé, par exemple : sudo bash $0 /root/cle-google.json"
  exit 1
fi
if ! python3 - "$SOURCE" <<'PY'
import json, sys
try:
    c = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit("Ce fichier n'est pas un .json lisible.")
if c.get("type") != "service_account" or not c.get("client_email") or not c.get("private_key"):
    sys.exit("Ce fichier n'est pas une clé de compte de service Google (« type »: « service_account »).")
print("Compte de service :", c["client_email"])
PY
then
  echo "Rien n'a changé."
  exit 1
fi
install -o root -g "$KOZ_UTILISATEUR" -m 640 "$SOURCE" "$CIBLE"
shred -u "$SOURCE" 2>/dev/null || rm -f "$SOURCE"
echo "Clé rangée dans $CIBLE (copie envoyée effacée)."
echo "Première vérification auprès de Google…"
kozilou_manage verifier_indexation || {
  echo "La clé est rangée, mais Google refuse encore : lisez le message ci-dessus (étapes 2 et 4 du pas à pas)."
  echo "Une fois corrigé : Paramètres › Indexation Google › « Vérifier maintenant »."
  echo "Si Search Console refuse d'ajouter le compte (« adresse e-mail introuvable ») : plan B, sudo kozilou-manage relier_search_console"
  exit 1
}
echo "C'est réglé : ouvrez Paramètres › Indexation Google dans l'appli."
