from django.db import migrations


def recalculer(apps, schema_editor):
    """Réductions temporaires saisies après le paiement (partiel) du loyer réduit : le loyer du mois n'avait pas été
    recalculé et restait en impayé.
    Les loyers des mois de réduction, non soldés et non corrigés à la main, sont recalculés et leur statut remis à jour."""
    # base sans réduction (base neuve, base de test) : rien à faire. Évite de lire la table des baux avec le modèle
    # actuel, dont les colonnes ajoutées par les migrations suivantes n'existent pas encore.
    from patrimoine.models import Bail

    if not Bail.objects.filter(reduction_montant__gt=0, reduction_debut__isnull=False).exists():  # SELECT 1 : sans les colonnes
        return

    for bail in Bail.objects.filter(reduction_montant__gt=0, reduction_debut__isnull=False):
        mois = bail.mois_de_reduction()
        for e in bail.echeances.filter(periode__in=mois):
            e.actualiser_loyer(meme_si_paye_en_partie=True)


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0092_loyers_hors_dates_du_bail"),
    ]

    operations = [
        migrations.RunPython(recalculer, migrations.RunPython.noop),
    ]
