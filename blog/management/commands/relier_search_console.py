"""Plan B quand Search Console refuse d'ajouter le compte de service (« adresse e-mail introuvable ») :
le compte de service prouve lui-même qu'il gère le domaine par une ligne TXT dans le DNS, puis s'ajoute la propriété.

    sudo kozilou-manage relier_search_console

1er lancement : affiche la ligne TXT à ajouter chez OVH. Relancer la même commande une fois la ligne ajoutée :
Google la lit, le compte devient propriétaire validé de la propriété, puis une première vérification est faite.
Les droits d'écriture ne servent qu'ici ; la vérification de chaque nuit reste en lecture seule."""
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from blog import search_console as sc


class Command(BaseCommand):
    help = "Relie le compte de service à Search Console par une ligne TXT dans le DNS (si l'ajout d'utilisateur échoue)"

    def handle(self, *args, **options):
        try:
            cle = sc.lire_cle()
            if not cle:
                raise sc.ErreurGoogle("aucune clé Google n'est déposée sur le serveur : lancez d'abord configurer_search_console.sh.")
            self.stdout.write(f"Compte de service : {cle['client_email']}")
            valeur = sc.ligne_dns(cle)
            if not sc.valider_domaine(cle):
                self.stdout.write(
                    f"\nGoogle ne voit pas encore la ligne TXT. Ajoutez-la dans la zone DNS de {sc.domaine()} chez OVH "
                    "(Domaines › kozilou.fr › Zone DNS › Ajouter une entrée › TXT), SANS supprimer la ligne "
                    "google-site-verification qui existe déjà :\n"
                    "    Sous-domaine : @ (la racine du domaine)\n"
                    "    TTL          : par défaut\n"
                    f"    Valeur       : {valeur}\n"
                    "\nAttendez 10 à 30 minutes, puis relancez exactement la même commande.")
                return
            self.stdout.write(f"Domaine {sc.domaine()} validé : le compte de service en est propriétaire validé.")
            sc.ajouter_propriete(cle)
            self.stdout.write(f"Propriété {sc.propriete()} ajoutée au compte de service.")
        except sc.ErreurGoogle as e:
            raise CommandError(str(e))
        self.stdout.write("Première vérification auprès de Google…")
        try:
            call_command("verifier_indexation", stdout=self.stdout, stderr=self.stderr)
        except CommandError as e:
            self.stdout.write(f"Pas encore : {e}\nGoogle met parfois quelques minutes à prendre en compte le nouveau "
                              "propriétaire. Réessayez plus tard : Paramètres › Indexation Google › « Vérifier maintenant ».")
            return
        self.stdout.write("C'est réglé : ouvrez Paramètres › Indexation Google dans l'appli.")
