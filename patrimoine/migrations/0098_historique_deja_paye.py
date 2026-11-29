from django.db import migrations


def reprendre(apps, schema_editor):
    """Lignes de l'ancien suivi gardées parce qu'un paiement était déjà enregistré ce mois-là (Saint Pierre 2, janvier à
    juin 2026…) : retirées quand ce paiement couvre leur montant (doublon : les états et déclarations les ignoraient
    déjà), reprises à la place d'un « Supposé réglé ». Celles où le paiement saisi est plus petit restent, à vérifier."""
    EncaissementHistorique = apps.get_model("patrimoine", "EncaissementHistorique")
    Paiement = apps.get_model("patrimoine", "Paiement")
    if not EncaissementHistorique.objects.exists():
        return
    payes = {(lot, d.year, d.month) for lot, d in Paiement.objects.values_list("echeance__bail__lot_id", "date")}
    pks = [pk for pk, lot, mois in EncaissementHistorique.objects.values_list("pk", "lot_id", "mois")
           if (lot, mois.year, mois.month) in payes]
    if not pks:
        return
    from patrimoine.models import EncaissementHistorique as Historique
    from patrimoine.reprise_historique import convertir

    convertir(Historique.objects.filter(pk__in=pks))


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0097_historique_avant_premier_bail"),
    ]

    operations = [
        migrations.RunPython(reprendre, migrations.RunPython.noop),
    ]
