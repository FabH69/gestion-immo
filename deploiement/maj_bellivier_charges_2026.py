# Correction ponctuelle (2026-12-16, demandée par Fabien) : bail BELLIVIER à Vaugneray, sans charges (590 € charges
# comprises depuis août 2026, 584 € avant). Ses loyers de 2026 gardaient une part « charges » (14 € puis 20 €) d'un ancien
# découpage 570 € + charges : la 2072 et la Revue des comptes retiraient cette part comme des provisions pour charges et
# n'affichaient que 570 € par mois. Le loyer de chaque mois devient le montant dû entier, charges à 0 ; rien d'autre ne
# change (montant dû, paiements, statut). 2025 n'est pas touché (année déclarée).
# Lancé une seule fois par deploiement/installer_pythonanywhere.sh.
from datetime import date

from django.db import transaction

from patrimoine.models import Bail, Echeance


def _maj_bellivier_charges_2026():
    baux = list(Bail.objects.filter(locataires__nom__icontains="bellivier", lot__bien__nom__icontains="vaugneray").distinct())
    if len(baux) != 1:
        print(f"    Bellivier : {len(baux)} bail(s) trouvé(s) au lieu d'un, rien fait.")
        return
    bail = baux[0]
    if bail.charges:
        print(f"    Bellivier : le bail a {bail.charges} € de charges, rien fait.")
        return
    faits = []
    with transaction.atomic():
        for e in Echeance.objects.filter(bail=bail, nature=Echeance.Nature.LOYER, periode__gte=date(2026, 1, 1), charges__gt=0):
            faits.append(f"{e.periode:%m/%Y} {e.loyer_hc} + {e.charges}")
            e.loyer_hc, e.charges = e.loyer_hc + e.charges, 0
            e.save(update_fields=["loyer_hc", "charges"])
        if bail.mode_charges == "provision":
            bail.mode_charges = "aucune"
            bail.save(update_fields=["mode_charges"])
    print(f"    Bellivier : {len(faits)} loyer(s) 2026 sans charges ({', '.join(faits) or 'déjà fait'}).")


_maj_bellivier_charges_2026()
