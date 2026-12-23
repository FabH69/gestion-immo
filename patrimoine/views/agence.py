"""Récap annuel d'une agence de gestion : loyers encaissés, charges et honoraires, acomptes, solde."""
from datetime import date

from django.contrib import admin, messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .. import agence as ag
from .. import droits
from ..models import AgenceGestion, ChargeRecapAgence, Proprietaire, RecapAgence
from ..models.loyers import Echeance

LIGNES_VIDES = 4


def _date(texte):
    try:
        return date.fromisoformat((texte or "").strip())
    except ValueError:
        return None


def _charges_postees(request, biens):
    """[ChargeRecapAgence] non enregistrées, lues dans le formulaire (lignes sans montant ignorées)."""
    par_pk = {str(b.pk): b for b in biens}
    charges = []
    for i in range(int(request.POST.get("nb_charges") or 0)):
        m = ag.montant(request.POST.get(f"charge-{i}-montant"))
        bien = par_pk.get(request.POST.get(f"charge-{i}-bien")) or (biens[0] if len(biens) == 1 else None)
        if not m or bien is None:
            continue
        nature = request.POST.get(f"charge-{i}-nature")
        if nature not in ChargeRecapAgence.Nature.values:
            nature = ChargeRecapAgence.Nature.CHARGE
        code = request.POST.get(f"charge-{i}-code", "")
        if code not in dict(ag.codes_possibles(bien)):
            code = ""
        charges.append(ChargeRecapAgence(bien=bien, nature=nature, libelle=request.POST.get(f"charge-{i}-libelle", "").strip()[:200],
                                         montant=m, code=code))
    return charges


COLONNES = (("hc", "loyer"), ("ch", "charges"), ("rappel", "rappel"), ("tom", "tom"), ("regul", "regul"))


def _saisie(request, nom):
    """Montant saisi pour un loyer : le détail du compte rendu (loyer HC, charges, rappel, TOM, régularisation) ou, à
    défaut, un total seul (nom du champ sans suffixe). None si rien n'est saisi."""
    valeurs = {attr: ag.montant(request.POST.get(f"{nom}-{suffixe}")) for suffixe, attr in COLONNES}
    if any(v is not None for v in valeurs.values()):
        return ag.Detail(**valeurs)
    return ag.montant(request.POST.get(nom))


