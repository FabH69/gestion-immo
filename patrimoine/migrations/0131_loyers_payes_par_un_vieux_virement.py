"""Loyers réglés par un virement bien plus ancien (Johannel : virements du relevé du 16/09/2025 sur octobre à décembre
2026) : la part est retirée, le loyer redevient dû et l'argent reste en avance sur le paiement reçu (Contrôles › avances
non utilisées). Virement du relevé : plus de 2 mois avant le loyer ; autre paiement : plus d'un an. Fusionne aussi les
deux migrations 0130."""
from django.db import migrations


def _plus_mois(d, n):
    m = d.month - 1 + n
    return d.replace(year=d.year + m // 12, month=m % 12 + 1, day=1)


def retirer(apps, schema_editor):
    from decimal import Decimal

    from django.db.models import Sum

    Paiement = apps.get_model("patrimoine", "Paiement")
    Echeance = apps.get_model("patrimoine", "Echeance")
    LigneReleve = apps.get_model("patrimoine", "LigneReleve")
    du_releve = set(LigneReleve.objects.exclude(versement=None).values_list("versement_id", flat=True))
    touches = set()
    for p in Paiement.objects.select_related("versement", "echeance").exclude(versement__notes__startswith="Repris du suivi historique"):
        limite = _plus_mois(p.versement.date, 2 if p.versement_id in du_releve else 12)
        if p.echeance.periode > limite:
            touches.add(p.echeance_id)
            p.delete()
    for e in Echeance.objects.filter(pk__in=touches):
        paye = Paiement.objects.filter(echeance=e).aggregate(s=Sum("montant"))["s"] or Decimal(0)
        total = e.loyer_hc + e.charges
        e.statut = "paye" if paye + (e.remise or 0) >= total else ("partiel" if paye > 0 else "a_payer")
        e.save(update_fields=["statut"])


class Migration(migrations.Migration):
    dependencies = [
        ("patrimoine", "0130_depots_sur_le_bon_bail"),
        ("patrimoine", "0130_regle_montant_annee"),
    ]

    operations = [migrations.RunPython(retirer, migrations.RunPython.noop)]
