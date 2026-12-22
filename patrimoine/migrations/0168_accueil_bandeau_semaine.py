"""Accueil en bandeau (décembre 2026) : « À faire » passe avant « Comptabilité à faire » dans la colonne de gauche et le
nouveau bloc « Cette semaine » se place sous « Trésorerie ». Les accueils déjà personnalisés sont rangés pareil
(le reste de leurs choix est gardé)."""

from django.db import migrations


def ranger(blocs):
    blocs = [dict(b) for b in blocs if isinstance(b, dict)]
    codes = [b.get("code") for b in blocs]
    if "a_faire" in codes and "compta" in codes and codes.index("a_faire") > codes.index("compta"):
        a_faire = blocs.pop(codes.index("a_faire"))
        blocs.insert(codes.index("compta"), a_faire)
    codes = [b.get("code") for b in blocs]
    if "semaine" not in codes:
        semaine = {"code": "semaine", "visible": True, "place": "droite", "donnees": None, "libelles": {}}
        blocs.insert(codes.index("tresorerie") + 1 if "tresorerie" in codes else len(blocs), semaine)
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
    dependencies = [("patrimoine", "0167_envois_boutons")]
    operations = [migrations.RunPython(appliquer, migrations.RunPython.noop)]
