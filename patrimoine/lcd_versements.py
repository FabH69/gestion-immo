"""Courte durée › Récap des versements : mois par mois de versement (comme le comptable, Dougs par exemple), chaque
versement reçu d'Airbnb, de Booking ou de la conciergerie avec son détail : brut des séjours, commission de la
plateforme, frais de paiement, taxe de séjour, frais retenus par la conciergerie, net calculé et montant reçu en banque.

Date du versement : celle de la ligne du relevé de banque rapprochée, sinon la date « versée le » de l'export de la
plateforme. Les séjours sans aucune des deux ne sont pas encore versés : ils sont listés à part. Montants réels
uniquement (réservations importées, relevé, facture de la conciergerie), aucune estimation.
"""
from collections import OrderedDict
from decimal import Decimal

from .models import ReservationLCD

ZERO = Decimal("0.00")
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
CHAMPS = ("brut", "commission", "frais", "taxe", "conciergerie", "net", "recu")


def _frais_conciergerie(ligne, bien_id):
    """Ce que la conciergerie a retenu sur son reversement : la facture du mois reliée à la ligne (commission, ménage,
    consommables…), seulement les parts de ce bien."""
    if ligne is None or ligne.nature != "conciergerie" or not ligne.piece_id:
        return ZERO, []
    from .rapprochement import lignes_de_la_facture

    parts = [p for p in lignes_de_la_facture(ligne.piece) if p.bien_id == bien_id and p.montant]
    return sum((p.montant for p in parts), ZERO), [(p.rubrique_libelle or p.libelle, p.montant) for p in parts]


def _source(reservations, ligne):
    if ligne is not None and ligne.nature == "conciergerie":
        return "Conciergerie"
    noms = sorted({r.get_plateforme_display() for r in reservations})
    return " + ".join(noms) or "—"


def versements(lot, annee, mois=None):
    """{"mois": [{numero, libelle, versements, totaux}], "non_versees": [...], "totaux": {...}} pour un logement et une
    année (de versement). mois : 1 à 12 pour n'en garder qu'un."""
    qs = (ReservationLCD.objects.filter(lot=lot, annulee=False).select_related("ligne_releve__compte", "ligne_releve__piece")
          .order_by("arrivee", "pk"))
    groupes = {}
    non_versees = []
    for r in qs:
        ligne = r.ligne_releve
        jour = ligne.date if ligne is not None else r.date_versement
        if jour is None:
            if r.arrivee.year == annee:
                non_versees.append(r)
            continue
        if jour.year != annee or (mois and jour.month != mois):
            continue
        cle = ("l", ligne.pk) if ligne is not None else ("p", r.plateforme, jour)
        g = groupes.setdefault(cle, {"date": jour, "ligne": ligne, "reservations": []})
        g["reservations"].append(r)

    par_mois = OrderedDict()
    for g in sorted(groupes.values(), key=lambda g: (g["date"], g["ligne"].pk if g["ligne"] else 0)):
        res, ligne = g["reservations"], g["ligne"]
        v = {"date": g["date"], "ligne": ligne, "source": _source(res, ligne), "reservations": res,
             "brut": sum((r.montant_brut for r in res), ZERO), "commission": sum((r.commission for r in res), ZERO),
             "frais": sum((r.frais_service for r in res), ZERO), "taxe": sum((r.taxe_retenue for r in res), ZERO),
             "nuits": sum(r.nuits for r in res)}
        v["conciergerie"], v["detail_conciergerie"] = _frais_conciergerie(ligne, lot.bien_id)
        v["net"] = v["brut"] - v["commission"] - v["frais"] - v["taxe"] - v["conciergerie"]
        # plusieurs logements sur le même virement : on ne montre le montant reçu que s'il est tout entier à ce logement
        partage = ligne is not None and ligne.reservations_lcd.exclude(lot=lot).exists()
        v["recu"] = None if ligne is None or partage else ligne.montant
        v["partage"] = partage
        v["ecart"] = None if v["recu"] is None else v["recu"] - v["net"]
        n = g["date"].month
        m = par_mois.setdefault(n, {"numero": n, "libelle": f"{MOIS[n - 1]} {annee}", "versements": []})
        m["versements"].append(v)

    def totaliser(liste):
        t = {c: sum((x[c] or ZERO for x in liste), ZERO) for c in CHAMPS}
        t["nuits"] = sum(x["nuits"] for x in liste)
        t["nb"] = sum(len(x["reservations"]) for x in liste)
        return t

    for m in par_mois.values():
        m["totaux"] = totaliser(m["versements"])
    tous = [v for m in par_mois.values() for v in m["versements"]]
    return {"mois": list(par_mois.values()), "non_versees": non_versees, "totaux": totaliser(tous)}


def _fr(montant):
    return "" if montant is None else f"{montant:.2f}".replace(".", ",")


def lignes_csv(lot, annee, mois=None):
    """Lignes du CSV (séparateur « ; », virgule décimale) : une ligne par séjour, groupé par versement, puis le total
    du versement et le total du mois."""
    r = versements(lot, annee, mois)
    entete = ["Mois de versement", "Date du versement", "Source", "Réservation", "Voyageur", "Arrivée", "Départ", "Nuits",
              "Brut", "Commission plateforme", "Frais de paiement", "Taxe de séjour", "Frais conciergerie", "Net calculé",
              "Reçu en banque", "Écart"]
    lignes = [entete]
    for m in r["mois"]:
        for v in m["versements"]:
            jour = v["date"].strftime("%d/%m/%Y")
            for x in v["reservations"]:
                lignes.append([m["libelle"], jour, x.get_plateforme_display(), x.reference, x.voyageur, x.arrivee.strftime("%d/%m/%Y"),
                               x.depart.strftime("%d/%m/%Y"), x.nuits, _fr(x.montant_brut), _fr(x.commission), _fr(x.frais_service),
                               _fr(x.taxe_retenue), "", _fr(x.net), "", ""])
            lignes.append([m["libelle"], jour, v["source"], "Total du versement", "", "", "", v["nuits"], _fr(v["brut"]),
                           _fr(v["commission"]), _fr(v["frais"]), _fr(v["taxe"]), _fr(v["conciergerie"]), _fr(v["net"]),
                           _fr(v["recu"]), _fr(v["ecart"])])
        t = m["totaux"]
        lignes.append([m["libelle"], "", "", "TOTAL DU MOIS", "", "", "", t["nuits"], _fr(t["brut"]), _fr(t["commission"]),
                       _fr(t["frais"]), _fr(t["taxe"]), _fr(t["conciergerie"]), _fr(t["net"]), _fr(t["recu"]), ""])
    return lignes
