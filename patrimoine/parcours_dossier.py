"""Parcours de clôture d'un dossier (Ma comptabilité › Mes dossiers › un dossier) : les étapes de l'année dans l'ordre,
chacune avec son état et le lien vers l'écran qui la traite.

1. Revue des recettes · 2. Revue des dépenses · 3. Factures non parvenues (LMNP, sociétés) · 4. Immobilisations et
amortissements (LMNP, sociétés) · 5. Trésorerie et soldes · 6. Comptes courants d'associés (SCI, sociétés) ou
compte de l'exploitant (LMNP) ;
puis 7. Clôture · 8. Plaquette et envoi des comptes (LMNP, sociétés) · 9. Juridique (SCI, sociétés).

L'état calculé vient de la checklist de clôture (cloture.etapes) : factures à classer, relevé, soldes, attestations,
acomptes d'immobilisation… Les revues (recettes, dépenses, FNP, comptes courants,
compte de l'exploitant) n'ont rien de calculable : elles
passent au vert quand on les valide (« Valider l'étape »), trace gardée dans ControleIgnore (code CODE_VALIDEE),
réversible. Un point bloquant (rouge) empêche de valider."""

from django.urls import reverse
from django.utils import timezone

from . import cloture, dossiers, fnp
from .models import ClotureExercice, ClotureSaisie, ControleIgnore

CODE_VALIDEE = "etape_validee"
A_VALIDER = ("recettes", "depenses", "fnp", "comptes_courants", "exploitant")
ORDRE_ETATS = {"ko": 0, "todo": 1, "ok": 2, "na": 2}


def _fr(montant):
    return cloture._fr(montant)


def cle(dossier, annee, etape):
    return f"{dossier['code']}:{annee}:{etape}"[:60]


def validees(dossier, annee):
    """{code de l'étape: date de validation} pour ce dossier et cette année."""
    prefixe = f"{dossier['code']}:{annee}:"
    return {c[len(prefixe):]: le for c, le in ControleIgnore.objects.filter(code=CODE_VALIDEE, cle__startswith=prefixe)
            .values_list("cle", "cree_le")}


def valider(dossier, annee, etape, titre=""):
    ControleIgnore.objects.get_or_create(code=CODE_VALIDEE, cle=cle(dossier, annee, etape),
                                         defaults={"libelle": f"{dossier['titre']} {annee} · {titre or etape}"[:200]})


def devalider(dossier, annee, etape):
    ControleIgnore.objects.filter(code=CODE_VALIDEE, cle=cle(dossier, annee, etape)).delete()


def _point(x, etat=None):
    """Sous-point d'une étape, tiré de la checklist de clôture."""
    return {"texte": x["texte"], "url": x["url"], "etat": etat or x["etat"], "bloquant": x["bloquant"]}


def _pire(points):
    return min((p["etat"] for p in points), key=lambda e: ORDRE_ETATS.get(e, 1), default="ok")


def a_des_associes(dossier):
    return (dossier["formulaire"] in ("2072", "societe") and dossier["proprietaire"] is not None
            and dossier["proprietaire"].tient_comptes_courants)


def juridique_concerne(dossier):
    from .juridique import societes

    return any(d["code"] == dossier["code"] for d in societes())


