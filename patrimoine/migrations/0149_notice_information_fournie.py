"""Notice d'information (arrêté du 29 mai 2015 dans sa version modifiée par l'arrêté du 9 octobre 2026, en vigueur le 18 octobre 2026) livrée avec l'appli,
comme les décrets 87-712 et 87-713 : le document annexe « Notice d'information » pointe vers ce fichier
tant qu'aucun fichier n'a été choisi dans Paramètres › Documents annexes."""
from django.db import migrations

FICHIER = "notice-information-bail.pdf"
DESCRIPTION = "Droits et obligations des locataires et des bailleurs (arrêté du 29 mai 2015, version en vigueur depuis le 18 octobre 2026)"


def _notice(apps):
    DocumentAnnexe = apps.get_model("patrimoine", "DocumentAnnexe")
    return [a for a in DocumentAnnexe.objects.all() if a.nom.replace("’", "'").lower().startswith("notice d'information")]


def fournir(apps, schema_editor):
    for a in _notice(apps):
        if not a.fichier_fourni:
            a.fichier_fourni = FICHIER
            if a.description == "Droits et obligations des locataires et des bailleurs":
                a.description = DESCRIPTION
            a.save(update_fields=["fichier_fourni", "description"])


def retirer(apps, schema_editor):
    for a in _notice(apps):
        if a.fichier_fourni == FICHIER:
            a.fichier_fourni = ""
            if a.description == DESCRIPTION:
                a.description = "Droits et obligations des locataires et des bailleurs"
            a.save(update_fields=["fichier_fourni", "description"])


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0148_bail_irl_date_parution"),
    ]

    operations = [migrations.RunPython(fournir, retirer)]
