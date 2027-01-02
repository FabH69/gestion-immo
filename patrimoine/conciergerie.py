"""Contrôle de la facture mensuelle de la conciergerie (courte durée) avec les réservations Airbnb, Booking et directes.

La facture liste chaque séjour : « Réservation du 4 au 6 septembre Airbnb », « Honoraire 85.14 € x 20% = 17.03 € »,
« Frais de ménage 28 € », « Consommable 2 € », puis le total TTC de la ligne. L'appli retrouve chaque séjour dans les
réservations du logement, recalcule la base (net versé par la plateforme, moins le ménage), l'honoraire, le ménage et
les consommables, et signale les écarts. La facture est enregistrée en comptabilité, répartie en trois rubriques
(Commission, Ménage, Consommables) dans le mois des séjours.

Second modèle, « facture du mois » : une ligne par poste (« Commission 20 % – Revenu total encaissé sur le mois : 910,07 € »,
« Commission pour la réservation annulée … », « Frais divers facturés au propriétaire », « Frais de ménage »), chacune avec
sa quantité, son prix unitaire TTC, son taux de TVA et son total HT, puis « Total TTC à régler ». Les postes sont contrôlés
avec le mois des réservations (revenu net, nombre de séjours, ménage et consommables prévus) et répartis de la même façon.
"""
import re
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.files.base import ContentFile

from .models import PieceComptable, ReservationLCD

