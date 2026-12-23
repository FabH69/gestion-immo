"""Garage de Saint-Genis-les-Ollières (SCI ALFAB, vendu en 2025) : bail de régularisation pour rattacher les loyers 2025
du relevé de banque. Locataire Patrick GRANGER (bail réel du 01/09/2021), bail saisi du 01/01/2025 au 31/08/2025 à 83 €
par mois, avec ses 8 loyers « à payer » de janvier à août 2025. Crée le locataire s'il n'existe pas ; ne fait rien si le
bail existe déjà (relance sans doublon) ou si le lot du garage n'est pas trouvé sans ambiguïté."""
from datetime import date
from decimal import Decimal

from django.db import migrations

DEBUT, FIN = date(2025, 1, 1), date(2025, 8, 31)
LOYER = Decimal("83.00")
NOTE = ("Bail de régularisation (dates non contractuelles) pour rattacher les loyers 2025 du relevé : bail réel signé "
        "le 01/09/2021 (3 ans, tacite reconduction), loyer initial 75 €, dépôt de garantie 75 €, IRL T2 2021 : 131,12. "
        "Garage 2 rue du Guillot, Résidence La Villa des Lys, 69290 Saint-Genis-les-Ollières. Fin au 31/08/2025 (vente).")


def _texte(*valeurs):
    import unicodedata
    t = " ".join(v or "" for v in valeurs).lower().replace("-", " ")
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def lot_du_garage(Lot):
    """Lot du garage de Saint-Genis : bien à Saint-Genis (nom, adresse ou ville) et lot garage / parking (ou « garage »
    dans le nom). Plusieurs candidats : celui de la SCI ALFAB, puis celui vendu. None si rien ou ambigu."""
    candidats = []
    for lot in Lot.objects.select_related("bien__proprietaire"):
        b = lot.bien
        lieu = _texte(b.nom, b.adresse, b.ville)
        if "genis" not in lieu and "guillot" not in lieu:
            continue
        if lot.type in ("garage", "parking") or "garage" in _texte(b.nom, lot.designation):
            candidats.append(lot)
    for critere in (lambda l: "alfab" in _texte(l.bien.proprietaire.nom), lambda l: l.vendu or l.bien.vendu):
        if len(candidats) > 1:
            candidats = [l for l in candidats if critere(l)] or candidats
    return candidats[0] if len(candidats) == 1 else None


def creer(apps, schema_editor):
    Lot = apps.get_model("patrimoine", "Lot")
    Locataire = apps.get_model("patrimoine", "Locataire")
    Bail = apps.get_model("patrimoine", "Bail")
    Echeance = apps.get_model("patrimoine", "Echeance")

    lot = lot_du_garage(Lot)
    if lot is None:
        print("\n  Garage de Saint-Genis : lot introuvable (ou plusieurs possibles), bail de régularisation 2025 non créé.")
        return
    if Bail.objects.filter(lot=lot, date_debut=DEBUT, date_fin=FIN).exists():
        return  # déjà créé
    autre = Bail.objects.filter(lot=lot, date_debut__lte=FIN).exclude(date_fin__lt=DEBUT).first()
    if autre is not None:
        print(f"\n  Garage de Saint-Genis : un bail couvre déjà 2025 (début {autre.date_debut:%d/%m/%Y}), rien de créé.")
        return

    locataire = Locataire.objects.filter(nom__iexact="GRANGER", prenom__iexact="Patrick").first() \
        or Locataire.objects.filter(nom__iexact="GRANGER", prenom="").first()
    if locataire is None:
        locataire = Locataire.objects.create(
            civilite="M.", nom="GRANGER", prenom="Patrick", telephone="06 64 38 48 68",
            adresse_actuelle="11 avenue de la Croix Muriat\n69290 Saint-Genis-les-Ollières")

    bail = Bail.objects.create(
        lot=lot, type="parking", date_debut=DEBUT, date_fin=FIN, loyer_initial=LOYER, loyer_hc=LOYER, charges=0,
        depot_garantie=Decimal("75.00"), type_garantie="aucune", jour_echeance=1, mode_charges="aucune",
        indice_reference="IRL T2 2021 : 131,12", revision_annuelle=False, rappel_revision=False, rappel_assurance=False,
        rappel_conge_vente=False, actif=False, notes=NOTE)
    bail.locataires.add(locataire)
    for mois in range(DEBUT.month, FIN.month + 1):
        periode = date(2025, mois, 1)
        Echeance.objects.get_or_create(bail=bail, periode=periode, nature="loyer", defaults={
            "loyer_hc": LOYER, "charges": Decimal(0), "date_exigibilite": periode, "statut": "a_payer"})
    print(f"\n  Garage de Saint-Genis : bail 01/01/2025 – 31/08/2025 de {locataire.nom} créé sur « {lot.bien.nom} – "
          f"{lot.designation} » avec 8 loyers de 83 €.")


class Migration(migrations.Migration):
    dependencies = [
        ("patrimoine", "0139_candidature_suivi_dossier"),
    ]

    operations = [migrations.RunPython(creer, migrations.RunPython.noop)]
