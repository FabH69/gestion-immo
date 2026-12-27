"""Échéances de prêt payées par le relevé de banque : prélèvement partiel (provision insuffisante) et son complément,
déblocages du capital emprunté.

Chaque ligne « échéance de prêt » retient la date de l'échéance du tableau qu'elle paie (LigneReleve.echeance_pret). Une
échéance dont les lignes font moins que son montant (à 3 % près, comme la reconnaissance au montant) est « prélevée en
partie » : il reste à prélever la différence. Les intérêts et l'assurance comptés restent ceux du tableau (ils sont dus
même si la banque n'a pas pu tout prélever) ; seul l'argent qui sort de la banque suit le relevé : le reste est une
dette envers la banque jusqu'au complément (bilan, FEC)."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

ZERO = Decimal(0)
DEUX = Decimal("0.01")
ECART = Decimal("0.03")  # même tolérance que la reconnaissance au montant (assurance qui varie, tableau estimé)
APRES = 90  # jours après l'échéance où un complément peut encore arriver
AVANT = 20  # jours avant ou après pour la ligne de l'échéance elle-même


@dataclass
class EtatEcheance:
    pret: object
    date: date
    du: Decimal
    lignes: list = field(default_factory=list)

    @property
    def preleve(self):
        return sum((-l.montant for l in self.lignes), ZERO)

    def preleve_au(self, jour):
        return sum((-l.montant for l in self.lignes if l.date <= jour), ZERO)

    @property
    def reste(self):
        return (self.du - self.preleve).quantize(DEUX)

    @property
    def partielle(self):
        """Prélevée en partie : au moins une ligne et il manque plus que l'écart toléré."""
        return bool(self.lignes) and self.reste > self.du * ECART

    def reste_au(self, jour):
        """Ce qui reste dû à la banque au soir de `jour` (0 si l'échéance n'est pas suivie ligne à ligne ou est soldée)."""
        if not self.lignes or self.date > jour:
            return ZERO
        reste = (self.du - self.preleve_au(jour)).quantize(DEUX)
        return reste if reste > self.du * ECART else ZERO


def _du(e):
    return (e["mensualite"] + e["assurance"]).quantize(DEUX)


def etats(pret, lignes=None):
    """{date d'échéance: EtatEcheance} du tableau du prêt, avec les lignes du relevé qui les paient."""
    from .models import LigneReleve

    out = {e["date"]: EtatEcheance(pret, e["date"], _du(e)) for e in pret.echeancier() if _du(e)}
    if lignes is None:
        lignes = LigneReleve.objects.filter(pret=pret, nature=LigneReleve.Nature.PRET, echeance_pret__isnull=False, montant__lt=0)
    for l in lignes:
        if l.echeance_pret in out and l.montant < 0:
            out[l.echeance_pret].lignes.append(l)
    return out


def partielles(pret, etats_=None):
    """Échéances prélevées en partie, la plus ancienne d'abord."""
    return sorted((e for e in (etats_ or etats(pret)).values() if e.partielle), key=lambda e: e.date)


def echeance_payee(pret, ligne, etats_=None):
    """Échéance du tableau que paie cette ligne : le complément d'une échéance prélevée en partie (même reste), sinon
    l'échéance la plus proche pas encore payée, sinon une échéance prélevée en partie, sinon la plus proche. None si aucune
    échéance n'est à moins de 20 jours (ou 90 jours après une échéance prélevée en partie)."""
    etats_ = etats_ if etats_ is not None else etats(pret)
    m = -ligne.montant
    autres = [e for e in etats_.values() if all(x.pk != ligne.pk for x in e.lignes)]
    ouvertes = [e for e in autres if e.partielle and e.date <= ligne.date <= e.date + timedelta(days=APRES)]
    pareil = [e for e in ouvertes if abs(e.reste - m) <= max(e.reste * ECART, DEUX)]
    if pareil:
        return min(pareil, key=lambda e: e.date).date
    proches = [e for e in autres if abs((e.date - ligne.date).days) <= AVANT]
    libres = [e for e in proches if not e.lignes]
    for groupe in (libres, ouvertes, proches):
        if groupe:
            return min(groupe, key=lambda e: (abs((e.date - ligne.date).days), e.date)).date
    return None


def restes_au(prets, jour):
    """[(prêt, date de l'échéance, reste)] des échéances prélevées en partie encore dues à la banque au soir de `jour`."""
    out = []
    for pret in prets:
        for e in etats(pret).values():
            r = e.reste_au(jour)
            if r:
                out.append((pret, e.date, r))
    return out


def total_debloque(pret, sans=None):
    """Capital versé par la banque d'après le relevé : lignes « déblocage » du prêt (frais retenus compris)."""
    from .models import LigneReleve

    total = ZERO
    qs = LigneReleve.objects.filter(pret=pret, nature=LigneReleve.Nature.DEBLOCAGE).select_related("piece")
    for l in qs:
        if sans is not None and l.pk == sans.pk:
            continue
        total += l.montant + frais_retenus(l)
    return total


def frais_retenus(ligne):
    """Frais de dossier ou de garantie gardés par la banque sur ce versement (dépense créée avec la ligne)."""
    return ligne.piece.montant if ligne.piece_id and ligne.cree and ligne.piece.montant else ZERO
