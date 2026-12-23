"""État des lieux pièce par pièce (saisie sur téléphone) : liste des éléments, photos horodatées, sortie comparée à l'entrée, signature et empreinte."""
import hashlib
import io
import json
from datetime import datetime

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .documents import INVENTAIRE_MEUBLE
from .models import Bail, ElementEDL, PhotoEDL

PIECE_INVENTAIRE = "Inventaire du mobilier"
TAILLE_PHOTO = 1600  # pixels sur le grand côté : lisible dans le PDF, légère à envoyer et à garder


def est_meuble(bail):
    return bail.lot.meuble or bail.type in (Bail.Type.MEUBLE, Bail.Type.ETUDIANT, Bail.Type.MOBILITE)


@transaction.atomic
def reprendre_sortie(edl, sortie):
    """Entrée du locataire suivant préparée depuis la sortie du précédent : pièces, éléments, états, commentaires, compteurs, clés
    et photos (copiées, marquées « sortie du … », supprimables comme les autres). Tout reste à vérifier pendant la visite."""
    edl.repris_de = sortie
    for champ in ("compteur_electricite", "compteur_gaz", "compteur_eau_froide", "compteur_eau_chaude", "nb_cles"):
        if not getattr(edl, champ):
            setattr(edl, champ, getattr(sortie, champ))
    edl.save()
    for e in sortie.elements.prefetch_related("photos"):
        copie = ElementEDL.objects.create(edl=edl, piece=e.piece, ordre=e.ordre, nom=e.nom, etat=e.etat, quantite=e.quantite, commentaire=e.commentaire)
        for p in e.photos.all():
            try:
                with p.image.open("rb") as f:
                    contenu = f.read()
            except (OSError, ValueError):
                continue  # fichier introuvable : on n'arrête pas la reprise pour une photo
            photo = PhotoEDL(edl=edl, element=copie, prise_le=p.prise_le, empreinte=hashlib.sha256(contenu).hexdigest(), reprise_du=sortie.date)
            photo.image.save("photo.jpg", ContentFile(contenu), save=False)
            photo.save()


@transaction.atomic
def preparer(edl):
    """Crée la liste des éléments à la première ouverture : celle de l'entrée pour une sortie, sinon le modèle généré par la configuration du logement."""
    if edl.elements.exists():
        return
    entree = edl.edl_entree()
    if entree and entree.elements.exists():
        for e in entree.elements.all():
            ElementEDL.objects.create(edl=edl, piece=e.piece, ordre=e.ordre, nom=e.nom, quantite=e.quantite,
                                      etat_entree=e.etat, commentaire_entree=e.commentaire, element_entree=e)
        return
    from .modele_edl import modele

    ordre = 0
    for piece, elements in modele(edl.bail.lot):
        for nom in elements:
            ordre += 1
            ElementEDL.objects.create(edl=edl, piece=piece, ordre=ordre, nom=nom)
    if est_meuble(edl.bail):
        for nom in INVENTAIRE_MEUBLE:
            ordre += 1
            ElementEDL.objects.create(edl=edl, piece=PIECE_INVENTAIRE, ordre=ordre, nom=nom)


def pieces(edl):
    """[(pièce, [éléments])] dans l'ordre de saisie."""
    resultat = {}
    for e in edl.elements.prefetch_related("photos", "element_entree__photos"):
        resultat.setdefault(e.piece, []).append(e)
    return list(resultat.items())


def ajouter_element(edl, piece, nom):
    """Ajoute un élément à la fin de sa pièce (ou une nouvelle pièce à la fin de la liste)."""
    dans_piece = edl.elements.filter(piece=piece).order_by("-ordre").first()
    if dans_piece:
        edl.elements.filter(ordre__gt=dans_piece.ordre).update(ordre=F("ordre") + 1)
        ordre = dans_piece.ordre + 1
    else:
        dernier = edl.elements.order_by("-ordre").first()
        ordre = dernier.ordre + 1 if dernier else 1
    return ElementEDL.objects.create(edl=edl, piece=piece, ordre=ordre, nom=nom)


