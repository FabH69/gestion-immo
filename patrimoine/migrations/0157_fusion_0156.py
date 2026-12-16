"""Fusion des deux migrations 0156 arrivées en même temps (PR 286 : loyers en retard à tort ; PR 287 : associé ou
virement interne). Ne change rien en base."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("patrimoine", "0156_associe_ou_virement_interne"),
        ("patrimoine", "0156_loyers_retard_a_tort"),
    ]

    operations = []
