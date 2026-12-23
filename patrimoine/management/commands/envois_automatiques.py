"""Envois automatiques du jour (quittances, avis d'échéance, relances d'impayé, attestations d'assurance), selon
Paramètres › Envois et automatisations › Envois automatiques. Lancé par la tâche quotidienne.

    python manage.py envois_automatiques"""
from django.core.management.base import BaseCommand

from patrimoine import envois_auto


class Command(BaseCommand):
    help = "Prépare et envoie les envois automatiques du jour"

    def handle(self, *args, **options):
        self.stdout.write(envois_auto.executer())
