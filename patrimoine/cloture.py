"""Clôture de l'année d'un dossier de Ma comptabilité (onglet « Clôture ») : la checklist dans l'ordre, la revue des
montants par rapport à l'année d'avant, « Trouver l'écart » de solde et le bouton unique « Clôturer l'exercice ».

Une étape « bloquante » empêche de clôturer ; une étape « à vérifier » se regarde mais ne bloque pas."""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import compta, dossiers, soldes
from .models import ClotureSaisie, ControleIgnore, LigneReleve, SaisieBloquee

ZERO = Decimal(0)
CODE_REVUE = "revue_annuelle"
# revue : une dépense habituelle absente (au moins SEUIL_ABSENTE l'an dernier), ou une hausse d'au moins HAUSSE_PCT % et
# HAUSSE_MIN € sur une nature et un bien
SEUIL_ABSENTE, HAUSSE_PCT, HAUSSE_MIN = Decimal(100), Decimal(50), Decimal(500)


def _fr(montant):
    return f"{montant:,.2f} €".replace(",", " ").replace(".", ",")


def premier_ecart(compte, annee):
    """« Trouver l'écart » : le premier relevé importé de l'année dont le solde lu diffère du solde calculé par l'appli
    (solde au 1/1 + lignes jusqu'à la fin du relevé). (date de fin, écart, nom du fichier) ou None."""
    c = soldes.controle(compte, annee)
    if c.initial is None:
        return None
    debut = date(annee, 1, 1)
    for imp in compte.imports.filter(date_fin__year=annee).exclude(solde_fin=None).order_by("date_fin", "pk"):
        calcule = c.initial + soldes._somme(soldes._lignes(compte, debut, imp.date_fin))
        if calcule != imp.solde_fin:
            return imp.date_fin, imp.solde_fin - calcule, imp.fichier
    return None


def revue(dossier, annee):
    """Écarts marquants de l'année par rapport à l'année d'avant, nature par nature et bien par bien :
    [{cle, texte, url}] sans ceux marqués « C'est normal »."""
    from . import synthese_depenses as sd

    biens = list(dossiers.biens(dossier, annee))
    if not biens:
        return []
    tableau = sd.synthese([annee - 1, annee], biens)
    vus = set(ControleIgnore.objects.filter(code=CODE_REVUE).values_list("cle", flat=True))
    url = reverse("evolution_depenses") + f"?dossier={dossier['code']}"
    res = []
    for ligne in tableau["lignes"]:
        for d in ligne["detail"]:
            avant, apres = d["valeurs"][0], d["valeurs"][1]
            if avant is None or apres is None:  # bien acheté dans l'année : pas d'année d'avant à comparer
                continue
            cle = f"{dossier['code']}:{annee}:{ligne['code']}:{d['bien'].pk}"
            if cle in vus:
                continue
            if avant >= SEUIL_ABSENTE and apres == 0:
                texte = f"{ligne['libelle']} · {d['bien'].nom} : rien en {annee}, {_fr(avant)} en {annee - 1}. Oubli, ou payé ailleurs ?"
            elif avant > 0 and apres - avant >= HAUSSE_MIN and (apres - avant) * 100 / avant >= HAUSSE_PCT:
                texte = (f"{ligne['libelle']} · {d['bien'].nom} : {_fr(apres)} en {annee} contre {_fr(avant)} en {annee - 1} "
                         f"(+{(apres - avant) * 100 / avant:.0f} %). Entretien, ou amélioration à amortir ?")
            else:
                continue
            res.append({"cle": cle, "texte": texte, "url": url})
    return res


def _comptes_par_dossier():
    from .views.banque import comptes_par_dossier

    liste = dossiers.tous()
    biens_par_dossier = {}
    for d in liste:
        qs = dossiers.biens(d)
        biens_par_dossier[d["code"]] = set(qs.values_list("pk", flat=True))
        d["proprietaires_biens"] = set(qs.values_list("proprietaire_id", flat=True))
    return comptes_par_dossier(liste, biens_par_dossier)


def lignes_a_classer(dossier, annee):
    """Lignes du relevé de l'année pas encore classées, compte par compte (comptes du dossier) :
    [{compte, nb, url}] ; url = relevé du compte filtré sur l'année (onglets À vérifier / Sûres / Non reconnues)."""
    res = []
    for c in soldes.comptes_du_dossier(dossier):
        n = c.lignes.filter(date__year=annee, statut=LigneReleve.Statut.A_TRAITER).count()
        if n:
            res.append({"compte": c, "nb": n, "url": reverse("releve_banque") + f"?compte={c.pk}&an={annee}"})
    return res


