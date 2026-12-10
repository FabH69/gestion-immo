# Reprise ponctuelle (2026-12-10, demandée par Fabien) : loyers 2025 et 2026 des 4 baux de Pontcharra (SCI ALFAB, gérés
# par Pierrefeu) créés avant la reprise des indices IRL 2025 (migration 0143). Ils étaient déjà « encaissés par l'agence »,
# donc la migration ne les avait pas remis au bon montant (elle ne touche que les loyers pas encore payés) : ex. FILAIRE
# (1er) 433,58 € HC jusqu'en juillet 2025, 439,65 € à partir d'août 2025, comme le compte rendu de l'agence.
#
# Pour chaque loyer de 2025 et 2026 de ces baux, ni corrigé à la main ni remisé : le loyer HC prend celui en vigueur ce
# mois-là d'après le bail et ses révisions (charges inchangées). Le paiement « Encaissé par l'agence » suit le nouveau
# montant ; la ligne du récap annuel aussi si elle valait l'ancien loyer dû (sinon elle est gardée : c'est le chiffre de
# l'agence). Un loyer réglé par un autre paiement (virement du locataire, relevé) n'est que signalé. Une année verrouillée
# (déclaration faite, « Bloquer la saisie », exercice clôturé) n'est pas touchée : le script le dit et sera retenté à la
# mise à jour suivante, une fois l'année débloquée. Relancé, il ne change rien de plus.
import importlib
from decimal import Decimal

from django.apps import apps
from django.db import transaction

from patrimoine import agence as ag
from patrimoine import rapprochement
from patrimoine.models import Bail, Echeance, LigneRecapAgence, ModePaiement

ANNEES = (2025, 2026)


def _baux_pontcharra():
    m = importlib.import_module("patrimoine.migrations.0143_irl_2025_pontcharra")
    baux = []
    for nom, prenom, etage, *_ in m.BAUX:
        bail = m.bail_du_locataire(Bail, nom, prenom)
        if bail is None:
            print(f"    Pontcharra {etage} ({prenom} {nom}) : bail introuvable ou en double, rien fait.")
        else:
            baux.append((f"{etage} {prenom} {nom}", bail))
    return baux


def _corriger(e, nouveau):
    ancien_du = e.total - (e.remise or 0)
    parts = list(e.paiements.select_related("versement"))
    if any(p.versement_id is None or p.versement.mode != ModePaiement.AGENCE for p in parts if not (p.versement and p.versement.annule)):
        return f"réglé par un autre paiement que l'agence, laissé à {e.loyer_hc} € (à vérifier)"
    e.loyer_hc = nouveau
    e.save(update_fields=["loyer_hc"])
    nouveau_du = e.total - (e.remise or 0)
    ligne = LigneRecapAgence.objects.filter(echeance=e).select_related("recap").first()
    if ligne is not None:
        if ligne.montant == ancien_du:
            ligne.montant = nouveau_du
            ligne.save(update_fields=["montant"])
        ag._regler(e, ligne.montant, ligne.recap)
    elif parts:
        for p in parts:
            v = p.versement
            if v.paiements.exclude(echeance=e).exists():
                p.delete()
            else:
                v.delete()
        e.refresh_from_db()
        ag.encaisser_par_agence(e)
    e.mettre_a_jour_statut()
    return None


def _maj_loyers_pontcharra():
    bloque = False
    for nom, bail in _baux_pontcharra():
        bien = bail.lot.bien
        for annee in ANNEES:
            loyers = Echeance.objects.filter(bail=bail, nature=Echeance.Nature.LOYER, periode__year=annee, ajustee=False,
                                             remise=0).order_by("periode")
            changes = []
            for e in loyers:
                nouveau, _ = bail.montants_du_mois(e.periode)
                if nouveau == e.loyer_hc:
                    continue
                motif = rapprochement._verrou([bien], annee)
                if motif:
                    bloque = True
                    print(f"    Pontcharra {nom} : loyers {annee} pas corrigés, année verrouillée ({motif}).")
                    break
                ancien = e.loyer_hc
                with transaction.atomic():
                    probleme = _corriger(e, nouveau)
                if probleme:
                    print(f"    Pontcharra {nom} {e.periode:%m/%Y} : {probleme}.")
                else:
                    if changes and changes[-1][2:] == [ancien, nouveau]:
                        changes[-1][1] = e.periode
                    else:
                        changes.append([e.periode, e.periode, ancien, nouveau])
            if changes:
                texte = ", ".join(f"{d:%m}{'' if d == f else f'–{f:%m}'}/{annee} : {a} → {n} €" for d, f, a, n in changes)
                print(f"    Pontcharra {nom} : loyer HC corrigé ({texte}).")
    if bloque:
        raise SystemExit(1)


_maj_loyers_pontcharra()
