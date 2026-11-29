"""Reprise de l'historique d'un dossier qui a un bilan (LMNP 2031/2033, sociétés) : bilan d'ouverture au 31/12 de
l'année précédant la première année tenue dans l'appli, saisi à la main ou repris des soldes d'un FEC importé.

- Immobilisations et amortissements cumulés : lus dans le registre (reprise de l'existant ou import FEC), pas ressaisis.
- Banque : une ligne par compte bancaire ; elle devient le solde au 1/1 de ce compte dans le contrôle du solde.
- Comptes d'associés, emprunts, capital, créances, dettes : lignes libres ; les emprunts sont comparés au capital
  restant dû des prêts de l'appli.
- Actif = passif : l'écart est affiché."""
import re
from datetime import date
from decimal import Decimal

from django.db import transaction

from . import amortissements, dossiers
from .models import ExerciceBancaire, ImportFEC, LigneBilanOuverture

ZERO = Decimal("0.00")
R = LigneBilanOuverture.Rubrique

# Racines du plan comptable → rubrique (la plus longue racine gagne). Les classes 2 (immobilisations) et 28 sont reprises
# par l'import FEC lui-même dans le registre des immobilisations.
RACINES = [("512", R.TRESORERIE), ("514", R.TRESORERIE), ("517", R.TRESORERIE), ("53", R.TRESORERIE), ("5", R.TRESORERIE),
           ("455", R.ASSOCIES), ("108", R.ASSOCIES), ("164", R.EMPRUNTS), ("168", R.EMPRUNTS), ("165", R.DEPOTS),
           ("10", R.CAPITAUX), ("11", R.CAPITAUX), ("12", R.CAPITAUX), ("13", R.CAPITAUX), ("14", R.CAPITAUX), ("15", R.CAPITAUX),
           ("411", R.CREANCES), ("4181", R.CREANCES), ("486", R.AUTRE_ACTIF), ("487", R.DETTES), ("40", R.DETTES)]


def concerne(dossier):
    return dossier is not None and dossier["formulaire"] in ("2031", "societe")


def rubrique_du_compte(compte, solde):
    """Rubrique d'un compte de bilan du FEC ; solde = débit − crédit (sens pour les comptes de tiers mixtes)."""
    if compte.startswith(("2", "28", "29", "6", "7")):
        return None
    for racine, rubrique in sorted(RACINES, key=lambda x: -len(x[0])):
        if compte.startswith(racine):
            return rubrique
    if compte.startswith("4"):
        return R.AUTRE_ACTIF if solde > 0 else R.DETTES
    return R.CAPITAUX if compte.startswith("1") else None


def montant_rubrique(rubrique, solde):
    """Montant positif du côté de la rubrique (actif : débit − crédit ; passif : crédit − débit)."""
    return solde if rubrique in LigneBilanOuverture.ACTIF else -solde


def _mots(texte):
    return {m for m in re.findall(r"[A-Z0-9]{3,}", (texte or "").upper())}


def compte_bancaire_du_libelle(libelle, comptes):
    """Le compte bancaire de l'appli qui correspond à un compte 512 du FEC : le seul du dossier, ou celui dont le nom
    ou la banque partagent un mot avec le libellé."""
    if len(comptes) == 1:
        return comptes[0]
    mots = _mots(libelle)
    trouves = [c for c in comptes if mots & (_mots(c.nom) | _mots(c.banque))]
    return trouves[0] if len(trouves) == 1 else None


def comptes_du_dossier(dossier):
    from .soldes import comptes_du_dossier as cd

    return cd(dossier)


def annees(dossier):
    return sorted(set(LigneBilanOuverture.objects.filter(dossier=dossier["code"]).values_list("annee", flat=True)))


def bilan(dossier, annee):
    """Le bilan d'ouverture au 31/12/(annee − 1) : rubriques, immobilisations du registre, totaux et contrôles."""
    lignes = list(LigneBilanOuverture.objects.filter(dossier=dossier["code"], annee=annee).select_related("compte_bancaire", "import_fec"))
    reg, total_reg = amortissements.registre(dossier, annee - 1)
    immo_brut = total_reg["valeur"]
    immo_amort = total_reg["anterieurs"] + total_reg["dotation"]
    immo_net = total_reg["vnc"]
    rubriques = []
    for code, titre in R.choices:
        ls = [l for l in lignes if l.rubrique == code]
        rubriques.append({"code": code, "titre": titre, "actif": code in LigneBilanOuverture.ACTIF, "lignes": ls,
                          "total": sum((l.montant for l in ls), ZERO)})
    actif = immo_net + sum((r["total"] for r in rubriques if r["actif"]), ZERO)
    passif = sum((r["total"] for r in rubriques if not r["actif"]), ZERO)
    from .fec import _prets

    fin = date(annee - 1, 12, 31)
    prets = list(_prets(dossier, dossiers.biens(dossier)))
    emprunts_appli = sum((p.capital_restant_du(fin) for p in prets), ZERO)
    emprunts = next(r["total"] for r in rubriques if r["code"] == R.EMPRUNTS)
    comptes = comptes_du_dossier(dossier)
    sans_ligne = [c for c in comptes if not any(l.compte_bancaire_id == c.pk for l in lignes)]
    return {"annee": annee, "fin": fin, "lignes": lignes, "rubriques": rubriques, "registre": reg,
            "immo_brut": immo_brut, "immo_amort": immo_amort, "immo_net": immo_net, "nb_immos": len(reg),
            "actif": actif, "passif": passif, "ecart": actif - passif, "vide": not lignes and not reg,
            "prets": prets, "emprunts_appli": emprunts_appli, "ecart_emprunts": emprunts - emprunts_appli if prets else None,
            "comptes": comptes, "comptes_sans_ligne": sans_ligne,
            "fecs": list(ImportFEC.objects.filter(dossier=dossier["code"], etat=ImportFEC.Etat.IMPORTE))}


