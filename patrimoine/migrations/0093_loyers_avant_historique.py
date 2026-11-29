from django.db import migrations


def solder(apps, schema_editor):
    """Loyers d'avant le premier mois de l'historique repris d'un logement (ex. décembre 2022 de M. Lassus, Saint
    Pierre 2, 341,97 € « en retard ») : retirés s'ils n'ont aucun paiement, sinon soldés par une remise « Antérieur à
    l'historique repris ». Une base sans historique repris n'est pas touchée."""
    from patrimoine.reprise_historique import NOTE, solder_avant_historique

    if apps.get_model("patrimoine", "Versement").objects.filter(notes__startswith=NOTE).exists():
        solder_avant_historique()


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0092_loyers_hors_dates_du_bail"),
    ]

    operations = [
        migrations.RunPython(solder, migrations.RunPython.noop),
    ]