def etapes(dossier, annee, carte=None):
    """Checklist de clôture : [{code, titre, etat (ok, todo, ko, na), texte, url, bloquant}]."""
    carte = carte or dossiers.resume(dossier, annee)
    e = {x["libelle"]: x for x in carte["etapes"]}
    res = []

    def ajouter(code, titre, etat, texte, url="", bloquant=False):
        res.append({"code": code, "titre": titre, "etat": etat, "texte": texte, "url": url, "bloquant": bloquant and etat == "ko"})

    # comptes du dossier qui ont quelque chose cette année-là (un compte ouvert plus tard ne compte pas)
    comptes = [c for c in soldes.comptes_du_dossier(dossier) if soldes._a_des_donnees(c, annee) or soldes.mouvements_saisis(c, annee)]
    controles = {c.pk: soldes.controle(c, annee) for c in comptes}
    # 1. Banque complète jusqu'au 31/12
    if not comptes:
        ajouter("banque", f"Banque complète jusqu'au 31/12/{annee}", "na", "Aucun compte bancaire suivi pour ce dossier.")
    else:
        manques = []
        a_classer = {x["compte"].pk: x for x in lignes_a_classer(dossier, annee)}
        for c in comptes:
            ctl = controles[c.pk]
            x = a_classer.get(c.pk)
            if x:
                manques.append((f"{c.nom} : {x['nb']} ligne{'s' if x['nb'] > 1 else ''} à classer", x["url"]))
            elif c.mode == c.Mode.RELEVE and not ctl.verrouille and (ctl.point is None or ctl.point < date(annee, 12, 1)):
                manques.append((f"{c.nom} : relevé de décembre pas encore importé",
                                reverse("releve_banque") + f"?compte={c.pk}&an={annee}"))
        if manques:
            ajouter("banque", f"Banque complète jusqu'au 31/12/{annee}", "ko", " · ".join(t for t, _ in manques), manques[0][1], True)
        else:
            ajouter("banque", f"Banque complète jusqu'au 31/12/{annee}", "ok",
                    ", ".join(c.nom for c in comptes) + " : tout est rapproché.")
    # 2. Solde au 31/12 = solde de la banque (avec « Trouver l'écart »)
    if comptes:
        faux = []
        for c in comptes:
            ctl = controles[c.pk]
            if ctl.verrouille or ctl.etat[0] == "ok":
                continue
            texte = f"{c.nom} : {ctl.etat[1].lower() if ctl.etat[0] == 'todo' else ctl.etat[1]}"
            p = premier_ecart(c, annee) if ctl.etat[0] == "ko" else None
            if p:
                texte += f", apparu sur le relevé qui finit le {p[0]:%d/%m/%Y} (écart {_fr(p[1])})"
            faux.append((texte, reverse("controle_solde", args=[c.pk, annee])))
        if faux:
            ajouter("soldes", "Solde au 31/12 = solde de la banque", "ko", " · ".join(t for t, _ in faux), faux[0][1], True)
        else:
            ajouter("soldes", "Solde au 31/12 = solde de la banque", "ok", "Soldes vérifiés.")
    # 3. Loyers (à regarder, ne bloque pas : un impayé reste un impayé)
    loyers = e.get("Loyers")
    if loyers:
        ajouter("loyers", "Loyers de l'année", "ok" if loyers["etat"] == "ok" else "todo", loyers["texte"], loyers["url"])
    # 4. Factures déposées à classer
    f = e.get("Factures")
    if f:
        ajouter("factures", "Factures de l'année classées", "ok" if f["etat"] == "ok" else "ko", f["texte"], f["url"], True)
    # 4 bis. Factures non parvenues (LMNP, sociétés) : rappel, ne bloque pas
    from . import fnp

    if fnp.concerne(dossier):
        liste = fnp.actives(dossier, annee)
        url = reverse("factures_non_parvenues", args=[dossier["code"]]) + f"?annee={annee}"
        if liste:
            texte = f"{len(liste)} saisie{'s' if len(liste) > 1 else ''}, {_fr(sum((f.montant for f in liste), ZERO))} en dettes au 31/12."
        else:
            texte = f"Aucune saisie. Une facture de {annee} pas encore reçue (comptable, eau, ménage…) ? Ajoutez-la ici."
        ajouter("fnp", "Factures non parvenues", "ok", texte, url)
    # 5. Justificatifs
    ids = set(dossiers.biens(dossier, annee).values_list("pk", flat=True))
    sans = [l for l in dossiers.sorties_sans_justificatif() if l.date.year == annee and l.piece.bien_id in ids]
    if sans or comptes:
        ajouter("justificatifs", "Justificatifs des dépenses", "todo" if sans else "ok",
                f"{len(sans)} sortie{'s' if len(sans) > 1 else ''} sans facture jointe" if sans else "Toutes les sorties ont leur facture.",
                reverse("dossier_a_traiter", args=[dossier["code"]]) + "#justificatifs" if sans else "")
    # 6. Emprunts
    emprunts = e.get("Emprunts")
    if emprunts:
        ajouter("emprunts", "Emprunts : attestations de l'année", "ko" if emprunts["etat"] == "ko" else "ok",
                emprunts["texte"], emprunts["url"], True)
    # 7. Immobilisations (LMNP, sociétés)
    if dossiers.amortissable(dossier):
        from . import immos_en_cours

        amort = e.get("Amortissements")
        a_decider = immos_en_cours.a_decider(dossier, annee)
        url = reverse("immobilisations", args=[dossier["code"]]) + f"?annee={annee}"
        if a_decider:
            ajouter("immos", "Immobilisations et amortissements", "ko",
                    f"{len(a_decider)} acompte{'s' if len(a_decider) > 1 else ''} (238) encore en cours au 31/12 : créer l'immo ou garder en cours",
                    reverse("immos_en_cours", args=[dossier["code"]]), True)
        elif amort and amort["etat"] == "todo":
            ajouter("immos", "Immobilisations et amortissements", "todo", amort["texte"], url)
        else:
            ajouter("immos", "Immobilisations et amortissements", "ok", amort["texte"] if amort else "Rien à vérifier.", url)
    # 8. Revue des montants
    points = revue(dossier, annee)
    ajouter("revue", f"Revue des montants par rapport à {annee - 1}", "todo" if points else "ok",
            f"{len(points)} point{'s' if len(points) > 1 else ''} à regarder" if points else "Rien d'inhabituel.", "#revue")
    return res


