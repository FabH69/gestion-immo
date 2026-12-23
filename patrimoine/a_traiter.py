"""Ma comptabilité › À traiter : tout ce qui attend un geste, banque et factures mélangées, au même endroit.

Rangé par effort croissant : facture et paiement trouvés ensemble, lignes sûres, à vérifier, non reconnues, sorties sans
justificatif, factures déposées pas encore classées. En haut, les lignes validées toutes seules après la synchro
(option du compte), chacune annulable. Filtre par dossier (?dossier=code)."""
from datetime import timedelta

from django.utils import timezone

from . import compta, dossiers, rapprochement
from .models import CompteBancaire, LigneReleve

JOURS_AUTO = 7  # lignes validées toutes seules affichées en haut : celles des 7 derniers jours


def _comptes_par_dossier(liste):
    from .views.banque import comptes_par_dossier

    biens_par_dossier = {}
    for d in liste:
        qs = dossiers.biens(d)
        biens_par_dossier[d["code"]] = set(qs.values_list("pk", flat=True))
        d["proprietaires_biens"] = set(qs.values_list("proprietaire_id", flat=True))
    return comptes_par_dossier(liste, biens_par_dossier), biens_par_dossier


def contenu(dossier_code=None, banque=True, factures=True):
    """Données de la page. banque / factures : droits de voir le relevé (module loyers) et les factures (module compta)."""
    liste = dossiers.tous()
    par_dossier, biens_par_dossier = _comptes_par_dossier(liste)
    choisi = next((d for d in liste if d["code"] == dossier_code), None)
    comptes = list(CompteBancaire.objects.filter(actif=True).select_related("proprietaire").order_by("proprietaire__nom", "nom"))
    if choisi:
        ids = {c.pk for c in par_dossier.get(choisi["code"], [])}
        comptes = [c for c in comptes if c.pk in ids]
    res = {"jumelees": [], "sures": [], "a_verifier": [], "aucune": [], "justificatifs": [], "auto": [], "comptes": [],
           "factures": [], "nb_factures": 0, "nb_recues": 0, "dossier": choisi, "loyers": []}
    if banque:
        from . import tresorerie

        from django.urls import reverse

        from .controles import _url_ligne_releve

        releve = reverse("releve_banque")
        depuis = timezone.now() - timedelta(days=JOURS_AUTO)
        for compte in comptes:
            lignes = list(compte.lignes.filter(statut=LigneReleve.Statut.A_TRAITER).order_by("-date", "-pk"))
            ctx = rapprochement.Contexte(compte) if lignes else None
            for l in lignes:
                l.prop = rapprochement.proposer(l, ctx)
                onglet = {rapprochement.SURE: "sures", rapprochement.AUCUNE: "aucune"}.get(l.prop.certitude, "a_verifier")
                l.url = f"{releve}?compte={compte.pk}&an={l.date.year}&onglet={onglet}#ligne-{l.pk}"
                if l.prop.nature == "facture" and l.prop.piece is not None:
                    res["jumelees"].append(l)
                elif l.prop.certitude == rapprochement.SURE and l.prop.validable:
                    res["sures"].append(l)
                elif l.prop.certitude == rapprochement.AUCUNE:
                    res["aucune"].append(l)
                else:
                    res["a_verifier"].append(l)
            compte.nb_a_traiter = len(lignes)
            compte.solde = tresorerie.solde_actuel(compte)
            res["comptes"].append(compte)
            res["auto"] += list(compte.lignes.filter(validee_auto__gte=depuis).select_related("compte").order_by("-date", "-pk"))
        ids_comptes = {c.pk for c in comptes}
        biens = biens_par_dossier.get(choisi["code"]) if choisi else None
        from .banque_tresorerie import loyers_pas_vus

        res["loyers"] = loyers_pas_vus(comptes)
        res["justificatifs"] = [l for l in dossiers.sorties_sans_justificatif()
                                if l.compte_id in ids_comptes and (biens is None or l.piece.bien_id in biens)]
        for l in res["justificatifs"] + res["auto"]:
            l.url = _url_ligne_releve(l)
    if factures:
        qs = compta.a_codifier().select_related("bien").order_by("-pk")
        if choisi:
            qs = qs.filter(bien_id__in=biens_par_dossier.get(choisi["code"], set()))
        res["nb_factures"] = qs.count()
        res["factures"] = list(qs[:10])
        from .models import FactureRecue

        recues = FactureRecue.objects.filter(etat=FactureRecue.Etat.A_RANGER)
        if choisi:
            recues = recues.filter(connexion__proprietaire_id__in=choisi.get("proprietaires_biens", set()))
        res["nb_recues"] = recues.count()
    res["sures_jumelees"] = [l for l in res["jumelees"] if l.prop.certitude == rapprochement.SURE and l.prop.validable]
    res["total_tous"] = nombre(banque, factures)
    res["total"] = (len(res["jumelees"]) + len(res["sures"]) + len(res["a_verifier"]) + len(res["aucune"])
                    + len(res["justificatifs"]) + res["nb_factures"] + res["nb_recues"] + len(res["loyers"]))
    # pastilles des filtres : un compte partagé entre deux dossiers compte ses lignes dans les deux
    nombres = _nombres(liste, par_dossier, biens_par_dossier, banque, factures)
    res["filtres"] = [{"code": d["code"], "titre": d["titre"], "n": nombres[d["code"]],
                       "actif": choisi is not None and d["code"] == choisi["code"]} for d in liste]
    # hors de tout dossier : le bien de la facture n'a pas de régime qui le range dans un dossier (Réglages fiscaux)
    tous_biens = set().union(*biens_par_dossier.values()) if biens_par_dossier else set()
    res["nb_hors_dossier"] = compta.a_codifier().exclude(bien_id__in=tous_biens).count() if factures and not choisi else 0
    return res


def _nombres(liste, par_dossier, biens_par_dossier, banque, factures):
    res = {}
    for d in liste:
        n_lignes = sum(getattr(c, "a_traiter", 0) for c in par_dossier.get(d["code"], [])) if banque else 0
        n_fact = compta.a_codifier().filter(bien_id__in=biens_par_dossier.get(d["code"], set())).count() if factures else 0
        res[d["code"]] = n_lignes + n_fact
    return res


def nombres_par_dossier(banque=True, factures=True):
    """Tuiles de Mes dossiers : {code du dossier: lignes de relevé de ses comptes + factures de ses biens à classer}.
    Un compte partagé entre deux dossiers compte ses lignes dans les deux."""
    liste = dossiers.tous()
    par_dossier, biens_par_dossier = _comptes_par_dossier(liste)
    return _nombres(liste, par_dossier, biens_par_dossier, banque, factures)


def nombre(banque=True, factures=True):
    """Pastille du menu : lignes de relevé à classer (comptes actifs) + factures déposées à classer."""
    n = LigneReleve.objects.filter(statut=LigneReleve.Statut.A_TRAITER, compte__actif=True).count() if banque else 0
    if factures:
        from . import plateforme_agreee

        n += compta.a_codifier().count() + plateforme_agreee.nombre_a_ranger()
    return n
