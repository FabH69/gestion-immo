"""Statut des loyers recalculé d'après leurs paiements : un loyer payé en entier mais resté « partiel » ou « à payer »
(compte rendu de l'agence réenregistré avec d'autres charges, même montant encaissé : le statut n'était pas remis à jour)
ressortait en « Retard » dans « À encaisser » avec un reste dû nul (Pontcharra, M. FILAIRE, mai et juin 2025).
Même règle que Echeance.mettre_a_jour_statut ; seuls les loyers dont le statut change sont enregistrés."""
from decimal import Decimal

from django.db import migrations
from django.db.models import Sum


def recalculer(apps, schema_editor):
    Echeance = apps.get_model("patrimoine", "Echeance")
    n = 0
    for e in Echeance.objects.annotate(paye=Sum("paiements__montant")).iterator():
        paye = e.paye or Decimal(0)
        if paye + (e.remise or 0) >= e.loyer_hc + e.charges:
            statut = "paye"
        elif paye > 0:
            statut = "partiel"
        else:
            statut = "a_payer"
        if statut != e.statut:
            Echeance.objects.filter(pk=e.pk).update(statut=statut)
            n += 1
    if n:
        print(f"\n  Statut recalculé pour {n} loyer(s).")


class Migration(migrations.Migration):
    dependencies = [
        ("patrimoine", "0155_bail_garage"),
    ]

    operations = [
        migrations.RunPython(recalculer, migrations.RunPython.noop),
    ]