def peut_cloturer(etapes_, annee):
    return annee < timezone.localdate().year and not any(x["bloquant"] for x in etapes_)


def _dossiers_du_compte(compte, par_dossier):
    return [code for code, comptes in par_dossier.items() if any(c.pk == compte.pk for c in comptes)]


@transaction.atomic
def cloturer(dossier, annee):
    """Un seul geste : bloque la saisie des biens du dossier pour l'année et verrouille ses comptes bancaires
    (un compte partagé : seulement quand tous ses dossiers sont clôturés). Renvoie la clôture."""
    existante = ClotureSaisie.active_de(dossier["code"], annee)
    if existante:
        return existante
    cl = ClotureSaisie.objects.create(dossier=dossier["code"], annee=annee)
    deja = SaisieBloquee.bloquees(annee)
    for bien in dossiers.biens(dossier, annee):
        if bien.pk not in deja:
            SaisieBloquee.objects.create(bien=bien, annee=annee, cloture=cl)
    par_dossier = _comptes_par_dossier()
    clotures = set(ClotureSaisie.objects.filter(annee=annee, active=True).values_list("dossier", flat=True))
    for compte in par_dossier.get(dossier["code"], []):
        if not set(_dossiers_du_compte(compte, par_dossier)) <= clotures:
            continue  # compte partagé avec un dossier pas encore clôturé
        ctl = soldes.controle(compte, annee)
        if not ctl.verrouille:
            soldes.verrouiller(compte, annee)
            cl.comptes.add(compte)
    # un compte partagé dont l'autre dossier était déjà clôturé : verrouillé maintenant, au nom de cette clôture
    return cl


@transaction.atomic
def rouvrir(dossier, annee):
    """Retire ce que la clôture a posé (blocages des biens, verrous des comptes) ; la ligne reste dans l'historique."""
    cl = ClotureSaisie.active_de(dossier["code"], annee)
    if cl is None:
        return None
    now = timezone.now()
    SaisieBloquee.objects.filter(cloture=cl, active=True).update(active=False, debloquee_le=now)
    for compte in cl.comptes.all():
        soldes.deverrouiller(compte, annee)
    # un compte partagé verrouillé par une autre clôture du même exercice : il redevient modifiable aussi, puisqu'un de
    # ses dossiers est rouvert
    par_dossier = _comptes_par_dossier()
    for autre in ClotureSaisie.objects.filter(annee=annee, active=True).exclude(pk=cl.pk):
        for compte in autre.comptes.all():
            if dossier["code"] in _dossiers_du_compte(compte, par_dossier):
                soldes.deverrouiller(compte, annee)
                autre.comptes.remove(compte)
    cl.active, cl.rouverte_le = False, now
    cl.save(update_fields=["active", "rouverte_le"])
    return cl


def mois_du_dossier(comptes, annee, aujourdhui=None):
    """Frise des 12 mois d'une carte : pour chaque mois, « ok » (banque rapprochée), « todo » (lignes à classer),
    « ko » (premier écart de solde ce mois-là), « vide » (mois à venir ou sans ligne)."""
    aujourdhui = aujourdhui or timezone.localdate()
    a_classer, avec_lignes, ecarts = set(), set(), set()
    for c in comptes:
        for d, statut in c.lignes.filter(date__year=annee).values_list("date", "statut"):
            avec_lignes.add(d.month)
            if statut == LigneReleve.Statut.A_TRAITER:
                a_classer.add(d.month)
        p = premier_ecart(c, annee)
        if p:
            ecarts.add(p[0].month)
    res = []
    for m in range(1, 13):
        futur = date(annee, m, 1) > aujourdhui
        etat = ("ko" if m in ecarts else "todo" if m in a_classer else "vide" if futur or m not in avec_lignes else "ok")
        res.append({"mois": "JFMAMJJASOND"[m - 1], "etat": etat, "nom": compta.MOIS[m - 1]})
    return res
