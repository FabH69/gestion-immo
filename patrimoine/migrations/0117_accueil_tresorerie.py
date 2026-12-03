"""Accueil : bloc « Trésorerie » ajouté à côté de « Comptabilité à faire », et « Actions rapides » en pleine largeur juste
sous les chiffres clés. Les accueils déjà personnalisés sont rangés pareil (le reste de leurs choix est gardé)."""

from django.db import migrations


def ranger(blocs):
    blocs = [dict(b) for b in blocs if isinstance(b, dict)]
    codes = [b.get("code") for b in blocs]
    if "actions" in codes:
        actions = blocs.pop(codes.index("actions"))
        actions["place"] = "largeur"
        codes = [b.get("code") for b in blocs]
        blocs.insert(codes.index("chiffres") + 1 if "chiffres" in codes else 0, actions)
    codes = [b.get("code") for b in blocs]
    if "tresorerie" not in codes:
        treso = {"code": "tresorerie", "visible": True, "place": "droite", "donnees": ["lignes", "soldes"], "libelles": {},
                 "vues": ["lignes", "soldes"]}
        blocs.insert(codes.index("compta") + 1 if "compta" in codes else len(blocs), treso)
    return blocs


def appliquer(apps, schema_editor):
    PreferencesAccueil = apps.get_model("patrimoine", "PreferencesAccueil")
    for p in PreferencesAccueil.objects.all():
        reglages = p.reglages if isinstance(p.reglages, dict) else {}
        if not isinstance(reglages.get("blocs"), list):
            continue
        p.reglages = {**reglages, "blocs": ranger(reglages["blocs"])}
        p.save(update_fields=["reglages"])


class Migration(migrations.Migration):
    dependencies = [("patrimoine", "0115_compte_tresorerie_virements")]
    operations = [migrations.RunPython(appliquer, migrations.RunPython.noop)]
