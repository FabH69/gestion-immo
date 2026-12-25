"""Soldes bancaires connus sans relevé, pour les années tenues avant l'appli (par le comptable) : montants réels seulement,
jamais d'estimation.

- solde au 31/12/N : la ligne « Banque » du bilan d'ouverture au 31/12/N (première année tenue N+1, saisi, repris d'un
  fichier ou des soldes d'un FEC), sinon le solde du compte 512 du FEC importé dont l'exercice se clôt le 31/12/N ;
- solde au 1/1/N : 0 quand la société titulaire du compte a été immatriculée pendant l'année N (aucun compte avant) ;
- années tenues par le comptable : celles d'avant la première année tenue dans l'appli (année du bilan d'ouverture, ou
  année qui suit la clôture du premier FEC importé). Leur solde n'est pas à vérifier sur le relevé : l'accueil et les
  contrôles ne les demandent plus.

Une ligne « Banque » d'un bilan d'ouverture qui n'a pas de compte bancaire choisi est rattachée d'après son libellé
(compte_bancaire_du_libelle : nom de la banque, « compte excédent » → compte de trésorerie…)."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from . import memo_page


@dataclass
class Repris:
    montant: Decimal
    origine: str


@dataclass
class Reprise:
    fin: dict = field(default_factory=dict)  # {année: Repris} solde au 31/12
    debut: dict = field(default_factory=dict)  # {année: Repris} solde au 1/1
    premiere_annee: int | None = None  # première année tenue dans l'appli

    def tenue_par_le_comptable(self, annee):
        return self.premiere_annee is not None and annee < self.premiere_annee


def _fr(montant):
    return f"{montant:,.2f}".replace(",", " ").replace(".", ",") + " €"


def _calcul():
    from . import dossiers
    from .bilan_ouverture import compte_bancaire_du_libelle
    from .models import ImportFEC, LigneBilanOuverture
    from .soldes import comptes_du_dossier

    R = LigneBilanOuverture.Rubrique
    resultat = {}
    cache_comptes = {}

    def comptes_de(code):
        if code not in cache_comptes:
            d = dossiers.trouver(code)
            cache_comptes[code] = comptes_du_dossier(d) if d else []
        return cache_comptes[code]

    def reprise(compte_id):
        return resultat.setdefault(compte_id, Reprise())

    def premiere(code, annee):
        for c in comptes_de(code):
            r = reprise(c.pk)
            r.premiere_annee = annee if r.premiere_annee is None else min(r.premiere_annee, annee)

    # Bilans d'ouverture : la ligne « Banque » de l'année A est le solde au 31/12/(A − 1)
    lignes = list(LigneBilanOuverture.objects.all().order_by("dossier", "annee", "compte_bancaire_id", "pk"))
    for code, annee in {(l.dossier, l.annee) for l in lignes}:
        premiere(code, annee)
    for (code, annee) in sorted({(l.dossier, l.annee) for l in lignes if l.rubrique == R.TRESORERIE}):
        groupe = [l for l in lignes if l.dossier == code and l.annee == annee and l.rubrique == R.TRESORERIE]
        comptes = comptes_de(code)
        pris = {l.compte_bancaire_id for l in groupe if l.compte_bancaire_id}
        for l in groupe:
            compte_id = l.compte_bancaire_id
            if compte_id is None:
                libres = [c for c in comptes if c.pk not in pris]
                c = compte_bancaire_du_libelle(l.libelle, libres) if libres else None
                if c is None:
                    continue
                compte_id = c.pk
                pris.add(compte_id)
                # le 1/1 de l'année A vient aussi de cette ligne (contrôle du solde : bilan d'ouverture)
                reprise(compte_id).debut.setdefault(annee, Repris(
                    l.montant, f"bilan d'ouverture au 31/12/{annee - 1} (ligne « {l.libelle} »)"))
            reprise(compte_id).fin.setdefault(annee - 1, Repris(
                l.montant, f"bilan d'ouverture au 31/12/{annee - 1}{' (repris du FEC)' if l.import_fec_id else ''}"))
    # FEC importés : compte 512 à la clôture d'un exercice qui finit le 31/12
    for imp in ImportFEC.objects.filter(etat=ImportFEC.Etat.IMPORTE).exclude(date_cloture=None).order_by("date_cloture", "pk"):
        premiere(imp.dossier, imp.date_cloture.year + 1)
        if (imp.date_cloture.month, imp.date_cloture.day) != (12, 31):
            continue
        annee, comptes = imp.date_cloture.year, comptes_de(imp.dossier)
        pris = set()
        for s in imp.soldes.filter(compte__startswith="51").order_by("compte"):
            libres = [c for c in comptes if c.pk not in pris]
            c = compte_bancaire_du_libelle(s.libelle, libres) if libres else None
            if c is None:
                continue
            pris.add(c.pk)
            reprise(c.pk).fin.setdefault(annee, Repris(
                s.debit - s.credit, f"FEC du comptable « {imp.nom_fichier} », compte {s.compte} au 31/12/{annee}"))
    return resultat


def _toutes():
    partage = memo_page.partage("soldes_reprise", _calcul)
    return partage if partage is not None else _calcul()


def du_compte(compte):
    """Reprise d'un compte bancaire : soldes connus sans relevé et première année tenue dans l'appli."""
    r = _toutes().get(compte.pk)
    r = Reprise(fin=dict(r.fin), debut=dict(r.debut), premiere_annee=r.premiere_annee) if r else Reprise()
    p = compte.proprietaire
    creation = getattr(p, "date_immatriculation", None)
    if creation and (creation.month, creation.day) != (1, 1) and p.type != "nom_propre":
        r.debut.setdefault(creation.year, Repris(Decimal("0.00"), f"{p.nom} immatriculée le {creation:%d/%m/%Y} : pas de compte au 1/1"))
    return r


def fin(compte, annee):
    return du_compte(compte).fin.get(annee)


def debut(compte, annee):
    return du_compte(compte).debut.get(annee)
