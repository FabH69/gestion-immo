"""Tâche quotidienne : relève les factures électroniques reçues par chaque propriétaire connecté à la plateforme
agréée (Super PDP) et les range dans les factures « à classer » quand le bien est connu."""
from django.core.management.base import BaseCommand

from patrimoine import plateforme_agreee


class Command(BaseCommand):
    help = "Relève les factures électroniques reçues sur la plateforme agréée (Super PDP)"

    def handle(self, *args, **options):
        for ligne in plateforme_agreee.relever_tout():
            self.stdout.write(ligne)
