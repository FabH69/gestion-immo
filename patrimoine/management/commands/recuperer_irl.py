"""Récupère les indices IRL de l'Insee (lancée chaque jour par la tâche quotidienne)."""
from django.core.management.base import BaseCommand

from patrimoine import irl


class Command(BaseCommand):
    help = "Récupère les valeurs de l'IRL (indice de référence des loyers) sur l'API de l'Insee"

    def handle(self, *args, **options):
        self.stdout.write(irl.recuperer())
