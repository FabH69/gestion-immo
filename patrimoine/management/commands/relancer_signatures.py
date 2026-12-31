"""Relances automatiques des signatures électroniques en attente (Paramètres › Signature électronique).

    python manage.py relancer_signatures

Lancée chaque jour par la tâche quotidienne (patrimoine/tache_quotidienne.py)."""
from django.core.management.base import BaseCommand

from patrimoine import signature


class Command(BaseCommand):
    help = "Relance par mail ceux qui n'ont pas encore signé et prévient le bailleur quand rien ne bouge"

    def handle(self, *args, **options):
        envoyees, alertes = signature.relancer()
        if not envoyees and not alertes:
            self.stdout.write("Aucune relance de signature aujourd'hui.")
            return
        self.stdout.write(f"{envoyees} relance(s) de signature envoyée(s)" + (f", {alertes} bailleur(s) prévenu(s)" if alertes else "") + ".")
