#!/bin/bash
# Étapes de mise à jour côté appli (lancé par mettre_a_jour.sh et restaurer.sh, sous l'utilisateur kozilou) :
# bibliothèques, sauvegarde, migrations, fichiers de style, reprises de données ponctuelles.
#   --reprises-deja-faites : la base vient de PythonAnywhere, où ces reprises ont déjà tourné → on les note faites
#   sans les relancer (elles pourraient sinon recréer ce que vous avez supprimé ou corrigé).
set -e
source "$(dirname "$0")/commun.sh"
cd "$KOZ_APPLI"
set -a; . "$KOZ_ENV"; set +a
PY="$KOZ_VENV/bin/python"

echo "  • Bibliothèques…"
"$KOZ_VENV/bin/pip" install -q --upgrade pip
"$KOZ_VENV/bin/pip" install -q -r requirements.txt gunicorn

echo "  • Sauvegarde avant mise à jour…"
if [ -f db.sqlite3 ]; then
  "$PY" manage.py shell -c "from patrimoine import sauvegarde; print('    ', sauvegarde.creer('maj').name)" \
    || { echo "ERREUR : la sauvegarde avant mise à jour a échoué, rien n'a été modifié."; exit 1; }
fi

echo "  • Base de données et fichiers de style…"
"$PY" manage.py migrate -v0
"$PY" manage.py migrer_espaces -v0
"$PY" manage.py collectstatic --noinput -v0

mkdir -p "$KOZ_FAIT"
temoin() { echo "$KOZ_FAIT/$(basename "$1").$(sha1sum "$1" | cut -c1-12)"; }
une_fois() {  # une_fois <fichier de référence> <commande…>
  local t; t="$(temoin "$1")"
  [ -f "$t" ] && return 0
  shift
  "$@" && touch "$t"
}
if [ "$1" = "--reprises-deja-faites" ]; then
  for f in donnees/prets.csv donnees/maj_*.py deploiement/maj_*.py; do [ -f "$f" ] && touch "$(temoin "$f")"; done
  touch "$KOZ_RACINE/.gestion-immo-syndics-importes" "$KOZ_RACINE/.gestion-immo-conciergerie-relue-lf"
  echo "  • Reprises de données : notées comme déjà faites (base venue de PythonAnywhere)."
fi
echo "  • Reprises de données ponctuelles…"
if [ -f donnees/prets.csv ]; then
  une_fois donnees/prets.csv "$PY" manage.py importer_prets donnees/prets.csv --appliquer | tail -1
fi
if [ -f donnees/Copro.csv ] && [ ! -f "$KOZ_RACINE/.gestion-immo-syndics-importes" ]; then
  "$PY" manage.py importer_airtable --copros donnees/Copro.csv --appliquer | tail -1 && touch "$KOZ_RACINE/.gestion-immo-syndics-importes"
fi
if [ ! -f "$KOZ_RACINE/.gestion-immo-conciergerie-relue-lf" ]; then
  "$PY" manage.py relire_conciergerie --appliquer | tail -1 && touch "$KOZ_RACINE/.gestion-immo-conciergerie-relue-lf"
fi
for maj in donnees/maj_*.py deploiement/maj_*.py; do
  [ -f "$maj" ] && { une_fois "$maj" "$PY" manage.py shell -c "exec(open('$maj', encoding='utf-8').read())" \
    || echo "    ATTENTION : $maj n'a pas pu s'appliquer (il sera retenté à la prochaine mise à jour)"; }
done

if "$PY" -c "import weasyprint; weasyprint.HTML(string='<p>ok</p>').write_pdf()" 2>/dev/null; then
  echo "  • PDF : OK"
else
  echo "  • PDF : NON DISPONIBLES (le reste de l'appli fonctionne)"
fi
