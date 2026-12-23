"""Fusion : 0152_dotations_comptable (PR 279) et 0153_note_de_frais_associe (PR 277) partaient toutes deux de 0151."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("patrimoine", "0152_dotations_comptable"),
        ("patrimoine", "0153_note_de_frais_associe"),
    ]

    operations = []
