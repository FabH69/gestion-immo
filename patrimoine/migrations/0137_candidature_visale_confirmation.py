# Champs Visale de la candidature et date d'envoi du message de confirmation.
# Après 0136 (PR 225, qui place 0136 après 0133).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0136_loyers_payes_par_un_vieux_virement"),
    ]

    operations = [
        migrations.AddField(
            model_name="candidature",
            name="confirmation_envoyee_le",
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name="message de confirmation envoyé le"),
        ),
        migrations.AddField(
            model_name="candidature",
            name="visale_montant_max",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True,
                                      verbose_name="Visale : loyer maximum garanti (€ charges comprises)"),
        ),
        migrations.AddField(
            model_name="candidature",
            name="visale_numero",
            field=models.CharField(blank=True, max_length=30, verbose_name="Visale : n° de visa"),
        ),
        migrations.AddField(
            model_name="candidature",
            name="visale_validite",
            field=models.DateField(blank=True, null=True, verbose_name="Visale : visa valable jusqu'au"),
        ),
    ]
