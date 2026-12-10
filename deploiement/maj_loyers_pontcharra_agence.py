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
from datetime import date
from decimal import Decimal

from django.apps import apps
from django.db import transaction

from patrimoine import agence as ag
from patrimoine import rapprochement
from patrimoine.models import Bail, Echeance, LigneRecapAgence, ModePaiement, RevisionLoyer

ANNEES = (2025, 2026)


def _norm(t):
    import unicodedata
    return " ".join("".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn").split())


def _trouver_bail(m, nom, prenom):
    """Bail du locataire en 2025 : même recherche que la migration 0143, sinon (nom saisi autrement, plusieurs baux)
    parmi les baux des biens de Pontcharra, celui dont un locataire contient le nom, le plus récent."""
    bail = m.bail_du_locataire(Bail, nom, prenom)
    if bail is not None:
        return bail
    candidats = []
    for b in (Bail.objects.filter(date_debut__lte=date(2025, 12, 31)).exclude(date_fin__lt=date(2025, 1, 1))
              .select_related("lot__bien").prefetch_related("locataires").order_by("-date_debut")):
        lieu = _norm(f"{b.lot.bien.nom} {b.lot.bien.adresse} {b.lot.bien.ville}")
        if not any(x in lieu for x in ("pontcharra", "vindry", "pierre morel")):
            continue
        if any(_norm(nom) in _norm(f"{l.nom} {l.prenom}") and _norm(prenom) in _norm(f"{l.nom} {l.prenom}")
               for l in b.locataires.all()):
            candidats.append(b)
    return candidats[0] if candidats else None


def _irl_2025(bail, entree):
    """Révision 2025 et loyer actuel du compte rendu de l'agence (comme la migration 0143), même si la migration n'a
    pas retrouvé le bail ou l'a sauté (date de dernière révision déjà plus récente)."""
    _, _, _, _, trimestre, annee, valeur, date_revision, loyer, avant = entree
    if avant is not None and not RevisionLoyer.objects.filter(bail=bail, date_effet=date_revision).exists():
        RevisionLoyer.objects.filter(bail=bail, date_effet__year=2025).delete()
        RevisionLoyer.objects.create(bail=bail, date_effet=date_revision, ancien_loyer=avant[0], ancien_irl=avant[1],
                                     nouvel_irl=valeur, trimestre=f"{trimestre} {annee}", nouveau_loyer=loyer, appliquee=True)
    if RevisionLoyer.objects.filter(bail=bail, appliquee=True, date_effet__gt=date_revision).exists():
        return  # révision 2026 déjà saisie : elle donne le loyer actuel
    bail.loyer_hc, bail.irl_trimestre, bail.irl_valeur = loyer, trimestre, valeur
    bail.indice_reference = f"IRL {trimestre} {annee} : {str(valeur).replace('.', ',')}"
    bail.date_derniere_revision = date_revision
    bail.save(update_fields=["loyer_hc", "irl_trimestre", "irl_valeur", "indice_reference", "date_derniere_revision"])


def _baux_pontcharra():
    m = importlib.import_module("patrimoine.migrations.0143_irl_2025_pontcharra")
    baux = []
    for entree in m.BAUX:
        nom, prenom, etage = entree[:3]
        bail = _trouver_bail(m, nom, prenom)
        if bail is None:
            print(f"    Pontcharra {etage} ({prenom} {nom}) : aucun bail 2025 de ce locataire trouvé, rien fait.")
            continue
        _irl_2025(bail, entree)
        bail = Bail.objects.get(pk=bail.pk)
        print(f"    Pontcharra {etage} {prenom} {nom} : bail {bail.lot} ; loyer HC janvier 2025 {bail.loyer_au(date(2025, 1, 1))} €, "
              f"décembre 2025 {bail.loyer_au(date(2025, 12, 1))} €, charges {bail.charges} €.")
        baux.append((f"{etage} {prenom} {nom}", bail))
    return baux


def _suppose(p):
    """Paiement « Supposé réglé » d'un ancien rattrapage : pas un vrai encaissement, remplacé par celui de l'agence."""
    return any((x or "").startswith(Bail.PAIEMENT_SUPPOSE) for x in (p.notes, p.versement.notes if p.versement_id else ""))


def _remplacable(p):
    return p.versement_id is not None and (p.versement.mode == ModePaiement.AGENCE or _suppose(p))


def _corriger(e, nouveau):
    ancien_du = e.total - (e.remise or 0)
    parts = [p for p in e.paiements.select_related("versement") if not (p.versement_id and p.versement.annule)]
    autres = [p for p in parts if not _remplacable(p)]
    if autres:
        v = autres[0].versement
        quoi = f"{v.get_mode_display().lower()} du {v.date:%d/%m/%Y}" if v else "un paiement"
        return f"réglé par un autre paiement que l'agence ({quoi}), laissé à {e.loyer_hc} € HC (à vérifier)"
    if any(_suppose(p) for p in parts):  # « Supposé réglé » : retiré, le loyer est encaissé par l'agence
        for p in parts:
            v = p.versement
            if v.paiements.exclude(echeance=e).exists():
                p.delete()
            else:
                v.delete()
        e.refresh_from_db()
        parts = []
    e.loyer_hc = nouveau
    e.save(update_fields=["loyer_hc"])
    nouveau_du = e.total - (e.remise or 0)
    ligne = LigneRecapAgence.objects.filter(echeance=e).select_related("recap").first()
    if ligne is not None:
        if ligne.montant == ancien_du:
            ligne.montant = nouveau_du
            ligne.save(update_fields=["montant"])
        ag._regler(e, ligne.montant, ligne.recap)
    else:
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
            changes, remplaces, verrou = [], 0, False
            suppose = set(Echeance.objects.filter(pk__in=loyers.values("pk"), paiements__notes__startswith=Bail.PAIEMENT_SUPPOSE)
                          .values_list("pk", flat=True))
            suppose |= set(loyers.filter(paiements__versement__notes__startswith=Bail.PAIEMENT_SUPPOSE).values_list("pk", flat=True))
            for e in loyers:
                nouveau, _ = bail.montants_du_mois(e.periode)
                if nouveau == e.loyer_hc and e.pk not in suppose:
                    continue
                motif = rapprochement._verrou([bien], annee)
                if motif:
                    bloque = verrou = True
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
                    if e.pk in suppose:
                        remplaces += 1
            if not loyers.exists():
                print(f"    Pontcharra {nom} {annee} : aucun loyer dans l'appli (le récap les préremplit d'après le bail).")
            elif not changes and not verrou:
                print(f"    Pontcharra {nom} {annee} : loyers déjà au bon montant ({bail.loyer_au(date(annee, 12, 1))} € HC en décembre).")
            if changes:
                texte = ", ".join(f"{d:%m}{'' if d == f else f'–{f:%m}'}/{annee} : {a} → {n} €" for d, f, a, n in changes)
                print(f"    Pontcharra {nom} : loyer HC corrigé ({texte})"
                      + (f", {remplaces} « Supposé réglé » remplacé(s) par « Encaissé par l'agence »." if remplaces else "."))
    if bloque:
        raise SystemExit(1)


_maj_loyers_pontcharra()