def alertes_recettes(dossier, annee, aujourdhui=None, limite=8):
    """Ce qui manque dans les recettes de l'année, montré avant de valider la revue (on peut valider quand même) :
    [{texte, url}]. Mois d'un bail en cours sans loyer, puis loyers échus pas soldés (hors « Non recouvrable »)."""
    from datetime import date

    from django.db.models import Q

    from .models import Bail, Echeance

    aujourdhui = aujourdhui or timezone.localdate()
    debut, fin = date(annee, 1, 1), min(date(annee, 12, 31), aujourdhui)
    if fin < debut:
        return []
    ids = list(dossiers.biens(dossier, annee).values_list("pk", flat=True))
    baux = (Bail.objects.filter(lot__bien_id__in=ids, date_debut__lte=fin).filter(Q(date_fin__isnull=True) | Q(date_fin__gte=debut))
            .select_related("lot__bien").prefetch_related("locataires").order_by("lot__bien__nom", "date_debut"))
    existants = set(Echeance.objects.filter(bail__in=baux, nature=Echeance.Nature.LOYER, periode__year=annee)
                    .values_list("bail_id", "periode"))
    mois_fr = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    res = []
    for b in baux:
        dernier = min(b.date_fin or fin, fin)
        manquants = [m for m in range(max(b.date_debut, debut).month, dernier.month + 1)
                     if (b.pk, date(annee, m, 1)) not in existants]
        if manquants:
            qui = ", ".join(str(l) for l in b.locataires.all()) or "sans locataire"
            res.append({"texte": f"{b.lot} ({qui}) : pas de loyer en {', '.join(mois_fr[m - 1] for m in manquants)}",
                        "url": reverse("admin:patrimoine_bail_change", args=[b.pk])})
    impayes = (Echeance.objects.filter(bail__lot__bien_id__in=ids, periode__year=annee, date_exigibilite__lt=aujourdhui,
                                       non_recouvrable_le__isnull=True)
               .exclude(statut=Echeance.Statut.PAYE).select_related("bail__lot").order_by("periode"))
    for e in impayes:
        reste = e.reste_du
        if reste > 0:
            res.append({"texte": f"{e.bail.lot} : loyer de {mois_fr[e.periode.month - 1]} pas soldé, reste {_fr(reste)}",
                        "url": reverse("admin:patrimoine_echeance_change", args=[e.pk])})
    if len(res) > limite:
        n = len(res) - limite
        res = res[:limite] + [{"texte": f"… et {n} autre{'s' if n > 1 else ''}", "url": ""}]
    return res


