"""Lance la tâche quotidienne (mails des rappels, calendriers, banques) si elle n'a pas déjà tourné aujourd'hui —
pour un compte PythonAnywhere payant qui la planifie ; sinon l'appli la lance à la 1re page du jour."""
from django.core.management.base import BaseCommand

from patrimoine import tache_quotidienne


class Command(BaseCommand):
    help = "Tâche quotidienne : mails des rappels, calendriers .ics, synchro des banques (une fois par jour)"

    def add_arguments(self, parser):
        parser.add_argument("--forcer", action="store_true", help="La relancer même si elle a déjà tourné aujourd'hui")

    def handle(self, *args, **options):
        if not (tache_quotidienne.prendre() or options["forcer"]):
            self.stdout.write("Déjà faite aujourd'hui.")
            return
        for ligne in tache_quotidienne.lancer():
            self.stdout.write(ligne)
