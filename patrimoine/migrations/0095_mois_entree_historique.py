from django.db import migrations


def refaire(apps, schema_editor):
    """Mois d'entrée d'un nouveau locataire repris de l'ancien suivi (Mme Picot, Chazay, novembre 2025 : 653,33 €) :
    la reprise donnait d'abord une part au locataire sortant (2 jours) et laissait un impayé fictif au nouveau. Seuls
    les logements où une part est partie au locataire sortant le mois d'une entrée sont repris ; la répartition y est
    refaite (comme le bouton « Refaire la répartition de l'historique »)."""
    import calendar

    from patrimoine.models import Bail, Lot, Versement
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