def tresorerie_d_ouverture(compte_id, annee):
    """Ligne « Banque » du bilan d'ouverture de ce compte pour l'année (solde au 1/1), ou None."""
    return LigneBilanOuverture.objects.filter(compte_bancaire_id=compte_id, annee=annee, rubrique=R.TRESORERIE).first()


class Verrouille(Exception):
    pass


def _verifier_compte(compte_id, annee):
    if compte_id and ExerciceBancaire.est_verrouillee(compte_id, annee):
        ex = ExerciceBancaire.objects.select_related("compte").get(compte_id=compte_id, annee=annee)
        raise Verrouille(f"{ex.motif} : son solde au 1/1 ne peut plus changer ({ex.comment_debloquer})")


@transaction.atomic
def depuis_fec(dossier, imp, annee):
    """Remplace les lignes reprises de ce FEC par ses soldes de bilan (classes 1, 4, 5). Renvoie le nombre de lignes."""
    comptes = comptes_du_dossier(dossier)
    LigneBilanOuverture.objects.filter(dossier=dossier["code"], annee=annee, import_fec=imp).delete()
    pris = {l.compte_bancaire_id for l in LigneBilanOuverture.objects.filter(dossier=dossier["code"], annee=annee,
                                                                               compte_bancaire__isnull=False)}
    n = 0
    for s in imp.soldes.all().order_by("compte"):
        solde = s.debit - s.credit
        rubrique = rubrique_du_compte(s.compte, solde)
        if not solde or rubrique is None:
            continue
        compte = compte_bancaire_du_libelle(s.libelle, comptes) if rubrique == R.TRESORERIE else None
        if compte and compte.pk in pris:
            compte = None
        if compte:
            _verifier_compte(compte.pk, annee)
            pris.add(compte.pk)
        LigneBilanOuverture.objects.create(dossier=dossier["code"], annee=annee, rubrique=rubrique, compte_bancaire=compte,
                                           libelle=f"{s.compte} {s.libelle}".strip()[:200], compte_fec=s.compte,
                                           montant=montant_rubrique(rubrique, solde), import_fec=imp)
        n += 1
    return n


def _decimal(texte):
    t = (texte or "").replace(" ", "").replace("\xa0", "").replace(" ", "").replace("€", "").replace(",", ".").replace("−", "-")
    if not t:
        return None
    return Decimal(t).quantize(Decimal("0.01"))


@transaction.atomic
def enregistrer(dossier, annee, post):
    """Formulaire de la page : lignes existantes (l_<pk>_…) modifiées ou supprimées, une ligne nouvelle par rubrique
    (n_<rubrique>_…) et une par compte bancaire sans ligne (n_cpt_<pk>). Renvoie (créées, modifiées, supprimées)."""
    comptes = {str(c.pk): c for c in comptes_du_dossier(dossier)}
    creees = modifiees = supprimees = 0
    for l in LigneBilanOuverture.objects.filter(dossier=dossier["code"], annee=annee):
        p = f"l_{l.pk}_"
        if post.get(p + "suppr"):
            _verifier_compte(l.compte_bancaire_id, annee)
            l.delete()
            supprimees += 1
            continue
        if p + "montant" not in post:
            continue
        montant = _decimal(post.get(p + "montant"))
        libelle = post.get(p + "libelle", l.libelle).strip()[:200]
        compte = comptes.get(post.get(p + "compte", "")) if l.rubrique == R.TRESORERIE else None
        compte_id = compte.pk if compte else None
        if montant is None:
            continue
        if (montant, libelle, compte_id) != (l.montant, l.libelle, l.compte_bancaire_id):
            _verifier_compte(l.compte_bancaire_id, annee)
            _verifier_compte(compte_id, annee)
            l.montant, l.libelle, l.compte_bancaire_id = montant, libelle, compte_id
            l.save()
            modifiees += 1
    for code, _ in R.choices:
        montant = _decimal(post.get(f"n_{code}_montant"))
        if montant is None:
            continue
        compte = comptes.get(post.get(f"n_{code}_compte", "")) if code == R.TRESORERIE else None
        _verifier_compte(compte.pk if compte else None, annee)
        LigneBilanOuverture.objects.create(dossier=dossier["code"], annee=annee, rubrique=code, montant=montant, compte_bancaire=compte,
                                           libelle=post.get(f"n_{code}_libelle", "").strip()[:200] or (compte.nom if compte else ""))
        creees += 1
    for pk, compte in comptes.items():
        montant = _decimal(post.get(f"n_cpt_{pk}"))
        if montant is None or LigneBilanOuverture.objects.filter(dossier=dossier["code"], annee=annee, compte_bancaire=compte).exists():
            continue
        _verifier_compte(compte.pk, annee)
        LigneBilanOuverture.objects.create(dossier=dossier["code"], annee=annee, rubrique=R.TRESORERIE, montant=montant,
                                           compte_bancaire=compte, libelle=compte.nom)
        creees += 1
    return creees, modifiees, supprimees
