from django.db import migrations


def refaire(apps, schema_editor):
    """Mois d'entrée d'un nouveau locataire repris de l'ancien suivi (Mme Picot, Chazay, novembre 2025 : 653,33 €) :
    la reprise donnait d'abord une part au locataire sortant (2 jours) et laissait un impayé fictif au nouveau. Seuls
    les logements où une part est partie au locataire sortant le mois d'une entrée sont repris ; la répartition y est
    refaite (comme le bouton « Refaire la répartition de l'historique »)."""
    import calendar

    # base sans bail (base neuve, base de test) : rien à faire. Évite de lire la table des baux avec le modèle actuel,
    # dont les colonnes ajoutées par les migrations suivantes n'existent pas encore.
    from patrimoine.models import Bail, Lot, Versement

    if not Bail.objects.exists():  # SELECT 1 : sans les colonnes
        return
    from patrimoine.reprise_historique import NOTE, reconstruire

    lots = set()
    for v in Versement.objects.filter(notes__startswith=NOTE, annule=False, bail__date_fin__isnull=False).select_related("bail"):
        mois = v.date.replace(day=1)
        fin = mois.replace(day=calendar.monthrange(mois.year, mois.month)[1])
        if mois <= v.bail.date_fin <= fin and Bail.objects.filter(
                lot_id=v.bail.lot_id, date_debut__gte=mois, date_debut__lte=fin).exclude(pk=v.bail_id).exists():
            lots.add(v.bail.lot_id)
    if lots:
        reconstruire(lots=list(Lot.objects.filter(pk__in=lots)))
    fin_bail_avant_picot()


def fin_bail_avant_picot():
    """Chazay : le bail d'avant Mme Picot a été fermé automatiquement la veille de son entrée (02/11/2025), alors que le
    locataire est parti le 30/10/2025 (dit par Fabien le 29/11/2026). Date de fin corrigée : le loyer de 2 jours de
    novembre, jamais payé, est retiré par le nettoyage habituel après un départ."""
    from datetime import date

    from patrimoine.models import Bail

    for picot in Bail.objects.filter(locataires__nom__iexact="PICOT", date_debut=date(2025, 11, 3)).distinct():
        for ancien in Bail.objects.filter(lot_id=picot.lot_id, date_fin=date(2025, 11, 2)).exclude(pk=picot.pk):
            ancien.date_fin, ancien.actif = date(2025, 10, 30), False
            ancien.save()


class Migration(migrations.Migration):

    dependencies = [
        # réunit les trois mises à jour arrivées avec les PR 123, 124 et 125 : une seule suite de migrations
        ("patrimoine", "0093_loyers_avant_historique"),
        ("patrimoine", "0094_reprise_sans_centimes_reportes"),
        ("patrimoine", "0093_edl_repris_de_la_sortie"),
    ]

    operations = [
        migrations.RunPython(refaire, migrations.RunPython.noop),
    ]