def recap_agence(request, agence, proprietaire, annee):
    agence = get_object_or_404(AgenceGestion, pk=agence)
    proprietaire = get_object_or_404(Proprietaire, pk=proprietaire)
    recap = RecapAgence.objects.filter(agence=agence, proprietaire=proprietaire, annee=annee).first() or \
        RecapAgence(agence=agence, proprietaire=proprietaire, annee=annee)
    biens = ag.biens_du_recap(agence, proprietaire)
    peut_modifier = droits.niveau(request.user, "loyers") == droits.MODIFICATION
    if request.method == "POST" and peut_modifier:
        echeances = ag.echeances_du_recap(agence, proprietaire, annee)
        encaisses = {}
        for e in echeances:
            m = _saisie(request, f"loyer-{e.pk}")
            if m is not None:
                encaisses[e.pk] = m
        nouveaux = {}
        for bail, mois in ag.loyers_manquants(agence, proprietaire, annee):
            m = _saisie(request, ag.cle_manquant(bail, mois))
            if m is not None:
                nouveaux[ag.cle_manquant(bail, mois)] = m
        recap.acomptes = ag.montant(request.POST.get("acomptes"))
        recap.solde_annonce = ag.montant(request.POST.get("solde_annonce"))
        recap.date_solde = _date(request.POST.get("date_solde"))
        recap.notes = request.POST.get("notes", "")
        if request.FILES.get("fichier"):
            recap.fichier = request.FILES["fichier"]
        try:
            remplacer = [e.pk for e in echeances if request.POST.get(f"remplacer-{e.pk}")]
            b = ag.appliquer(recap, encaisses, _charges_postees(request, biens), remplacer, nouveaux)
        except ag.RecapRefuse as e:
            # année verrouillée : les loyers et les charges ne bougent pas, mais les acomptes, le solde et sa date
            # (virement de régularisation reçu l'année suivante, à reconnaître sur le relevé) restent enregistrables
            recap.save()
            messages.warning(request, f"Loyers et charges non appliqués : {e}. Les acomptes, le solde annoncé et la date du "
                                      f"virement de régularisation sont enregistrés : le virement sera reconnu sur le relevé.")
            return redirect(request.path)
        messages.success(request, f"Récap {annee} appliqué : loyers bruts {_e(b.loyers)}, charges {_e(b.charges)}, "
                                  f"honoraires {_e(b.honoraires)}. Ils sont repris dans les déclarations {annee}.")
        if b.non_encaisses:
            detail = ", ".join(f"{e.bail.lot} {e.periode:%m/%Y} ({_e(m)})" for e, m in b.non_encaisses)
            messages.warning(request, f"{len(b.non_encaisses)} loyer(s) non encaissé(s) par l'agence, repassé(s) en impayé : {detail}.")
        if b.ecart_solde:
            messages.warning(request, f"Écart de {_e(b.ecart_solde)} entre le solde annoncé par l'agence ({_e(b.solde_annonce)}) "
                                      f"et le solde calculé ({_e(b.solde_calcule)}).")
        if b.ecart_acomptes:
            messages.warning(request, f"Écart de {_e(b.ecart_acomptes)} entre les acomptes du récap ({_e(b.acomptes)}) et ceux "
                                      f"reçus sur le relevé de banque ({_e(b.acomptes_releve)}).")
        return redirect(request.path)

    echeances = ag.echeances_du_recap(agence, proprietaire, annee)
    b = ag.bilan(recap) if recap.pk else ag.bilan(recap, charges=[])
    manquants = ag.loyers_manquants(agence, proprietaire, annee)
    historiques = ag.historiques_du_recap(manquants)
    par_bail = {}
    for e in echeances:
        valeur = ag.valeur_initiale(e)
        du = e.total - (e.remise or 0)
        autres = [(v, part, len(ag.baux_regles(v, agence))) for v, part in ag.autres_paiements(e)]
        par_bail.setdefault(e.bail, []).append({
            "e": e, "nom": f"loyer-{e.pk}", "du": du, "valeur": valeur, "d": ag.detail_initial(e), "du_hc": ag.loyer_de_base(e), "manque": du - valeur if valeur < du else 0,
            "impaye": e.statut != Echeance.Statut.PAYE, "autres": autres,
            "acompte_probable": any(ag.est_acompte_probable(v, agence) for v, _, _ in autres)})
    for bail, mois in manquants:  # mois sans loyer dans l'appli : préremplis d'après le bail, créés à l'enregistrement
        e = ag.loyer_virtuel(bail, mois)
        par_bail.setdefault(bail, []).append({"e": e, "nom": ag.cle_manquant(bail, mois), "du": e.total, "valeur": e.total,
                                              "d": ag.detail_initial(e), "du_hc": e.loyer_hc,
                                              "manque": 0, "nouveau": True, "autres": [],
                                              "historique": historiques.get((bail.lot_id, mois))})
    for lignes in par_bail.values():
        for l in lignes:
            d = l["d"]
            l["colonnes"] = [("hc", d.loyer), ("ch", d.charges), ("rappel", d.rappel), ("tom", d.tom), ("regul", d.regul)]
    groupes = []
    for bail in sorted(par_bail, key=lambda b: (b.lot.bien.nom, b.lot.designation, b.date_debut, b.pk)):
        lignes = sorted(par_bail[bail], key=lambda l: (l["e"].periode, l["e"].nature))
        groupes.append({"bail": bail, "noms": ", ".join(str(l) for l in bail.locataires.all()) or "–", "lignes": lignes})
    charges = [{"c": c, "codes": ag.codes_possibles(c.bien)} for c in (recap.charges.select_related("bien") if recap.pk else [])]
    defaut = biens[0] if biens else None
    vides = [{"c": ChargeRecapAgence(bien=defaut, nature=ChargeRecapAgence.Nature.HONORAIRES if not charges and i == 0
                                     else ChargeRecapAgence.Nature.CHARGE, montant=None,
                                     code=code_defaut(defaut, i == 0 and not charges)),
              "codes": ag.codes_possibles(defaut) if defaut else []} for i in range(LIGNES_VIDES)]
    contexte = {**admin.site.each_context(request), "title": f"Récap {annee} de l'agence {agence} – {proprietaire}",
                "agence": agence, "proprietaire": proprietaire, "annee": annee, "recap": recap, "biens": biens,
                "groupes": groupes, "manquants": manquants, "lignes_acomptes": ag.lignes_acomptes(agence, proprietaire, annee),
                "nb_autres": sum(1 for g in groupes for l in g["lignes"] if l["autres"]), "charges": charges + vides, "nb_charges": len(charges) + LIGNES_VIDES, "bilan": b, "pistes": ag.pistes_ecart(recap, b) if recap.pk else [],
                "natures": ChargeRecapAgence.Nature.choices, "peut_modifier": peut_modifier,
                "precedent": reverse("recap_agence", args=[agence.pk, proprietaire.pk, annee - 1]),
                "suivant": reverse("recap_agence", args=[agence.pk, proprietaire.pk, annee + 1]),
                "releve": reverse("releve_banque"), "colonnes": [c for c, _ in COLONNES]}
    return render(request, "patrimoine/recap_agence.html", contexte)


def code_defaut(bien, honoraires):
    if bien is None:
        return ""
    return ag.code_par_defaut(bien, ChargeRecapAgence.Nature.HONORAIRES if honoraires else ChargeRecapAgence.Nature.CHARGE)


def _e(m):
    return f"{m:,.2f} €".replace(",", " ").replace(".", ",")

