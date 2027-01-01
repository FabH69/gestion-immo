"""Bail Word : tableau « Annexes » (rubrique Pièces annexées) et bloc des signatures adaptés au bail.

- Une ligne du tableau des annexes dont la 1re colonne porte le nom d'un document annexe (Paramètres › Documents annexes)
  n'est gardée que si ce document est coché sur le bail ; un document coché absent du modèle est ajouté sous la dernière
  ligne d'annexe, avec la mise en forme de cette ligne.
- La ligne « Acte de caution solidaire » et la colonne « LA CAUTION » des signatures ne restent que s'il y a un garant
  (caution d'une personne) sur le bail.
Les autres lignes (« Nombre de clés remises », « Rayés nuls »…) ne bougent pas.
"""
import re
from html import escape, unescape

from .word import normaliser

_TABLEAU = re.compile(r"<w:tbl>.*?</w:tbl>", re.S)
_LIGNE = re.compile(r"<w:tr[ >].*?</w:tr>", re.S)
_CELLULE = re.compile(r"<w:tc>.*?</w:tc>", re.S)
_TEXTE = re.compile(r"(<w:t(?: [^>]*)?>)([^<]*)(</w:t>)")
_PARAGRAPHE = re.compile(r"<w:p[ >].*?</w:p>", re.S)

LIGNES_CAUTION = {normaliser(t) for t in ("Acte de caution solidaire", "Actes de caution solidaire", "Acte de cautionnement",
                                          "Actes de cautionnement", "Acte(s) de caution solidaire", "Caution solidaire")}
COLONNES_CAUTION = {normaliser(t) for t in ("LA CAUTION", "LES CAUTIONS", "LE GARANT", "LES GARANTS", "LE(S) GARANT(S)",
                                            "LA OU LES CAUTIONS", "LA(LES) CAUTION(S)", "CAUTION")}


def _texte(xml):
    return "".join(unescape(m.group(2)) for m in _TEXTE.finditer(xml)).strip()


def _premier_paragraphe(cellule):
    for p in _PARAGRAPHE.finditer(cellule):
        t = _texte(p.group(0))
        if t:
            return t
    return ""


def _remplacer_texte_cellule(cellule, texte):
    """Le 1er texte de la cellule prend la valeur, les autres morceaux sont vidés (la mise en forme du 1er est gardée)."""
    vu = []

    def remplacer(m):
        if vu:
            return m.group(1) + m.group(3)
        vu.append(1)
        return '<w:t xml:space="preserve">' + escape(texte, quote=False) + m.group(3)

    return _TEXTE.sub(remplacer, cellule)


def _alterner_fonds(tbl, paire):
    """Lignes zébrées du modèle de l'appli (F7FAFA / FFFFFF) : l'alternance est refaite sur tout le tableau après suppressions
    et ajouts ; les lignes d'une autre couleur (en-tête) ne comptent pas."""
    if len(paire) != 2:
        return tbl
    rang = [0]

    def ligne(m):
        l = m.group(0)
        fonds = {f.upper() for f in re.findall(r'<w:shd [^>]*w:fill="([0-9A-Fa-f]{6})"', l)}
        if not fonds or not fonds <= set(paire):
            return l
        c = paire[rang[0] % 2]
        rang[0] += 1
        return re.sub(r'(<w:shd [^>]*w:fill=")[0-9A-Fa-f]{6}(")', lambda x: x.group(1) + c + x.group(2), l)

    return _LIGNE.sub(ligne, tbl)


def _paire_de_fonds(lignes):
    couleurs = []
    for l in lignes:
        fonds = {f.upper() for f in re.findall(r'<w:shd [^>]*w:fill="([0-9A-Fa-f]{6})"', l)}
        if len(fonds) == 1:
            couleurs.append(fonds.pop())
    paire = list(dict.fromkeys(couleurs))
    return paire if len(paire) == 2 else []


def adapter_annexes(xml, cochees, connues, caution):
    """cochees : [(nom, description)] dans l'ordre ; connues : noms de tous les documents annexes ; caution : garant saisi."""
    cles_cochees = {normaliser(n): (n, d) for n, d in cochees}
    cles_connues = {normaliser(n) for n in connues} | set(cles_cochees)

    def tableau(m):
        tbl = m.group(0)
        lignes = list(_LIGNE.finditer(tbl))
        role = []  # "annexe" / "caution" / None pour chaque ligne
        for l in lignes:
            cellules = _CELLULE.findall(l.group(0))
            cle = normaliser(_premier_paragraphe(cellules[0])) if len(cellules) >= 2 else ""
            role.append("caution" if cle in LIGNES_CAUTION else "annexe" if cle in cles_connues else None)
        if not any(role):
            return tbl
        presents = {normaliser(_premier_paragraphe(_CELLULE.findall(l.group(0))[0])) for l, r in zip(lignes, role) if r == "annexe"}
        indices = [i for i, r in enumerate(role) if r]
        modele = lignes[indices[0]].group(0)
        nouvelles = []
        for i in indices:
            ligne, r = lignes[i].group(0), role[i]
            if r == "caution" and caution:
                nouvelles.append(ligne)
            elif r == "annexe":
                cle = normaliser(_premier_paragraphe(_CELLULE.findall(ligne)[0]))
                if cle in cles_cochees:
                    nouvelles.append(ligne)
        # documents cochés absents du modèle : ajoutés avant la ligne de caution (ou à la fin des annexes)
        ajouts = []
        for cle, (nom, description) in cles_cochees.items():
            if cle in presents:
                continue
            cellules = _CELLULE.findall(modele)
            ligne = modele.replace(cellules[0], _remplacer_texte_cellule(cellules[0], nom), 1)
            ligne = ligne.replace(cellules[1], _remplacer_texte_cellule(cellules[1], description), 1)
            ajouts.append(ligne)
        pos = next((k for k, l in enumerate(nouvelles) if normaliser(_premier_paragraphe(_CELLULE.findall(l)[0])) in LIGNES_CAUTION), len(nouvelles))
        nouvelles[pos:pos] = ajouts
        paire = _paire_de_fonds([lignes[i].group(0) for i in indices])
        debut, fin = lignes[indices[0]].start(), lignes[indices[-1]].end()
        # les lignes non concernées placées entre deux annexes restent après le bloc
        milieu = "".join(lignes[i].group(0) for i in range(indices[0], indices[-1] + 1) if not role[i])
        return _alterner_fonds(tbl[:debut] + "".join(nouvelles) + milieu + tbl[fin:], paire)

    return _TABLEAU.sub(tableau, xml)


