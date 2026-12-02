#!/bin/bash
# Synchro des relevés de banque seule (Enable Banking), pour une tâche planifiée à part, par exemple chaque soir :
#     PythonAnywhere › onglet Tasks › Daily, heure en UTC (23 h à Paris = 22:00 UTC l'hiver, 21:00 UTC l'été)
#     bash ~/gestion-immo/deploiement/synchro_banques.sh
# Un accord expiré est simplement sauté (alerte « Renouveler l'accord » sur l'accueil) ; une erreur sur un compte
# n'empêche pas les autres.
APPLI="$HOME/gestion-immo"
VENV="$HOME/.virtualenvs/gestion-immo"
DOMAINE="$(echo "$USER" | tr 'A-Z' 'a-z').pythonanywhere.com"
cd "$APPLI" || exit 1
export DJANGO_SECRET_KEY="$(cat "$HOME/.gestion-immo-secret" 2>/dev/null)" DJANGO_DEBUG=0 DJANGO_ALLOWED_HOSTS="$DOMAINE"
"$VENV/bin/python" manage.py synchroniser_banques
