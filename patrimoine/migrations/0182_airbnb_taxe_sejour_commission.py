"""Airbnb : la taxe de séjour n'est plus retirée de la commission.

Jusqu'ici, l'import Airbnb retirait la taxe de séjour des « Frais de service » (commission) et la comptait comme retenue
sur le virement. Or Airbnb l'encaisse en plus du brut et la reverse lui-même à la commune : la commission réelle est
tout le frais de service, et rien n'est retenu. On remet la taxe dans la commission ; le net de chaque réservation
(brut − commission − frais − taxe retenue) ne change pas.
"""
from django.db import migrations
from django.db.models import F


def remettre(apps, schema_editor):
    R = apps.get_model("patrimoine", "ReservationLCD")
    R.objects.filter(plateforme="airbnb", taxe_sejour__gt=0).update(commission=F("commission") + F("taxe_sejour"))


def retirer(apps, schema_editor):
    R = apps.get_model("patrimoine", "ReservationLCD")
    R.objects.filter(plateforme="airbnb", taxe_sejour__gt=0).update(commission=F("commission") - F("taxe_sejour"))


class Migration(migrations.Migration):
    dependencies = [("patrimoine", "0181_lot_documents_dpe")]
    operations = [migrations.RunPython(remettre, retirer)]
