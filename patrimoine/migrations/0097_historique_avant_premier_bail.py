from django.db import migrations


def supprimer(apps, schema_editor):
    """Lignes de l'ancien suivi d'avant le premier bail saisi du logement (ex. Saint Pierre 2, décembre 2016 → juin 2021,
    premier bail M. Lassus le 30/06/2021) : supprimées. Gardées si l'année est déjà déclarée ou bloquée pour ce bien, ou
    si le bien a des factures cette année-là. Loyers et paiements reçus non touchés."""
    if not apps.get_model("patrimoine", "EncaissementHistorique").objects.exists():
        return
    from patrimoine.reprise_historique import supprimer_avant_premier_bail

    supprimer_avant_premier_bail()


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0096_revision_non_appliquee"),
    ]

    operations = [
        migrations.RunPython(supprimer, migrations.RunPython.noop),
    ]
