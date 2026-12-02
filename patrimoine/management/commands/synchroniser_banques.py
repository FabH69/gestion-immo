"""Tâche quotidienne (lancée par l'appli à la 1re page du jour, ou planifiée) : récupère les opérations de chaque compte bancaire connecté à sa banque (Enable Banking).
Sans vous devant l'écran, les banques acceptent en général 4 récupérations par jour et par compte : une suffit."""
from django.core.management.base import BaseCommand

from patrimoine.enable_banking import ErreurBanque
from patrimoine.models import AccesBanque, SynchroBancaire
from patrimoine.views.synchro_banque import synchroniser


class Command(BaseCommand):
    help = "Synchronise le relevé des comptes bancaires connectés à leur banque"

    def handle(self, *args, **options):
        acces = AccesBanque.actuel()
        if acces is None:
            return
        for synchro in SynchroBancaire.objects.select_related("compte").filter(compte__actif=True).exclude(session_id=""):
            if not synchro.connecte:
                if synchro.expire:
                    self.stdout.write(f"{synchro.compte.nom} : accord avec {synchro.banque} terminé, à renouveler.")
                continue
            try:
                imp = synchroniser(acces, synchro)
            except Exception as e:  # noqa: BLE001 — un compte en erreur n'empêche pas de synchroniser les suivants
                if not isinstance(e, ErreurBanque):
                    e = f"erreur inattendue ({e.__class__.__name__} : {e})"
                synchro.dernier_message = f"Synchro automatique : {e}"[:255]
                synchro.save(update_fields=["dernier_message"])
                self.stdout.write(f"{synchro.compte.nom} : {e}")
            else:
                self.stdout.write(f"{synchro.compte.nom} : {imp.nb_nouvelles} nouvelle(s) ligne(s).")