def _date_prise_de_vue(image):
    """Date de prise de vue écrite par l'appareil (EXIF), si elle existe. Elle est indicative : seule l'heure du serveur fait foi."""
    try:
        exif = image.getexif()
        valeur = exif.get_ifd(0x8769).get(36867) or exif.get(306)
        if not valeur:
            return None
        return timezone.make_aware(datetime.strptime(str(valeur).strip("\x00 "), "%Y:%m:%d %H:%M:%S"))
    except Exception:
        return None


def _date_texte_exif(texte):
    """« 2026:12:22 19:54:00 » lu par le téléphone dans la photo d'origine avant de la réduire (la photo réduite n'a plus d'EXIF)."""
    try:
        return timezone.make_aware(datetime.strptime((texte or "").strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S"))
    except (ValueError, TypeError):
        return None


TAILLE_VIGNETTE = 480


def vignette(stockage, chemin):
    """Petite version d'une photo pour l'écran (JPEG). Décodage réduit (draft) : rapide même pour une photo de 1600 px."""
    from PIL import Image

    with stockage.open(chemin, "rb") as f:
        image = Image.open(f)
        image.draft("RGB", (TAILLE_VIGNETTE, TAILLE_VIGNETTE))
        image = image.convert("RGB")
        image.thumbnail((TAILLE_VIGNETTE, TAILLE_VIGNETTE))
        tampon = io.BytesIO()
        image.save(tampon, "JPEG", quality=75)
    return tampon.getvalue()


def enregistrer_photo(element, fichier, edl=None, compteur="", prise_le_appareil=""):
    """Redresse et réduit la photo, la range hors du dossier public, et note l'heure de réception et l'empreinte du fichier gardé.
    Photo d'un compteur : element=None, edl et compteur (« electricite », « eau_froide »…) donnés.
    Le téléphone réduit la photo avant l'envoi (edl.js) et transmet à part la date de prise de vue lue dans l'original (prise_le_appareil)."""
    from PIL import Image, ImageOps

    image = Image.open(fichier)
    prise_le = _date_prise_de_vue(image) or _date_texte_exif(prise_le_appareil)
    image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((TAILLE_PHOTO, TAILLE_PHOTO))
    tampon = io.BytesIO()
    image.save(tampon, "JPEG", quality=82, optimize=True)
    contenu = tampon.getvalue()
    photo = PhotoEDL(edl=edl or element.edl, element=element, compteur=compteur, prise_le=prise_le,
                     empreinte=hashlib.sha256(contenu).hexdigest())
    photo.image.save("photo.jpg", ContentFile(contenu), save=False)
    photo.save()
    return photo


def contenu_signe(edl):
    """Tout ce que la signature engage, sous une forme stable : l'empreinte est calculée dessus et peut être recalculée pour vérifier.
    Les notes « à faire avant la prochaine entrée » n'en font pas partie. Les photos des compteurs n'y entrent que s'il y en a,
    pour que les états des lieux signés avant leur arrivée gardent la même empreinte."""
    contenu = {
        "bail": edl.bail_id, "type": edl.type, "date": edl.date.isoformat() if edl.date else "",
        "compteurs": [edl.compteur_electricite, edl.compteur_gaz, edl.compteur_eau_froide, edl.compteur_eau_chaude],
        "cles": edl.nb_cles, "nouvelle_adresse": edl.nouvelle_adresse, "observations": edl.observations,
        "signataires": [edl.signataire_bailleur, edl.signataire_locataire],
        "elements": [[e.piece, e.nom, e.etat, e.quantite, e.commentaire, e.etat_entree, [p.empreinte for p in e.photos.all()]]
                     for e in edl.elements.prefetch_related("photos")],
        "signatures": [hashlib.sha256(edl.signature_bailleur.encode()).hexdigest(), hashlib.sha256(edl.signature_locataire.encode()).hexdigest()],
        "bailleur_signe_le": edl.bailleur_signe_le.isoformat() if edl.bailleur_signe_le else "",
    }
    photos_compteurs = [[p.compteur, p.empreinte] for p in edl.photos.filter(element__isnull=True).order_by("recue_le", "pk")]
    if photos_compteurs:
        contenu["photos_compteurs"] = photos_compteurs
    return json.dumps(contenu, ensure_ascii=False, sort_keys=True)


COMPTEURS = [("electricite", "Électricité", "compteur_electricite"), ("gaz", "Gaz", "compteur_gaz"),
             ("eau_froide", "Eau froide", "compteur_eau_froide"), ("eau_chaude", "Eau chaude", "compteur_eau_chaude")]


def separer_hp_hc(index):
    """« HP 12345 / HC 6789 » → ("12345", "6789", "") ; un index unique → ("", "", index)."""
    import re

    texte = (index or "").strip()
    hp = re.search(r"\bHP\s*:?\s*([^/;,]+)", texte, re.I)
    hc = re.search(r"\bHC\s*:?\s*([^/;,]+)", texte, re.I)
    if not (hp or hc):
        return "", "", texte
    return (hp.group(1).strip() if hp else ""), (hc.group(1).strip() if hc else ""), ""


def assembler_hp_hc(hp, hc, base):
    """Heures pleines / creuses saisies : « HP … / HC … » (format du bail) ; sinon l'index unique."""
    hp, hc = (hp or "").strip(), (hc or "").strip()
    if hp or hc:
        return " / ".join(x for x in (f"HP {hp}" if hp else "", f"HC {hc}" if hc else "") if x)
    return (base or "").strip()


def photos_compteurs(edl):
    """{code compteur: [photos]} pour les compteurs."""
    resultat = {code: [] for code, _, _ in COMPTEURS}
    for p in edl.photos.filter(element__isnull=True).order_by("recue_le", "pk"):
        resultat.setdefault(p.compteur, []).append(p)
    return resultat


TITRE_NOTES = "À faire avant la prochaine entrée"


def enregistrer_notes(edl, texte):
    """Notes libres « à faire avant la prochaine entrée » : une tâche dans « À faire » (rappel du bien, daté du jour) les reprend.
    Vider les notes retire la tâche si elle n'a pas été faite."""
    from .models import Rappel

    texte = (texte or "").strip()[:5000]
    edl.notes_prochaine_entree = texte
    rappel = edl.rappel_notes
    if texte:
        titre = f"{TITRE_NOTES} – {edl.bail.lot}"[:200]
        if rappel is None or rappel.fait:
            rappel = Rappel(date=timezone.localdate(), categorie=Rappel.Categorie.TRAVAUX, bien=edl.bail.lot.bien)
        rappel.titre, rappel.notes, rappel.actif = titre, texte, True
        rappel.save()
        edl.rappel_notes = rappel
    elif rappel is not None:
        if not rappel.fait:
            rappel.delete()
        edl.rappel_notes = None
    edl.save(update_fields=["notes_prochaine_entree", "rappel_notes"])
    return edl.rappel_notes


def calculer_empreinte(edl):
    return hashlib.sha256(contenu_signe(edl).encode()).hexdigest()


def integre(edl):
    """True si rien n'a changé depuis la signature (contenu et photos)."""
    if not edl.signe:
        return None
    if calculer_empreinte(edl) != edl.empreinte:
        return False
    for p in PhotoEDL.objects.filter(edl=edl):
        try:
            with p.image.open("rb") as f:
                if hashlib.sha256(f.read()).hexdigest() != p.empreinte:
                    return False
        except (FileNotFoundError, OSError):
            return False
    return True


SIGNATURE_PREFIXE = "data:image/png;base64,"


def signature_valide(donnees):
    return isinstance(donnees, str) and donnees.startswith(SIGNATURE_PREFIXE) and 200 < len(donnees) < 400_000


def signer(edl, qui, donnees):
    """Le bailleur signe d'abord, puis le locataire : l'état des lieux est alors horodaté et verrouillé."""
    maintenant = timezone.now()
    if qui == "bailleur":
        edl.signature_bailleur, edl.bailleur_signe_le = donnees, maintenant
        edl.save(update_fields=["signature_bailleur", "bailleur_signe_le"])
        return
    edl.signature_locataire, edl.signe_le = donnees, maintenant
    edl.empreinte = calculer_empreinte(edl)
    edl.save(update_fields=["signature_locataire", "signe_le", "empreinte"])


def differences(edl):
    """Sortie : éléments dont l'état s'est dégradé depuis l'entrée."""
    return [e for e in edl.elements.all() if e.degrade]


def avancement(edl):
    elements = list(edl.elements.all())
    faits = sum(1 for e in elements if e.etat)
    return faits, len(elements)
