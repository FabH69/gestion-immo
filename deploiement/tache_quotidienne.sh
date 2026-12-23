#!/bin/bash
# Tâche quotidienne. Compte PythonAnywhere GRATUIT : rien à faire, l'appli la lance elle-même à la première page
# ouverte dans la journée (patrimoine/tache_quotidienne.py). Compte payant : on peut aussi la planifier
# (onglet Tasks › Daily, par exemple à 05:00 UTC) ; elle ne tourne alors pas une 2e fois le même jour.
#     bash ~/gestion-immo/deploiement/tache_quotidienne.sh
# Envois automatiques (quittances, relances…), mail des rappels (le jour choisi sur chaque rappel), relit les calendriers .ics et synchronise les comptes bancaires connectés.
APPLI="$HOME/gestion-immo"
VENV="$HOME/.virtualenvs/gestion-immo"
DOMAINE="$(echo "$USER" | tr 'A-Z' 'a-z').pythonanywhere.com"
cd "$APPLI" || exit 1
export DJANGO_SECRET_KEY="$(cat "$HOME/.gestion-immo-secret" 2>/dev/null)" DJANGO_DEBUG=0 DJANGO_ALLOWED_HOSTS="$DOMAINE"
# Mails des rappels, calendriers .ics, synchro des banques ; rien si l'appli l'a déjà lancée aujourd'hui
"$VENV/bin/python" manage.py tache_quotidienne
