"""Facture de séjour courte durée : pré-remplissage depuis une réservation, puis saisie libre de tous les champs."""
import base64
from decimal import Decimal
from pathlib import Path

from django.utils import timezone

from .models import FactureSejour, ParametresLCD
from .models.courte_duree import MENTIONS_FACTURE_SEJOUR

LOGOS = {"airbnb": "logo_airbnb.png", "booking": "logo_booking.png"}
INTERMEDIAIRE = {"airbnb": "d'Airbnb", "booking": "de Booking.com"}
D0 = Decimal("0")


def _date(d):
    return d.strftime("%d/%m/%Y") if d else "…"


def libelle_logement(lot):
    if lot is None:
        return ""
    meuble = " meublé" if lot.meuble or lot.exploitation == "courte" else ""
    if lot.type in ("appartement", "maison") and lot.nb_pieces:
        return f"{lot.get_type_display()} {lot.nb_pieces} pièce{'s' if lot.nb_pieces > 1 else ''}{meuble}"
    return f"{lot.get_type_display()}{meuble} – {lot.designation}"


def valeurs_initiales(reservation=None, lot=None, aujourdhui=None):
    """Champs de la facture et lignes proposées. Le total des lignes = montant brut de la réservation (taxe de séjour comprise),
    réparti en hébergement, ménage (forfait réglé dans les paramètres du logement) et taxe de séjour."""
    aujourdhui = aujourdhui or timezone.localdate()
    lot = reservation.lot if reservation else lot
    bien = lot.bien if lot else None
    proprio = bien.proprietaire if bien else None
    initial = {"numero": FactureSejour.numero_suivant(aujourdhui.year), "date_emission": aujourdhui,
               "mentions": MENTIONS_FACTURE_SEJOUR.format(commune=f" de {bien.ville}" if bien and bien.ville else "")}
    if lot:
        initial.update(lot=lot.pk, logement=libelle_logement(lot),
                       logement_adresse=f"{bien.adresse}, {bien.code_postal} {bien.ville}".strip(", "))
    if proprio:
        initial.update(loueur_nom=proprio.nom_bailleur, loueur_adresse=proprio.adresse_complete, loueur_siren=proprio.siret,
                       loueur_email=proprio.email)
        if proprio.iban:
            initial["reglement_virement"] = f"IBAN {proprio.iban} · à régler avant le …"
    lignes = []
    if reservation:
        r = reservation
        initial.update(reservation=r.pk, client_nom=r.voyageur, arrivee=r.arrivee, depart=r.depart, reference=r.reference,
                       plateforme=r.plateforme if r.plateforme in LOGOS else "direct")
        if r.plateforme in LOGOS:
            initial["reglement"] = f"Facture acquittée : réglée le {_date(r.arrivee)} par l'intermédiaire {INTERMEDIAIRE[r.plateforme]}."
            initial.pop("reglement_virement", None)
        else:
            initial["reglement"] = f"Facture acquittée : réglée le {_date(r.date_versement or r.arrivee)}."
        params = ParametresLCD.objects.filter(lot=r.lot).first()
        menage = params.menage_par_sejour if params else D0
        taxe = r.taxe_sejour or D0
        hebergement = (r.montant_brut or D0) - taxe - menage
        if hebergement < 0:
            hebergement, menage = (r.montant_brut or D0) - taxe, D0
        nuits = max(r.nuits, 1)
        prix_nuit = (hebergement / nuits).quantize(Decimal("0.01"))
        if prix_nuit * nuits == hebergement:
            lignes.append({"designation": "Hébergement", "detail": f"Nuits du {_date(r.arrivee)} au {_date(r.depart)}",
                           "quantite": nuits, "unite": "nuits" if nuits > 1 else "nuit", "prix_unitaire": prix_nuit})
        else:  # prix par nuit non rond : une seule ligne au montant exact, pour retomber sur le brut
            lignes.append({"designation": "Hébergement", "detail": f"{nuits} nuit{'s' if nuits > 1 else ''} du {_date(r.arrivee)} au {_date(r.depart)}",
                           "quantite": 1, "unite": "", "prix_unitaire": hebergement})
        lignes.append({"designation": "Frais de ménage", "detail": "Forfait par séjour", "quantite": 1, "unite": "", "prix_unitaire": menage})
        lignes.append({"designation": "Taxe de séjour", "quantite": 1, "unite": "", "prix_unitaire": taxe,
                       "detail": f"1 voyageur × {nuits} nuit{'s' if nuits > 1 else ''}, perçue pour le compte de la commune"})
    else:
        lignes = [{"designation": "Hébergement", "detail": "", "quantite": 1, "unite": "nuits", "prix_unitaire": D0},
                  {"designation": "Frais de ménage", "detail": "Forfait par séjour", "quantite": 1, "unite": "", "prix_unitaire": D0},
                  {"designation": "Taxe de séjour", "detail": "Perçue pour le compte de la commune", "quantite": 1, "unite": "", "prix_unitaire": D0}]
    for i, l in enumerate(lignes):
        l["ordre"] = i + 1
    return initial, lignes


def completer_loueur(facture):
    """Entité qui facture choisie d'après le logement : si le nom du loueur est laissé vide, on reprend le propriétaire du bien
    (SCI, nom propre…) et ses coordonnées."""
    if facture.loueur_nom or not facture.lot_id:
        return
    proprio = facture.lot.bien.proprietaire
    facture.loueur_nom = proprio.nom_bailleur
    facture.loueur_adresse = facture.loueur_adresse or proprio.adresse_complete
    facture.loueur_siren = facture.loueur_siren or proprio.siret
    facture.loueur_email = facture.loueur_email or proprio.email


def identifiant_loueur(numero):
    """« SIRET 754 399 031 00012 » pour 14 chiffres, sinon « SIREN 754 399 031 »."""
    chiffres = "".join(c for c in numero if c.isdigit())
    if len(chiffres) == 14:
        return f"SIRET {chiffres[:3]} {chiffres[3:6]} {chiffres[6:9]} {chiffres[9:]}"
    if len(chiffres) == 9:
        return f"SIREN {chiffres[:3]} {chiffres[3:6]} {chiffres[6:]}"
    return f"SIREN {numero}"


def logo_data_uri(plateforme):
    nom = LOGOS.get(plateforme)
    if not nom:
        return ""
    chemin = Path(__file__).resolve().parent / "static" / "patrimoine" / nom
    return "data:image/png;base64," + base64.b64encode(chemin.read_bytes()).decode()
