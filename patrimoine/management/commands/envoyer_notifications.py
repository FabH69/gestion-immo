"""Résumé du jour sur le téléphone (Paramètres › Notifications), à l'heure choisie par chaque utilisateur.

    python manage.py envoyer_notifications

Sur le serveur : minuteur kozilou-notifications, toutes les heures. Un utilisateur ne reçoit qu'un résumé par jour,
et seulement s'il y a quelque chose à signaler."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Envoie le résumé du jour aux téléphones abonnés dont l'heure est passée"

    def handle(self, *args, **options):
        from patrimoine import notifications

        n = notifications.envoyer_resumes()
        self.stdout.write(f"{n} résumé(s) envoyé(s)" if n else "rien à envoyer")