MOIS = {"janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "aout": 8, "août": 8,
        "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12}
CENTIME = Decimal("0.01")
TOLERANCE = Decimal("0.015")

_SEJOUR = re.compile(r"R[ée]servation\s+(?:du\s+)?(\d{1,2})(?:er)?(?:\s+([a-zéèêûôà]+))?\s+(?:au|a|à)\s+(\d{1,2})(?:er)?\s+([a-zéèêûôà]+)", re.I)
_HONORAIRE = re.compile(r"Honoraires?\s+([\d\s]+(?:[.,]\d+)?)\s*€?\s*x\s*([\d.,]+)\s*%\s*=\s*([\d\s]+(?:[.,]\d+)?)", re.I)
_MENAGE = re.compile(r"(?:Frais\s+de\s+)?m[ée]nage\s+([\d\s]+(?:[.,]\d+)?)", re.I)
_CONSO = re.compile(r"Consommables?\s+([\d\s]+(?:[.,]\d+)?)", re.I)
_TTC = re.compile(r"(\d[\d\s]*[.,]\d{2})\s*€\s*TTC", re.I)
_PLATEFORME = re.compile(r"\b(airbnb|booking|direct)\b", re.I)


def _e(montant):
    """12.4 → « 12,40 € » ; signe moins typographique."""
    if montant is None:
        return "?"
    m = Decimal(montant).quantize(CENTIME)
    return ("−" if m < 0 else "") + f"{abs(m):.2f}".replace(".", ",") + " €"


def _t(taux):
    """Decimal('20.00') → « 20 % »."""
    return (f"{Decimal(taux).normalize():f}".replace(".", ",") + " %") if taux is not None else "?"


def _nombre(texte):
    try:
        return Decimal(re.sub(r"\s", "", texte or "").replace(",", ".")).quantize(CENTIME)
    except (InvalidOperation, ValueError):
        return None


# second modèle : « <description> \n 7 \n unité \n 28,00 \n € TTC \n 20 \n % \n 163,33 \n € » (une ligne par poste)
_POSTE = re.compile(r"\n\s*(\d+(?:[.,]\d+)?)\s*\n\s*unit[ée]s?\s*\n\s*(\d[\d\s]*[.,]\d{2})\s*€?\s*\n?\s*€?\s*TTC"
                    r"(?:\s*\n\s*[\d.,]+\s*\n?\s*%\s*\n\s*(\d[\d\s]*[.,]\d{2})\s*\n?\s*€)?", re.I)
_REVENU = re.compile(r"Revenu\s+total\s+encaiss[ée]+\s+sur\s+le\s+mois\s*:?\s*(\d[\d\s]*(?:[.,]\d+)?)", re.I)
_TAUX = re.compile(r"Commission\s+([\d.,]+)\s*%", re.I)
_PRESTATION = re.compile(r"Prestation\s+([a-zéèêûôà]+)\s+(\d{4})", re.I)


def _sans_accent(texte):
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", texte.lower()) if unicodedata.category(c) != "Mn")


def _rubrique_du_poste(description):
    """Commission (même sur une réservation annulée), ménage, consommables (« frais divers » : kit d'accueil par séjour)
    ou autre."""
    d = _sans_accent(description)
    if "commission" in d or "honoraire" in d:
        return "commission"
    if "menage" in d:
        return "menage"
    if "consommable" in d or "frais divers" in d:
        return "consommables"
    if any(m in d for m in ("reparation", "entretien", "depannage", "intervention", "plomb", "serrur", "remplacement")):
        return "entretien"
    return "autre"


def _postes(texte):
    """Postes du second modèle : [{description, quantite, prix, montant, ht, rubrique}] ; [] si le texte n'en a pas."""
    trouves = list(_POSTE.finditer(texte))
    if not trouves:
        return []
    entete = None
    for m in re.finditer(r"TOTAL\s+HT\s*\n", texte[:trouves[0].start()], re.I):
        entete = m
    debut = entete.end() if entete else 0
    postes = []
    for m in trouves:
        description = " ".join(texte[debut:m.start()].split())
        debut = m.end()
        quantite, prix = _nombre(m[1]), _nombre(m[2])
        if quantite is None or prix is None:
            continue
        postes.append({"description": description, "quantite": quantite, "prix": prix,
                       "montant": (quantite * prix).quantize(CENTIME, ROUND_HALF_UP), "ht": _nombre(m[3]) if m[3] else None,
                       "rubrique": _rubrique_du_poste(description)})
    return postes


def est_une_facture(texte):
    """Vrai si le texte ressemble à une facture de conciergerie : au moins un séjour avec son honoraire (premier modèle),
    ou des postes dont une commission sur une facture de conciergerie (second modèle, facture du mois)."""
    if not texte:
        return False
    if _est_modele_lf(texte):
        return True
    if _SEJOUR.search(texte) and _HONORAIRE.search(texte):
        return True
    return "concierg" in texte.lower() and any(p["rubrique"] == "commission" for p in _postes(texte))


def lire(texte):
    """Numéro, date, totaux et lignes de séjour de la facture (ou ses postes, pour le second modèle)."""
    if _est_modele_lf(texte):
        return _lire_lf(texte)
    numero = re.search(r"Facture\s+n[°o]\s*([\w-]+)", texte, re.I)
    emise = re.search(r"Date\s+de\s+facturation\s*:?\s*(\d{2})/(\d{2})/(\d{4})", texte, re.I)
    emise = date(int(emise[3]), int(emise[2]), int(emise[1])) if emise else None
    fournisseur = re.search(r"^\s*(Conciergerie[^\n]*?)\s*$", texte, re.I | re.M)
    total = re.search(r"Total\s+TTC[^\d]*(\d[\d\s]*[.,]\d{2})", texte, re.I)
    # coupe le texte en blocs, un par séjour (les pieds de page et totaux qui s'intercalent sont ignorés)
    debuts = [m.start() for m in _SEJOUR.finditer(texte)]
    lignes = []
    for i, debut in enumerate(debuts):
        bloc = texte[debut:debuts[i + 1] if i + 1 < len(debuts) else len(texte)]
        s, h = _SEJOUR.match(bloc), _HONORAIRE.search(bloc)
        if not h:
            continue
        reste = bloc[h.end():]
        mois_depart = MOIS.get(s[4].lower())
        mois_arrivee = MOIS.get((s[2] or s[4]).lower())
        plateforme = _PLATEFORME.search(bloc[:h.start()])
        menage, conso, ttc = _MENAGE.search(reste), _CONSO.search(reste), _TTC.search(reste)
        lignes.append({
            "texte": " ".join(bloc[:h.start()].split()),
            "jour_arrivee": int(s[1]), "mois_arrivee": mois_arrivee, "jour_depart": int(s[3]), "mois_depart": mois_depart,
            "plateforme": plateforme[1].lower() if plateforme else "",
            "base": _nombre(h[1]), "taux": _nombre(h[2]), "honoraire": _nombre(h[3]),
            "menage": _nombre(menage[1]) if menage else Decimal("0.00"), "consommables": _nombre(conso[1]) if conso else Decimal("0.00"),
            "ttc": _nombre(ttc[1]) if ttc else None,
        })
    resultat = {"numero": numero[1] if numero else "", "date": emise, "fournisseur": fournisseur[1].strip() if fournisseur else "Conciergerie",
                "total_ttc": _nombre(total[1]) if total else None, "lignes": lignes, "postes": []}
    if not lignes:  # second modèle : facture du mois, un poste par ligne
        resultat["postes"] = _postes(texte)
        revenu, taux, prestation = _REVENU.search(texte), _TAUX.search(texte), _PRESTATION.search(texte)
        resultat["revenu"] = _nombre(revenu[1]) if revenu else None
        resultat["taux"] = _nombre(taux[1]) if taux else None
        mois = MOIS.get(prestation[1].lower()) if prestation else None
        resultat["mois"] = date(int(prestation[2]), mois, 1) if mois else None
    return resultat


# troisième modèle (factures « LF-… », en anglais) : « Prix de Location » (honoraires, une ligne par séjour) puis
# « Frais et Services » (ménage ou « frais de gestion », consommables… une ligne par séjour), montants « € HT € TVA € TTC »
MOIS_EN = {"jan": 1, "feb": 2, "fev": 2, "mar": 3, "apr": 4, "avr": 4, "may": 5, "mai": 5, "jun": 6, "jui": 7, "jul": 7, "aug": 8,
           "aou": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_DATE_EN = r"([A-Za-zéû]{3})[a-zéû]*\.?\s+(\d{1,2}),?\s+(\d{4})"
_LIGNE_LF = re.compile(_DATE_EN + r"\s+(?:à|a|au|to|-)\s+" + _DATE_EN
                       + r"\s+€\s*([\d.,]+)\s+€\s*([\d.,]+)\s+€\s*([\d.,]+)", re.I)


def _date_en(mois, jour, annee):
    m = MOIS_EN.get(_sans_accent(mois)[:3])
    try:
        return date(int(annee), m, int(jour)) if m else None
    except ValueError:
        return None


def _montant_en(texte):
    """« 1,234.56 » ou « 6.05 » ou « 6,05 » → Decimal."""
    texte = texte.strip()
    if "." in texte and "," in texte:
        texte = texte.replace(",", "")
    return _nombre(texte)


def _est_modele_lf(texte):
    return bool(texte) and re.search(r"Prix\s+de\s+Location", texte, re.I) and re.search(r"Frais\s+et\s+Services", texte, re.I) \
        and _LIGNE_LF.search(texte) is not None


def _rubrique_lf(description):
    d = _sans_accent(description)
    if "menage" in d or "frais de gestion" in d:  # un ménage par séjour, parfois intitulé « frais de gestion » (même prix)
        return "menage"
    if "consommable" in d:
        return "consommables"
    return _rubrique_du_poste(description)


def _lire_lf(texte):
    """Factures « LF-… » : postes regroupés par rubrique (honoraires de location, ménage, consommables…) et mois des séjours."""
    numero = re.search(r"FACTURE\s+(LF[\w-]+)", texte, re.I)
    emise = re.search(r"Date\s+d.?[ée]mission\s*:?\s*" + _DATE_EN, texte, re.I)
    fournisseur = re.search(r"[ÉE]mis\s+par\s+(.+)", texte, re.I)
    totaux = re.search(r"TOTAUX.*?TOTAL\s+TTC\s*\n?\s*€\s*[\d.,]+\s+€\s*[\d.,]+\s+€\s*([\d.,]+)", texte, re.I | re.S)
    debut_frais = re.search(r"Frais\s+et\s+Services", texte, re.I).start()
    groupes, arrivees = {}, []
    for zone, debut, fin in (("location", 0, debut_frais), ("frais", debut_frais, len(texte))):
        precedent = debut
        for m in _LIGNE_LF.finditer(texte, debut, fin):
            arrivee = _date_en(m[1], m[2], m[3])
            description = texte[precedent:m.start()]
            precedent = m.end()
            ttc = _montant_en(m[9])
            if ttc is None:
                continue
            if zone == "location":
                rubrique, libelle = "commission", "Honoraires sur les locations"
                if arrivee:
                    arrivees.append(arrivee)
            else:
                # description : ce qui précède les dates sur la ligne, sans les en-têtes et pieds de page intercalés
                lignes = [l for l in description.split("\n") if l.strip() and not re.search(
                    r"PRIX\s+TVA\s+TOTAL|N°\s*Siret|Studio|^\s*€", l, re.I)]
                libelle = " ".join(" ".join(lignes).split()).rstrip(": ")
                rubrique = _rubrique_lf(libelle)
                libelle = {"menage": "Frais de ménage", "consommables": "Consommables"}.get(rubrique, libelle or "Autres frais")
            g = groupes.setdefault((rubrique, libelle), {"quantite": 0, "montant": Decimal("0.00"), "ht": Decimal("0.00"), "prix": set()})
            g["quantite"] += 1
            g["montant"] += ttc
            g["ht"] += _montant_en(m[7]) or Decimal("0.00")
            g["prix"].add(ttc)
    postes = [{"description": libelle, "quantite": Decimal(g["quantite"]),
               "prix": g["prix"].pop() if len(g["prix"]) == 1 else (g["montant"] / g["quantite"]).quantize(CENTIME),
               "montant": g["montant"], "ht": g["ht"], "rubrique": rubrique} for (rubrique, libelle), g in groupes.items()]
    mois = Counter((a.year, a.month) for a in arrivees).most_common(1)
    return {"numero": numero[1] if numero else "", "date": _date_en(emise[1], emise[2], emise[3]) if emise else None,
            "fournisseur": " ".join(fournisseur[1].split()) if fournisseur else "Conciergerie",
            "total_ttc": _montant_en(totaux[1]) if totaux else None, "lignes": [], "postes": postes,
            "revenu": None, "taux": None, "mois": date(*mois[0][0], 1) if mois else None}


def _annee(mois, emise):
    """Les séjours facturés précèdent la facture : un mois après celui de la facture est celui de l'année d'avant."""
    if not emise or not mois:
        return emise.year if emise else date.today().year
    return emise.year - 1 if mois > emise.month + 1 else emise.year


def _controler_postes(lot, facture):
    """Second modèle (facture du mois) : chaque poste est comparé au mois des réservations du logement."""
    from datetime import timedelta

    from .lcd import suivi_annuel

    parametres = getattr(lot, "parametres_lcd", None)
    mois = facture.get("mois")
    if not mois and facture["date"]:
        mois = (facture["date"].replace(day=1) - timedelta(days=1)).replace(day=1)
    m = suivi_annuel(lot, mois.year)[mois.month - 1] if mois else None
    anomalies, postes, principale = [], [], True
    for p in facture["postes"]:
        notes, d = [], _sans_accent(p["description"])
        if p["rubrique"] == "commission" and "annul" in d:
            notes.append(("info", "Commission sur une réservation annulée : vérifiez qu'elle est prévue au contrat de la conciergerie."))
        elif p["rubrique"] == "commission" and principale:
            principale = False
            revenu, taux = facture.get("revenu"), facture.get("taux")
            if revenu is not None and taux is not None:
                calcule = (revenu * taux / 100).quantize(CENTIME, ROUND_HALF_UP)
                ecart = p["montant"] - calcule
                if abs(ecart) > Decimal("0.05"):
                    notes.append(("alerte", f"Commission : {_e(p['montant'])} facturés pour {_e(revenu)} × {_t(taux)} = {_e(calcule)}."))
                elif ecart:
                    notes.append(("info", f"Arrondi : {_e(p['montant'])} au lieu de {_e(calcule)} ({'+' if ecart > 0 else ''}{_e(ecart)})."))
            if taux is not None and parametres and parametres.commission_gestion is not None and taux != parametres.commission_gestion:
                notes.append(("alerte", f"Taux : {_t(taux)} facturés, {_t(parametres.commission_gestion)} prévus dans les frais de gestion du logement."))
            if revenu is not None and m is not None and abs(revenu - m["net"]) > Decimal("1.00"):
                notes.append(("alerte", f"Revenu du mois : {_e(revenu)} sur la facture, {_e(m['net'])} d'après les réservations "
                                        f"(importez les exports Airbnb et Booking du mois)."))
        elif p["rubrique"] == "menage":
            if parametres and parametres.menage_par_sejour is not None and p["prix"] != parametres.menage_par_sejour:
                notes.append(("alerte", f"Ménage : {_e(p['prix'])} par séjour facturés, {_e(parametres.menage_par_sejour)} prévus."))
            if m is not None and p["quantite"] != m["sejours"]:
                notes.append(("alerte", f"Ménages : {p['quantite'].normalize():f} facturés, {m['sejours']} séjour(s) dans les réservations du mois."))
        elif p["rubrique"] == "consommables":
            if parametres and parametres.consommables_par_sejour is not None and p["prix"] != parametres.consommables_par_sejour:
                notes.append(("alerte", f"Consommables : {_e(p['prix'])} par séjour facturés, {_e(parametres.consommables_par_sejour)} prévus."))
            if m is not None and p["quantite"] != m["sejours"]:
                notes.append(("alerte", f"Consommables : {p['quantite'].normalize():f} facturés, {m['sejours']} séjour(s) dans les réservations du mois."))
        postes.append({**p, "notes": notes, "etat": "alerte" if any(n[0] == "alerte" for n in notes) else ("info" if notes else "ok")})
        anomalies += [n for n in notes if n[0] == "alerte"]
    totaux = {"honoraire": Decimal("0.00"), "menage": Decimal("0.00"), "consommables": Decimal("0.00"), "entretien": Decimal("0.00"),
              "autre": Decimal("0.00")}
    for p in postes:
        totaux["honoraire" if p["rubrique"] == "commission" else p["rubrique"]] += p["montant"]
    totaux["ttc"] = sum(totaux.values(), Decimal("0.00"))
    if facture["total_ttc"] is not None and abs(facture["total_ttc"] - totaux["ttc"]) > Decimal("0.02"):
        anomalies.append(("alerte", f"Total de la facture : {_e(facture['total_ttc'])} au lieu de {_e(totaux['ttc'])} (somme des postes)."))
    return {"lignes": [], "postes": postes, "anomalies": anomalies, "non_facturees": [], "totaux": totaux, "mois": mois,
            "infos": sum(1 for x in postes for n in x["notes"] if n[0] == "info")}


def controler(lot, facture):
    """Rapproche chaque ligne de la facture d'une réservation du logement ; renvoie les lignes annotées et les anomalies."""
    if facture.get("postes"):
        return _controler_postes(lot, facture)
    parametres = getattr(lot, "parametres_lcd", None)
    menage_prevu = parametres.menage_par_sejour if parametres else None
    conso_prevu = parametres.consommables_par_sejour if parametres else None
    taux_prevu = parametres.commission_gestion if parametres else None
    hors_menage = parametres.commission_hors_menage if parametres else True
    emise = facture["date"]

    lignes, anomalies, trouvees = [], [], set()
    for l in facture["lignes"]:
        annee = _annee(l["mois_arrivee"], emise)
        arrivee = date(annee, l["mois_arrivee"], l["jour_arrivee"]) if l["mois_arrivee"] else None
        annee_dep = annee + (1 if l["mois_depart"] and l["mois_arrivee"] and l["mois_depart"] < l["mois_arrivee"] else 0)
        depart = date(annee_dep, l["mois_depart"], l["jour_depart"]) if l["mois_depart"] else None
        notes = []
        reservation = ReservationLCD.objects.filter(lot=lot, arrivee=arrivee, depart=depart, annulee=False).first() if arrivee and depart else None
        if reservation and reservation.pk in trouvees:
            notes.append(("alerte", "Séjour facturé deux fois sur cette facture."))
        if reservation:
            trouvees.add(reservation.pk)
            if l["plateforme"] and l["plateforme"] != reservation.plateforme:
                notes.append(("alerte", f"Plateforme : {l['plateforme'].capitalize()} sur la facture, {reservation.get_plateforme_display()} dans les réservations."))
            base_attendue = (reservation.net - (menage_prevu or l["menage"] if hors_menage else 0)).quantize(CENTIME)
            if l["base"] is not None and abs(l["base"] - base_attendue) > TOLERANCE:
                notes.append(("alerte", f"Base de l'honoraire : {_e(l['base'])} facturés, {_e(base_attendue)} attendus "
                                        f"(net versé {_e(reservation.net)}{' moins le ménage' if hors_menage else ''})."))
        else:
            quoi = {"booking": "importez l'export Booking du mois", "direct": "réservation directe : ajoutez-la dans les réservations",
                    "airbnb": "importez l'export Airbnb du mois"}.get(l["plateforme"], "vérifiez les dates")
            notes.append(("alerte", f"Séjour absent des réservations du logement : {quoi}."))
        if l["base"] is not None and l["taux"] is not None and l["honoraire"] is not None:
            calcule = (l["base"] * l["taux"] / 100).quantize(CENTIME, ROUND_HALF_UP)
            ecart = l["honoraire"] - calcule
            if abs(ecart) > TOLERANCE:
                notes.append(("alerte", f"Honoraire : {_e(l['honoraire'])} facturés pour {_e(l['base'])} × {_t(l['taux'])} = {_e(calcule)}."))
            elif ecart:
                notes.append(("info", f"Arrondi : {_e(l['honoraire'])} au lieu de {_e(calcule)} ({'+' if ecart > 0 else ''}{_e(ecart)})."))
        if taux_prevu is not None and l["taux"] is not None and l["taux"] != taux_prevu:
            notes.append(("alerte", f"Taux : {_t(l['taux'])} facturés, {_t(taux_prevu)} prévus dans les frais de gestion du logement."))
        if menage_prevu is not None and l["menage"] != menage_prevu:
            notes.append(("alerte", f"Ménage : {_e(l['menage'])} facturés, {_e(menage_prevu)} prévus."))
        if conso_prevu is not None and l["consommables"] != conso_prevu:
            notes.append(("alerte", f"Consommables : {_e(l['consommables'])} facturés, {_e(conso_prevu)} prévus."))
        somme = sum((v for v in (l["honoraire"], l["menage"], l["consommables"]) if v is not None), Decimal("0.00"))
        if l["ttc"] is not None and abs(l["ttc"] - somme) > TOLERANCE:
            notes.append(("alerte", f"Total de la ligne : {_e(l['ttc'])} au lieu de {_e(somme)} (honoraire + ménage + consommables)."))
        lignes.append({**l, "arrivee": arrivee, "depart": depart, "reservation": reservation, "notes": notes,
                       "etat": "alerte" if any(n[0] == "alerte" for n in notes) else ("info" if notes else "ok")})
        anomalies += [n for n in notes if n[0] == "alerte"]

    # séjours du mois non facturés (mois d'arrivée des séjours de la facture)
    mois = Counter((x["arrivee"].year, x["arrivee"].month) for x in lignes if x["arrivee"])
    non_facturees = []
    for (a, m), _ in mois.most_common(1):
        non_facturees = list(ReservationLCD.objects.filter(lot=lot, annulee=False, arrivee__year=a, arrivee__month=m)
                             .exclude(pk__in=trouvees).order_by("arrivee"))
    totaux = {k: sum((x[k] or Decimal("0.00") for x in lignes), Decimal("0.00")) for k in ("honoraire", "menage", "consommables", "ttc")}
    if facture["total_ttc"] is not None and abs(facture["total_ttc"] - totaux["ttc"]) > Decimal("0.02"):
        anomalies.append(("alerte", f"Total de la facture : {_e(facture['total_ttc'])} au lieu de {_e(totaux['ttc'])} (somme des lignes)."))
    mois_sejours = date(*mois.most_common(1)[0][0], 1) if mois else None
    return {"lignes": lignes, "anomalies": anomalies, "non_facturees": non_facturees, "totaux": totaux, "mois": mois_sejours,
            "infos": sum(1 for x in lignes for n in x["notes"] if n[0] == "info")}


def lot_de_la_facture(bien):
    """Logement contrôlé avec la facture de conciergerie d'un bien : le lot en courte durée, sinon celui qui l'a été
    (passé depuis en location classique : ses dernières factures arrivent après le changement), sinon celui qui a des
    paramètres courte durée, sinon le lot unique du bien (None si on ne sait pas lequel)."""
    if not bien:
        return None
    lots = list(bien.lots.all())
    return (next((l for l in lots if l.exploitation == "courte"), None)
            or next((l for l in lots if l.a_ete_en_courte_duree()), None)
            or next((l for l in lots if hasattr(l, "parametres_lcd")), None)
            or (lots[0] if len(lots) == 1 else None))


MOIS_NOMS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def enregistrer(lot, fichier, texte, principale=None):
    """Enregistre la facture en comptabilité, répartie en Commission (avec le PDF), Ménage, Consommables et autres frais,
    dans le mois des séjours. Renvoie la pièce principale (celle qui porte le PDF).
    principale : pièce déjà enregistrée avec ce PDF (facture importée avant que son modèle soit reconnu) ; elle est relue
    et devient la pièce Commission, sans recopier le fichier."""
    facture = lire(texte)
    resultat = controler(lot, facture)
    t = resultat["totaux"]
    mois = resultat["mois"]
    titre = f"Facture {facture['numero']}".strip() + (f" – séjours de {MOIS_NOMS[mois.month - 1]} {mois.year}" if mois else "")
    coherent = facture["total_ttc"] is None or abs(facture["total_ttc"] - t["ttc"]) <= Decimal("0.02")
    commun = {"bien": lot.bien, "date": facture["date"] or (principale.date if principale else None),
              "fournisseur": facture["fournisseur"][:150], "mois_concerne": mois}
    if principale is not None and principale.date_paiement:  # facture déjà rapprochée du relevé : ses parts sont payées aussi
        commun["date_paiement"] = principale.date_paiement
    if principale is None:
        principale = PieceComptable()
        fichier.seek(0)
        principale.fichier.save(getattr(fichier, "name", "conciergerie.pdf").rsplit("/", 1)[-1], ContentFile(fichier.read()), save=False)
    for champ, valeur in commun.items():
        setattr(principale, champ, valeur)
    principale.rubrique, principale.ligne = "commission", ""
    if not coherent:
        # lecture incomplète : une seule pièce au total de la facture, à répartir à la main
        principale.libelle, principale.montant, principale.preremplie = titre[:200], facture["total_ttc"], True
        principale.notes = "Facture de conciergerie lue partiellement : répartissez-la entre Commission, Ménage et Consommables."
        principale.save()
        return principale
    principale.libelle, principale.montant, principale.preremplie = f"{titre} (honoraires)"[:200], t["honoraire"], False
    principale.notes = f"Total de la facture : {_e(t['ttc'])} TTC, réparti en honoraires, ménage, consommables et autres frais."
    principale.save()
    for rubrique, montant, quoi in (("menage", t["menage"], "ménage"), ("consommables", t["consommables"], "consommables"),
                                    ("entretien", t.get("entretien"), "réparation / entretien"), ("autre", t.get("autre"), "autres frais")):
        if montant:
            PieceComptable.objects.create(**commun, piece_mere=principale, libelle=f"{titre} ({quoi})"[:200], montant=montant,
                                          rubrique=rubrique, notes=f"Même facture que la pièce n° {principale.pk} (PDF joint à celle-ci).")
    return principale


def relire(piece):
    """Relit une facture déjà importée (onglet À classer) : si son PDF est une facture de conciergerie, elle est répartie
    comme à l'import. Renvoie la pièce principale, ou None si ce n'est pas une facture de conciergerie lisible."""
    from .lecture_factures import texte_pdf

    if not piece.fichier or piece.piece_mere_id or piece.parts.exists():
        return None
    lot = lot_de_la_facture(piece.bien)
    if not lot:
        return None
    try:
        with piece.fichier.open("rb") as f:
            texte = texte_pdf(f)
    except (FileNotFoundError, OSError):
        return None
    if not est_une_facture(texte):
        return None
    return enregistrer(lot, None, texte, principale=piece)


def repartition_proposee(piece):
    """Facture de conciergerie à répartir (« Scinder », fiche facture ou relevé) : commission au taux du logement sur le
    revenu net du mois, ménage et consommables par séjour (paramètres courte durée du logement), le reste en « Autre ».
    Renvoie ([(rubrique, montant)], explication) ou None si le bien n'a pas de logement courte durée paramétré."""
    from datetime import timedelta

    from .lcd import suivi_annuel
    from .models import ParametresLCD

    if not piece.bien_id or piece.montant is None:
        return None
    parametres = ParametresLCD.objects.filter(lot__bien=piece.bien).select_related("lot").first()
    if not parametres:
        return None
    jour = piece.mois_concerne or ((piece.date_paiement or piece.date).replace(day=1) - timedelta(days=1) if (piece.date_paiement or piece.date) else None)
    if not jour:
        return None
    m = suivi_annuel(parametres.lot, jour.year)[jour.month - 1]
    deux = Decimal("0.01")
    menage, consommables = m["menage"].quantize(deux), m["consommables"].quantize(deux)
    commission = m["conciergerie"].quantize(deux)
    total = piece.montant
    if commission + menage + consommables > total:  # estimation au-dessus de la facture : la commission prend le reste
        commission = max(total - menage - consommables, Decimal(0))
    autre = total - commission - menage - consommables
    lignes = [(r, v) for r, v in (("commission", commission), ("menage", menage), ("consommables", consommables), ("autre", autre)) if v]
    explication = (f"Proposition pour {['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'][jour.month - 1]} {jour.year} "
                   f"({parametres.lot}) : commission {_t(parametres.commission_gestion)} du revenu net {_e(m['net'])}"
                   f"{' hors ménage' if parametres.commission_hors_menage else ''}, {m['sejours']} séjour(s) × ménage {_e(parametres.menage_par_sejour)} "
                   f"et consommables {_e(parametres.consommables_par_sejour)}, le reste en « Autre ». Corrigez les montants selon la facture.")
    return lignes, explication