def etapes(dossier, annee, carte=None, banque=True, aujourdhui=None):
    """[{code, numero, titre, texte, etat (ok, todo, ko, vide), points, url, bouton, validable, validee_le, bloquant}].
    banque : l'utilisateur voit la banque (trésorerie, comptes courants) ; sinon ces étapes sont absentes."""
    aujourdhui = aujourdhui or timezone.localdate()
    carte = carte or dossiers.resume(dossier, annee)
    code = dossier["code"]
    cl = {x["code"]: x for x in cloture.etapes(dossier, annee, carte)}
    faites = validees(dossier, annee)
    revue_url = reverse("evolution_depenses") + f"?dossier={code}&debut={annee - 1}&fin={annee}"
    res = []

    def ajouter(c, titre, points, url, bouton, texte_ok):
        etat = _pire(points) if points else "ok"
        bloquant = any(p["bloquant"] for p in points)
        validable = c in A_VALIDER
        validee_le = faites.get(c)
        if validable:  # une revue : verte une fois validée, sauf point bloquant apparu depuis
            etat = "ko" if bloquant else ("ok" if validee_le else "todo")
        visibles = [p for p in points if p["etat"] not in ("ok", "na")]
        if etat == "ok":
            texte = f"Validée le {validee_le:%d/%m/%Y}." if validable and validee_le else texte_ok
        elif visibles:
            texte = " · ".join(p["texte"] for p in visibles)
        else:
            texte = texte_ok.strip()
            if validable:
                texte = (texte.rstrip(".") + ". " if texte else "") + "À valider une fois revue."
        res.append({"code": c, "numero": len(res) + 1, "titre": titre, "texte": texte, "etat": etat, "points": visibles,
                    "url": url, "bouton": bouton, "validable": validable, "validee_le": validee_le, "bloquant": bloquant})

    # 1. Recettes : loyers manquants ou impayés en alerte (on peut valider quand même, après confirmation)
    alertes = alertes_recettes(dossier, annee, aujourdhui)
    pts = [{"texte": a["texte"], "url": a["url"], "etat": "todo", "bloquant": False} for a in alertes]
    if not pts and "loyers" in cl:
        pts = [_point(cl["loyers"])]
    ajouter("recettes", "Revue des recettes", pts, revue_url, "Revue des comptes",
            cl["loyers"]["texte"] if "loyers" in cl else "Loyers, courte durée et autres recettes de l'année.")
    if alertes:
        res[-1]["confirmation"] = ("Attention, avant de valider les recettes " + str(annee) + " :\n- "
                                   + "\n- ".join(a["texte"] for a in alertes) + "\n\nValider quand même ?")
    # 2. Dépenses : factures classées, justificatifs, attestations d'emprunt, écarts avec l'année d'avant
    pts = [_point(cl[k]) for k in ("factures", "justificatifs", "emprunts") if k in cl]
    if "revue" in cl and cl["revue"]["etat"] != "ok":
        pts.append({**_point(cl["revue"]), "url": reverse("dossier_cloture", args=[code]) + f"?annee={annee}#revue",
                    "texte": f"Revue {annee}/{annee - 1} : {cl['revue']['texte'].lower()}"})
    ajouter("depenses", "Revue des dépenses", pts, revue_url, "Revue des comptes",
            "Factures classées, justificatifs joints, attestations d'emprunt reçues.")
    # 3. Factures non parvenues
    if fnp.concerne(dossier):
        x = cl.get("fnp")
        ajouter("fnp", "Factures non parvenues", [], x["url"] if x else "", "Factures non parvenues",
                x["texte"] if x else "")
    # 4. Immobilisations
    if dossiers.amortissable(dossier):
        x = cl.get("immos")
        ajouter("immos", "Immobilisations et amortissements", [_point(x)] if x else [],
                reverse("immobilisations", args=[code]) + f"?annee={annee}", "Immobilisations",
                x["texte"] if x else "Rien à vérifier.")
    # 5. Trésorerie
    if banque:
        pts = [_point(cl[k]) for k in ("banque", "soldes") if k in cl and cl[k]["etat"] != "na"]
        ajouter("tresorerie", "Trésorerie et soldes au 31/12", pts, reverse("releve_banque") + f"?dossier={code}&an={annee}", "Relevé de banque",
                "Relevé complet et soldes au 31/12 vérifiés." if pts else "Aucun compte bancaire suivi pour ce dossier.")
    # 6. Comptes courants d'associés
    if banque and a_des_associes(dossier):
        from .rapprochement import detail_comptes_courants

        comptes = detail_comptes_courants(dossier["proprietaire"], None, annee)
        if comptes:
            texte = " · ".join(f"{c['associe']} : {_fr(c['solde'])} au 31/12" for c in comptes) + "."
        else:
            texte = f"Aucun mouvement en compte courant en {annee}."
        ajouter("comptes_courants", "Comptes courants d'associés", [],
                reverse("comptes_courants", args=[dossier["proprietaire"].pk]) + f"?an={annee}", "Détail des comptes courants", texte)
    # 6 bis. Compte de l'exploitant (LMNP) : l'équivalent des comptes courants, son solde entre dans le bilan
    from . import compte_exploitant

    if compte_exploitant.concerne(dossier):
        t = compte_exploitant.tableau(dossier, annee)
        if t is None:
            texte = f"Ouverture au 31/12/{annee - 1} inconnue (année tenue par le comptable)."
        else:
            texte = (f"Ouverture {_fr(t['ouverture'])} · apports {_fr(t['apports'])} · prélèvements "
                     f"{_fr(t['prelevements'])} · solde {_fr(t['solde'])} au 31/12.")
        ajouter("exploitant", "Compte de l'exploitant", [],
                reverse("compte_exploitant", args=[code]) + f"?annee={annee}", "Compte de l'exploitant", texte)
    avant = list(res)
    # 7. Clôture
    cs = ClotureSaisie.active_de(code, annee)
    declaree = carte.get("declaree")
    pret = all(e["etat"] == "ok" for e in avant)
    if cs:
        etat, texte = "ok", f"Clôturé le {cs.cloturee_le:%d/%m/%Y} : saisie des biens bloquée, comptes bancaires verrouillés."
    elif declaree:
        etat, texte = "ok", "Déclaration cochée : la saisie est verrouillée."
    elif annee >= aujourdhui.year:
        etat, texte = "vide", "Possible à partir du 1er janvier, une fois les étapes au-dessus validées."
    elif pret:
        etat, texte = "todo", "Tout est validé : un seul geste bloque la saisie et verrouille les comptes. Réversible."
    else:
        reste = sum(1 for e in avant if e["etat"] != "ok")
        etat, texte = "vide", f"Encore {reste} étape{'s' if reste > 1 else ''} à valider au-dessus."
    res.append({"code": "cloture", "numero": len(res) + 1, "titre": f"Valider la clôture {annee}", "texte": texte, "etat": etat,
                "points": [], "url": reverse("dossier_cloture", args=[code]) + f"?annee={annee}", "bouton": "Clôture",
                "validable": False, "validee_le": None, "bloquant": False, "cloture": cs,
                "peut_cloturer": pret and not cs and not declaree and annee < aujourdhui.year
                and cloture.peut_cloturer(list(cl.values()), annee)})
    fini = bool(cs or declaree)
    ce = ClotureExercice.objects.filter(dossier=code, annee=annee).first()
    # 8. Plaquette et envoi des comptes
    if dossier["formulaire"] in ("2031", "societe"):
        if ce and ce.validee_le:
            etat, texte = "ok", f"Affectation validée le {ce.validee_le:%d/%m/%Y}. Plaquette PDF à envoyer (banque, associés, comptable)."
        else:
            etat = "todo" if fini else "vide"
            texte = "Bilan, compte de résultat et annexe en PDF, à télécharger et envoyer." + ("" if fini else " Après la clôture.")
        res.append({"code": "plaquette", "numero": len(res) + 1, "titre": "Plaquette et envoi des comptes", "texte": texte,
                    "etat": etat, "points": [], "url": reverse("plaquette", args=[code]) + f"?annee={annee}",
                    "bouton": "Plaquette des comptes", "validable": False, "validee_le": None, "bloquant": False})
    # 9. Juridique
    if juridique_concerne(dossier):
        from .juridique import est_sarl

        a_faire = []
        ag_ok = bool(ce and ce.date_ag and ce.date_ag <= aujourdhui)
        a_faire.append(f"Assemblée tenue le {ce.date_ag:%d/%m/%Y}" if ag_ok else
                       f"Assemblée d'approbation au plus tard le 30 juin {annee + 1} : rapport de gestion, convocation, PV")
        greffe_ok = True
        if est_sarl(dossier):
            greffe_ok = bool(ce and ce.depot_greffe_le)
            a_faire.append(f"comptes déposés au greffe le {ce.depot_greffe_le:%d/%m/%Y}" if greffe_ok
                           else "dépôt des comptes au greffe 1 mois après l'assemblée")
        etat = "ok" if ag_ok and greffe_ok else ("todo" if fini else "vide")
        res.append({"code": "juridique", "numero": len(res) + 1, "titre": "Juridique : assemblée et formalités",
                    "texte": " · ".join(a_faire) + ".", "etat": etat, "points": [],
                    "url": reverse("juridique") + f"?dossier={code}&annee={annee}", "bouton": "Juridique",
                    "validable": False, "validee_le": None, "bloquant": False})
    return res


def resume(etapes_):
    """(étapes faites, total) pour la tuile de Mes dossiers."""
    return sum(1 for e in etapes_ if e["etat"] == "ok"), len(etapes_)


