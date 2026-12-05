"""Relit les factures de conciergerie importées avant que leur modèle soit reconnu (fournisseur lu dans le pied de page,
comme « MMA » ou « Caisse d'Épargne », tout en Ménage ou au revenu du mois) et les répartit en commission, ménage,
consommables et autres frais, comme à l'import.

    python manage.py relire_conciergerie              # liste ce qui serait relu
    python manage.py relire_conciergerie --appliquer  # relit réellement

Seules les pièces avec un PDF, pas encore réparties (rapprochées du relevé ou non : leurs parts sont alors payées le même jour), d'un bien qui a un logement en courte durée,
hors années verrouillées, sont regardées ; un PDF qui n'est pas une facture de conciergerie est laissé tel quel.
La commande peut être relancée sans risque : une facture déjà répartie n'est plus relue.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from patrimoine import conciergerie
from patrimoine.lecture_factures import texte_pdf
from patrimoine.models import AnneeCloturee, DeclarationFaite, PieceComptable


class Command(BaseCommand):
    help = "Relit et répartit les factures de conciergerie importées avant que leur modèle soit reconnu."

    def add_arguments(self, parser):
        parser.add_argument("--appliquer", action="store_true", help="Relit réellement (sinon, liste seulement).")

    def handle(self, *args, appliquer=False, **options):
        fermees, declares = AnneeCloturee.annees(), DeclarationFaite.verrous()
        pieces = (PieceComptable.objects.exclude(fichier="").filter(piece_mere=None, parts=None, bien__isnull=False)
                  .select_related("bien").order_by("date", "pk"))
        relues = 0
        for piece in pieces:
            if piece.est_verrouillee(fermees, declares) or not conciergerie.lot_de_la_facture(piece.bien):
                continue
            if not appliquer:
                try:
                    with piece.fichier.open("rb") as f:
                        ok = conciergerie.est_une_facture(texte_pdf(f))
                except (FileNotFoundError, OSError):
                    ok = False
                if ok:
                    relues += 1
                    self.stdout.write(f"  à relire : pièce n° {piece.pk} {piece.fournisseur} {piece.montant} € du {piece.date} – {piece.bien}")
                continue
            avant = f"{piece.fournisseur} {piece.montant} €"
            with transaction.atomic():
                principale = conciergerie.relire(piece)
            if principale:
                relues += 1
                self.stdout.write(f"  relue : pièce n° {piece.pk} ({avant}) → {principale.fournisseur}, total "
                                  f"{conciergerie._e(sum(x.montant or 0 for x in [principale, *principale.parts.all()]))}")
        verbe = "relue(s) et répartie(s)" if appliquer else "à relire (ajoutez --appliquer)"
        self.stdout.write(f"Factures de conciergerie {verbe} : {relues}")
