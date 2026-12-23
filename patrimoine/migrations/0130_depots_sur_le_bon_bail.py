"""Dépôts de garantie encaissés sur le mauvais bail : un encaissement daté du temps où le locataire louait un autre
logement (ex. caution versée en 2025 pour le Studio, enregistrée sur son bail du T1 bis de 2026) revient sur le bail
en cours à cette date. Le paiement reçu dont il est une part suit, s'il ne règle aucun loyer du mauvais bail."""

from datetime import timedelta

from django.db import migrations

AVANCE_DEPOT_JOURS, MARGE_SORTIE_JOURS = 120, 45  # comme Bail.couvre_paiement


def _couvre(bail, jour):
    if bail.date_debut and jour < bail.date_debut - timedelta(days=AVANCE_DEPOT_JOURS):
        return False
    return not (bail.date_fin and jour > bail.date_fin + timedelta(days=MARGE_SORTIE_JOURS))


def remettre_sur_le_bon_bail(apps, schema_editor):
    Bail = apps.get_model("patrimoine", "Bail")
    MouvementDepot = apps.get_model("patrimoine", "MouvementDepot")
    Paiement = apps.get_model("patrimoine", "Paiement")
    for m in MouvementDepot.objects.filter(type="encaissement").select_related("bail", "versement"):
        bail = m.bail
        if _couvre(bail, m.date):
            continue
        autre = (Bail.objects.filter(locataires__in=bail.locataires.all(), date_debut__lte=m.date)
                 .exclude(pk=bail.pk).exclude(date_fin__lt=m.date).distinct().order_by("-date_debut").first())
        if not autre:
            continue
        m.bail = autre
        m.save(update_fields=["bail"])
        v = m.versement
        if v and v.bail_id == bail.pk and not Paiement.objects.filter(versement=v).exclude(echeance__bail=autre).exists():
            v.bail = autre
            v.save(update_fields=["bail"])


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0129_pret_assurance_deleguee"),
    ]

    operations = [
        migrations.RunPython(remettre_sur_le_bon_bail, migrations.RunPython.noop),
    ]
