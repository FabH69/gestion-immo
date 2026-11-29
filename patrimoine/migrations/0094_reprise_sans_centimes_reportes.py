from django.db import migrations


def refaire_la_repartition(apps, schema_editor):
    """Paiements repris de l'historique : quelques centimes de trop sur un mois (prorata d'entrée arrondi par l'ancien
    suivi) restent sur ce mois au lieu de couper chaque loyer suivant en deux (699,67 € + 0,33 €). Une base sans
    paiement repris n'est pas touchée."""
    from patrimoine.reprise_historique import NOTE

    if not apps.get_model("patrimoine", "Versement").objects.filter(notes__startswith=NOTE).exists():
        return
    from patrimoine.reprise_historique import reconstruire

    reconstruire()


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0093_reduction_loyers_payes_en_partie"),
    ]

    operations = [
        migrations.RunPython(refaire_la_repartition, migrations.RunPython.noop),
    ]
