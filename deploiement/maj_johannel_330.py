# Reprise ponctuelle (2026-12-08, demandée par Fabien) : le virement JOHANNEL de 330 € du 06/05/2025 règle les loyers
# du garage Saint Pierre de janvier à mai 2025 (65 € par mois, 70 € en mai : 5 € de trop gardés en avance).
# Lancé une seule fois par deploiement/installer_pythonanywhere.sh ; ne fait rien si la ligne est déjà rapprochée.
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from patrimoine import rapprochement
from patrimoine.models import Bail, LigneReleve


def _maj_johannel_330():
    lignes = LigneReleve.objects.filter(date=date(2025, 5, 6), montant=Decimal("330")).filter(
        Q(libelle__icontains="johan") | Q(detail__icontains="johan"))
    ligne = lignes.first()
    if ligne is None:
        print("    Johannel 330 € : ligne du 06/05/2025 introuvable, rien fait.")
        return
    if ligne.statut == LigneReleve.Statut.RAPPROCHEE:
        print("    Johannel 330 € : ligne déjà rapprochée, rien fait.")
        return
    baux = [b for b in Bail.objects.filter(locataires__nom__icontains="johan").distinct()
            if (not b.date_debut or b.date_debut <= date(2025, 1, 31)) and (not b.date_fin or b.date_fin >= date(2025, 5, 1))]
    if len(baux) != 1:
        print(f"    Johannel 330 € : {len(baux)} bail(s) trouvé(s) au lieu d'un, rien fait.")
        return
    with transaction.atomic():
        p, erreur = rapprochement.loyers_des_mois(ligne, baux[0], "2025-01", "2025-05")
        if p is None:
            print(f"    Johannel 330 € : {erreur} Rien fait.")
            return
        rapprochement.appliquer(ligne, p)
    print(f"    Johannel 330 € : {p.titre}.")


_maj_johannel_330()
