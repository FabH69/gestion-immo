from django.db import migrations, models


def alfab_a_partir_de_2025(apps, schema_editor):
    """SCI ALFAB : 2024 n'est pas reprise dans l'appli (demandé par Fabien le 25/12/2026), ses comptes sont suivis à partir
    de 2025 : plus de rappel de solde ni de justificatif pour 2024."""
    CompteBancaire = apps.get_model("patrimoine", "CompteBancaire")
    CompteBancaire.objects.filter(proprietaire__nom__icontains="ALFAB", suivi_depuis__isnull=True).update(suivi_depuis=2025)


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0174_mouvement_hors_gestion"),
    ]

    operations = [
        migrations.AddField(
            model_name="comptebancaire",
            name="suivi_depuis",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True, verbose_name="suivi à partir de l'année",
                help_text="Première année suivie dans l'appli, ex. 2025 : les années d'avant ne ressortent plus dans les rappels "
                          "(soldes au 31/12 à vérifier, sorties sans justificatif) et le solde au 1/1 de cette année ne reprend pas "
                          "le 31/12 de l'année d'avant : il se saisit sur la page de contrôle du solde. Vide : toutes les années."),
        ),
        migrations.RunPython(alfab_a_partir_de_2025, migrations.RunPython.noop),
    ]
