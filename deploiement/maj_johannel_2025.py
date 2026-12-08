# Reprise ponctuelle (2026-12-08, demandée par Fabien) : virements JOHANNEL de 2025 restés « à vérifier » sur le relevé,
# rapprochés des loyers du garage Saint Pierre qu'ils règlent (65 € par mois) :
#   - 330 € du 06/05/2025 = janvier à mai 2025 (70 € en mai : 5 € de trop gardés en avance) ;
#   - 130 € du 10/07/2025 = juillet et août 2025.
# Lancé une seule fois par deploiement/installer_pythonanywhere.sh ; une ligne déjà rapprochée n'est pas touchée.
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from patrimoine import rapprochement
from patrimoine.models import Bail, LigneReleve

VIREMENTS = [(date(2025, 5, 6), Decimal("330"), "2025-01", "2025-05"), (date(2025, 7, 10), Decimal("130"), "2025-07", "2025-08")]


def _maj_johannel_2025():
    for jour, montant, du, au in VIREMENTS:
        nom = f"Johannel {montant:.0f} € du {jour:%d/%m/%Y}"
        ligne = LigneReleve.objects.filter(date=jour, montant=montant).filter(
            Q(libelle__icontains="johan") | Q(detail__icontains="johan")).first()
        if ligne is None:
            print(f"    {nom} : ligne introuvable, rien fait.")
            continue
        if ligne.statut == LigneReleve.Statut.RAPPROCHEE:
            print(f"    {nom} : ligne déjà rapprochée, rien fait.")
            continue
        debut = date(*map(int, du.split("-")), 1)
        baux = [b for b in Bail.objects.filter(locataires__nom__icontains="johan").distinct()
                if (not b.date_debut or b.date_debut <= debut) and (not b.date_fin or b.date_fin >= debut)]
        if len(baux) != 1:
            print(f"    {nom} : {len(baux)} bail(s) trouvé(s) au lieu d'un, rien fait.")
            continue
        with transaction.atomic():
            p, erreur = rapprochement.loyers_des_mois(ligne, baux[0], du, au)
            if p is None:
                print(f"    {nom} : {erreur} Rien fait.")
                continue
            rapprochement.appliquer(ligne, p)
        print(f"    {nom} : {p.titre}.")


_maj_johannel_2025()