def retirer_colonne_caution(xml):
    """Tableau des signatures : la colonne « LA CAUTION » est retirée, sa largeur répartie sur les autres colonnes."""
    def tableau(m):
        tbl = m.group(0)
        lignes = _LIGNE.findall(tbl)
        if not lignes:
            return tbl
        entete = _CELLULE.findall(lignes[0])
        if len(entete) < 2 or "gridSpan" in lignes[0]:
            return tbl
        idx = next((i for i, c in enumerate(entete) if normaliser(_premier_paragraphe(c)) in COLONNES_CAUTION), None)
        if idx is None:
            return tbl
        for ligne in lignes:
            cellules = _CELLULE.findall(ligne)
            if len(cellules) != len(entete):
                return tbl  # cellules fusionnées : on ne touche à rien
        grille = re.search(r"<w:tblGrid>(.*?)</w:tblGrid>", tbl, re.S)
        largeurs = [int(x) for x in re.findall(r'<w:gridCol w:w="(\d+)"/>', grille.group(1))] if grille else []
        if largeurs and len(largeurs) == len(entete):
            retiree = largeurs.pop(idx)
            reste = len(largeurs)
            largeurs = [w + retiree // reste + (1 if k < retiree % reste else 0) for k, w in enumerate(largeurs)]
            tbl = tbl.replace(grille.group(0), "<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in largeurs) + "</w:tblGrid>")
        else:
            largeurs = []

        def ligne_sans(lm):
            ligne = lm.group(0)
            cellules = _CELLULE.findall(ligne)
            ligne = ligne.replace(cellules[idx], "", 1)
            if largeurs:
                restantes = [c for k, c in enumerate(cellules) if k != idx]
                for c, w in zip(restantes, largeurs):
                    ligne = ligne.replace(c, re.sub(r'(<w:tcW [^>]*w:w=")\d+(")', lambda x: f"{x.group(1)}{w}{x.group(2)}", c, count=1), 1)
            return ligne

        return _LIGNE.sub(ligne_sans, tbl)

    return _TABLEAU.sub(tableau, xml)


def adapter_xml(xml, cochees, connues, caution):
    xml = adapter_annexes(xml, cochees, connues, caution)
    if not caution:
        xml = retirer_colonne_caution(xml)
    return xml


def annexes_cochees(bail):
    """Documents annexes cochés sur le bail, actifs et adaptés à son type, dans l'ordre de la liste."""
    if not bail.pk:
        return []
    return [a for a in bail.annexes.filter(actif=True).order_by("ordre", "nom") if a.convient(bail)]


def caution_physique(bail):
    """Un garant (personne qui se porte caution) est saisi sur le bail."""
    return bool(bail.pk) and bail.garants.exists()


def adaptateur(bail):
    """Fonction xml → xml à passer à remplir_docx pour un modèle de bail."""
    from .models import DocumentAnnexe

    cochees = [(a.nom, a.description) for a in annexes_cochees(bail)]
    connues = list(DocumentAnnexe.objects.values_list("nom", flat=True))
    caution = caution_physique(bail)
    return lambda xml: adapter_xml(xml, cochees, connues, caution)


# DPE déposé sur la fiche du lot : joint aux annexes de chaque bail de ce logement (avec la ligne « Diagnostics »)
PIECES_DPE = (("fichier_dpe", "DPE"), ("attestation_dpe", "Attestation ADEME du DPE"))


def _diagnostics_joints(bail):
    """Le DPE suit la ligne « Diagnostics » des annexes : joint si elle est cochée sur le bail (ou s'il n'y a pas de telle ligne)."""
    from .models import DocumentAnnexe

    if bail.type in ("parking", "commercial", "professionnel"):
        return False
    lignes = [a for a in DocumentAnnexe.objects.filter(actif=True) if normaliser(a.nom).startswith("diagnostic") and a.convient(bail)]
    if not lignes:
        return True
    if not bail.pk:
        return False
    return bail.annexes.filter(pk__in=[a.pk for a in lignes]).exists()


def pieces_dpe_du_lot(bail):
    """[(code du champ, libellé)] des documents DPE déposés sur le lot du bail et à joindre au bail."""
    if not bail.lot_id:
        return []
    lot = bail.lot
    presents = [(champ, libelle) for champ, libelle in PIECES_DPE if getattr(lot, champ)]
    return presents if presents and _diagnostics_joints(bail) else []


def ouvrir_piece_dpe(lot, champ):
    """(fichier ouvert en lecture binaire, nom de fichier lisible) ou None."""
    from pathlib import Path

    fichier = getattr(lot, champ, None) if champ in dict(PIECES_DPE) else None
    if not fichier:
        return None
    try:
        f = fichier.open("rb")
    except (FileNotFoundError, OSError):
        return None
    extension = Path(fichier.name).suffix.lower() or ".pdf"
    nom = f"{dict(PIECES_DPE)[champ]} - {lot}".replace("/", "-").strip()
    return f, nom + extension
