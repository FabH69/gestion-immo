"""Immeuble 14 rue Pierre Morel, Pontcharra-sur-Turdine (SCI ALFAB, géré par Pierrefeu) : dernier indice IRL appliqué
en 2025 sur les 4 baux, retrouvé à partir des baux et du compte rendu de gestion 2025 de l'agence (loyer mois par mois).

- RDC, Karine DESSEIGNE : pas de révision en 2025 ; dernière révision le 08/03/2024 avec l'IRL T4 2023 (142,06), 345,86 €.
- 1er, Thierry FILAIRE : révision du 19/07/2025, IRL T1 2025 (145,47) au lieu de T1 2024 (143,46), 433,58 → 439,65 €.
- 2e, Christelle DESSEIGNE : révision du 01/05/2025, IRL T3 2024 (144,51) au lieu de T3 2023 (141,03), 392,34 → 402,03 €.
- 3e, Baptiste MARGUARITTE : révision du 07/09/2025, IRL T2 2025 (146,68) au lieu de T2 2024 (145,17), 567,93 → 573,84 €.

Pour chaque bail : indice de référence (trimestre, valeur, libellé), date de dernière révision et loyer actuel ; la révision
2025 est enregistrée comme appliquée (historique des révisions, loyer en vigueur avant / après). Les loyers à venir encore
au montant d'avant, ni payés ni corrigés à la main, passent au nouveau loyer. Le bail est retrouvé par le nom et le prénom
du locataire (bail en cours en 2025) ; s'il n'est pas trouvé ou s'il y en a plusieurs, rien n'est fait et un message le
dit. Relancée, elle ne crée rien en double et ne revient pas sur une révision plus récente déjà saisie."""
from datetime import date
from decimal import Decimal as D

from django.db import migrations

BAUX = [
    # (nom, prénom, étage, loyer à la signature (pour mémoire), trimestre, valeur, date de dernière révision, révision 2025 ou None)
    ("DESSEIGNE", "Karine", "RDC", D("305.00"), "T4", "2023", D("142.06"), date(2024, 3, 8), D("345.86"), None),
    ("FILAIRE", "Thierry", "1er", D("395.00"), "T1", "2025", D("145.47"), date(2025, 7, 19), D("439.65"),
     (D("433.58"), D("143.46"))),
    ("DESSEIGNE", "Christelle", "2e", D("270.00"), "T3", "2024", D("144.51"), date(2025, 5, 1), D("402.03"),
     (D("392.34"), D("141.03"))),
    ("MARGUARITTE", "Baptiste", "3e", D("550.00"), "T2", "2025", D("146.68"), date(2025, 9, 7), D("573.84"),
     (D("567.93"), D("145.17"))),
]


def _sans_accents(texte):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (texte or "").lower()) if unicodedata.category(c) != "Mn").strip()


def bail_du_locataire(Bail, nom, prenom):
    """Bail en cours en 2025 dont un locataire porte ce nom et ce prénom (sans tenir compte des majuscules ni des accents).
    Plusieurs : celui de Pontcharra / Vindry. None si aucun ou ambigu."""
    debut_2025, fin_2025 = date(2025, 1, 1), date(2025, 12, 31)
    candidats = []
    for bail in Bail.objects.filter(date_debut__lte=fin_2025).exclude(date_fin__lt=debut_2025).select_related("lot__bien"):
        if any(_sans_accents(l.nom) == _sans_accents(nom) and _sans_accents(l.prenom) == _sans_accents(prenom)
               for l in bail.locataires.all()):
            candidats.append(bail)
    if len(candidats) > 1:
        lieu = [b for b in candidats if any(m in _sans_accents(f"{b.lot.bien.nom} {b.lot.bien.adresse} {b.lot.bien.ville}")
                                            for m in ("pontcharra", "vindry", "pierre morel"))]
        candidats = lieu or candidats
    return candidats[0] if len(candidats) == 1 else None


def renseigner(apps, schema_editor):
    Bail = apps.get_model("patrimoine", "Bail")
    RevisionLoyer = apps.get_model("patrimoine", "RevisionLoyer")
    Echeance = apps.get_model("patrimoine", "Echeance")
    if not Bail.objects.exists():
        return
    for nom, prenom, etage, initial, trimestre, annee, valeur, date_revision, loyer, avant in BAUX:
        bail = bail_du_locataire(Bail, nom, prenom)
        if bail is None:
            print(f"\n  IRL 2025 : bail de {prenom} {nom} ({etage}) introuvable ou en double, indice non renseigné.")
            continue
        if bail.date_derniere_revision and bail.date_derniere_revision > date_revision:
            continue  # révision plus récente déjà saisie dans l'appli : on n'y touche pas
        if avant is not None and not RevisionLoyer.objects.filter(bail=bail, date_effet__year=date_revision.year).exists():
            ancien_loyer, ancien_irl = avant
            RevisionLoyer.objects.create(
                bail=bail, date_effet=date_revision, ancien_loyer=ancien_loyer, ancien_irl=ancien_irl, nouvel_irl=valeur,
                trimestre=f"{trimestre} {annee}", nouveau_loyer=loyer, appliquee=True)
            # loyers des mois suivants restés à l'ancien montant (ni payés ni corrigés à la main) : nouveau loyer
            mois_suivant = date_revision.replace(day=1)
            if date_revision.day > 1:
                mois_suivant = date(mois_suivant.year + mois_suivant.month // 12, mois_suivant.month % 12 + 1, 1)
            Echeance.objects.filter(bail=bail, nature="loyer", periode__gte=mois_suivant, ajustee=False,
                                    statut="a_payer", loyer_hc=ancien_loyer, paiements__isnull=True).update(loyer_hc=loyer)
        bail.loyer_hc = loyer
        bail.irl_trimestre = trimestre
        bail.irl_valeur = valeur
        bail.indice_reference = f"IRL {trimestre} {annee} : {str(valeur).replace('.', ',')}"
        bail.date_derniere_revision = date_revision
        bail.save(update_fields=["loyer_hc", "irl_trimestre", "irl_valeur", "indice_reference", "date_derniere_revision"])
        print(f"\n  IRL 2025 : {prenom} {nom} ({etage}) : IRL {trimestre} {annee} ({valeur}), révisé le "
              f"{date_revision:%d/%m/%Y}, loyer {loyer} €.")


class Migration(migrations.Migration):
    dependencies = [
        ("patrimoine", "0142_candidature_revenus_cotitulaire"),
    ]

    operations = [
        migrations.RunPython(renseigner, migrations.RunPython.noop),
    ]
