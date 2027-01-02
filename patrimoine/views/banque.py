"""Les deux façons d'encaisser : « Encaisser le mois » (saisie) et « Relevé de banque » (import et rapprochement)."""
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote, urlencode

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .. import droits, immos_en_cours, rapprochement, soldes, tresorerie
from ..models import (CompteBancaire, ControleIgnore, Echeance, ExerciceBancaire, LigneReleve, MouvementHorsGestion, Paiement, PieceComptable, Proprietaire,
                      RegleRapprochement, Versement, normaliser)
from ..releves import ReleveIllisible
from .synchro_banque import contexte_releve

NOMS_MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def _mois(texte, defaut):
    try:
        a, m = map(int, (texte or "").split("-"))
        return date(a, m, 1)
    except ValueError:
        return defaut


def _decaler(mois, n):
    m = mois.month - 1 + n
    return date(mois.year + m // 12, m % 12 + 1, 1)


def _mode_habituel(bail):
    dernier = bail.versements.filter(annule=False).exclude(mode__in=("caf", "agence", "depot")).order_by("-date", "-pk").first()
    return dernier.mode if dernier else "virement"


def _encaisser_recu(echeance, aujourdhui):
    """« ✓ Reçu » : le reste dû, daté du jour d'échéance (aujourd'hui si le loyer n'est pas encore échu)."""
    reste = echeance.reste_du
    if reste <= 0:
        return None
    jour = min(echeance.date_exigibilite, aujourdhui)
    v = Versement.objects.create(bail=echeance.bail, date=jour, montant=reste, mode=_mode_habituel(echeance.bail),
                                 notes=f"Reçu – loyer {echeance.periode:%m/%Y}")
    v.repartir([(echeance, reste)])
    return v


def encaisser_mois(request):
    """Mode saisie : un mois à l'écran, une ligne par loyer ; « ✓ Reçu » encaisse le reste dû en un clic."""
    from ..admin.loyers import url_encaisser

    aujourdhui = timezone.localdate()
    mois = _mois(request.GET.get("mois"), aujourdhui.replace(day=1))
    proprietaire = Proprietaire.objects.filter(pk=request.GET.get("proprietaire") or 0).first()
    peut_modifier = droits.niveau(request.user, "loyers") == droits.MODIFICATION
    if request.method == "POST" and peut_modifier:
        ids = request.POST.getlist("coches") if "tous" in request.POST else [request.POST.get("un")]
        faits = []
        for e in Echeance.objects.filter(pk__in=[i for i in ids if (i or "").isdigit()]).select_related("bail__lot"):
            verrou = soldes.verrou_saisie_bien(e.bail.lot.bien_id, min(e.date_exigibilite, aujourdhui))
            if verrou:
                messages.error(request, f"Loyer {e.periode:%m/%Y} de {e.bail.lot} non encaissé : {verrou.motif}. "
                                        f"Pour l'encaisser, {verrou.comment_debloquer}.")
                continue
            if _encaisser_recu(e, aujourdhui):
                faits.append(e)
        if faits:
            messages.success(request, f"{len(faits)} loyer(s) encaissé(s), chacun daté de son jour d'échéance.")
        else:
            messages.info(request, "Rien à encaisser : cochez au moins un loyer non soldé.")
        return redirect(request.get_full_path())
    qs = (Echeance.objects.filter(periode=mois).select_related("bail__lot__bien")
          .prefetch_related("bail__locataires", Prefetch("paiements", queryset=Paiement.objects.select_related("versement")))
          .order_by("bail__lot__bien__nom", "bail__lot__designation", "nature"))
    if proprietaire:
        qs = qs.filter(bail__lot__bien__proprietaire=proprietaire)
    lignes, attendu, recu = [], Decimal(0), Decimal(0)
    for e in qs:
        paiements = list(e.paiements.all())
        paye = sum((p.montant for p in paiements), Decimal(0))
        reste = e.total - e.remise - paye
        attendu += e.total - e.remise
        recu += paye
        if reste <= 0:
            dates = [p.versement.date if p.versement_id else p.date for p in paiements]
            avance = bool(dates) and max(dates) < e.periode
            agence = any(p.versement_id and p.versement.mode == "agence" for p in paiements)
            etat = ("bleu", "Encaissé par l'agence") if agence else ("bleu", "Payé d'avance") if avance else ("ok", f"Reçu le {max(dates):%d/%m}" if dates else "Soldé (remise)")
        elif paye:
            etat = ("orange", f"Partiel : {paye:.2f} € reçus".replace(".", ","))
        elif e.date_exigibilite < aujourdhui:
            etat = ("rouge", "En retard")
        else:
            etat = ("gris", "Attendu")
        dernier = max(paiements, key=lambda p: (p.date, p.pk)) if paiements else None
        lignes.append({"e": e, "noms": ", ".join(str(l) for l in e.bail.locataires.all()) or "–", "reste": reste, "paye": paye,
                       "etat": etat, "autre": url_encaisser(e, request.get_full_path()),
                       "voir": reverse("admin:patrimoine_versement_change", args=[dernier.versement_id]) if dernier and dernier.versement_id else ""})
    retard_avant = Echeance.objects.filter(periode__lt=mois, date_exigibilite__lt=aujourdhui).exclude(statut=Echeance.Statut.PAYE)
    if proprietaire:
        retard_avant = retard_avant.filter(bail__lot__bien__proprietaire=proprietaire)
    suffixe = f"&proprietaire={proprietaire.pk}" if proprietaire else ""
    contexte = {**admin.site.each_context(request), "title": f"Encaisser {NOMS_MOIS[mois.month - 1]} {mois.year}",
                "lignes": lignes, "mois": mois, "attendu": attendu, "recu": recu, "reste": attendu - recu,
                "precedent": f"?mois={_decaler(mois, -1):%Y-%m}{suffixe}", "suivant": f"?mois={_decaler(mois, 1):%Y-%m}{suffixe}",
                "nom_precedent": NOMS_MOIS[_decaler(mois, -1).month - 1], "nom_suivant": NOMS_MOIS[_decaler(mois, 1).month - 1],
                "retard_avant": retard_avant.count(), "proprietaires": Proprietaire.objects.all(), "proprietaire": proprietaire,
                "peut_modifier": peut_modifier, "a_encaisser": [l for l in lignes if l["reste"] > 0],
                "comptes_releve": CompteBancaire.objects.filter(actif=True, mode=CompteBancaire.Mode.RELEVE).exists()}
    return render(request, "patrimoine/encaisser_mois.html", contexte)


# --- Relevé de banque ------------------------------------------------------------------------------------------------
ONGLETS = [("a_verifier", "À vérifier"), ("sures", "Sûres"), ("aucune", "Non reconnues"), ("faites", "Déjà rapprochées"), ("toutes", "Toutes")]
# compteurs du haut de l'écran (dans cet ordre) : (onglet, texte, icône, couleur)
TUILES = [("sures", "Sûres, à valider", "✓", "vert"), ("a_verifier", "À vérifier", "⚠", "orange"),
          ("aucune", "Non reconnues", "?", "gris"), ("faites", "Déjà rapprochées", "🔗", "bleu")]
# icône de chaque ligne selon ce qu'elle est (ou ce qui est proposé)
ICONES = {"loyer": "🏠", "facture": "🧾", "pret": "🏛️", "depense": "🛠️", "avoir": "↩️", "tresorerie": "👥", "agence": "🏢",
          "vente": "🔑", "depot": "🔐", "lcd": "🛏️", "conciergerie": "🛏️", "virement": "🔁", "acompte_immo": "🏗️", "tva": "🧮",
          "ignore": "🚫"}


def _choix_manuel(request, ligne, ctx):
    """Proposition construite depuis le formulaire « Changer » : (proposition, None) ou (None, ce qui manque)."""
    P = rapprochement.Proposition
    nature, post = request.POST.get("nature"), request.POST
    debit = ligne.montant < 0
    if nature in ("loyer", "vente", "avoir", "deblocage", "rejet") and debit or nature in ("facture", "pret", "depense", "acompte_immo") and not debit:
        sens = "reçu (crédit)" if debit else "sorti (débit)"
        return None, f"« {dict(rapprochement.NATURES_CHOIX).get(nature, nature)} » ne va qu'avec de l'argent {sens} : vérifiez le choix."
    if nature == "loyer":
        bail = next((b for b in ctx.baux if str(b.pk) == post.get("bail")), None)
        if not bail:
            return None, "Choisissez le bail du loyer."
        depot = _montant(post.get("part_depot", "")) if post.get("part_depot", "").strip() else None
        if depot is not None and not (0 <= depot < ligne.montant):
            return None, f"Dépôt de garantie : indiquez une part entre 0 et {ligne.montant} €, le reste va sur les loyers."
        if post.get("mois_du", "").strip():
            return rapprochement.loyers_des_mois(ligne, bail, post.get("mois_du"), post.get("mois_au"), depot or None)
        return rapprochement._loyer_du_bail(ligne, bail, True, ctx, depot=depot or None), None
    if nature == "lcd":
        return _choix_lcd(ligne, post, ctx)
    if nature == "conciergerie":
        return _choix_conciergerie(ligne, post, ctx)
    if nature == "facture":
        piece = next((f for f in ctx.pieces if str(f.pk) == post.get("piece")), None)
        if not piece:
            deja = PieceComptable.objects.filter(pk=post.get("piece") or 0, lignes_releve__isnull=False).exists()
            return None, ("Cette facture est déjà rapprochée d'une autre ligne du relevé." if deja
                          else "Choisissez la facture déjà saisie qui correspond à ce paiement.")
        return P("facture", rapprochement.VERIFIER, f"Facture {piece}", piece=piece), None
    if nature == "pret":
        pret = next((x for x in ctx.prets if str(x.pk) == post.get("pret")), None)
        if not pret:
            return None, "Choisissez le prêt de cette échéance."
        titre, d = rapprochement.titre_echeance(pret, ligne, ctx)
        return P("pret", rapprochement.VERIFIER, titre if d else f"Prêt {pret}", pret=pret, echeance=d), None
    if nature == "deblocage":
        pret = next((x for x in ctx.prets if str(x.pk) == post.get("pret")), None)
        if not pret:
            return None, "Choisissez le prêt débloqué."
        try:
            frais = _montant(post.get("frais_deblocage", "")) if post.get("frais_deblocage", "").strip() else Decimal(0)
        except ValueError:
            return None, "Frais retenus illisibles (ex. 850,00)."
        if frais < 0:
            return None, "Frais retenus : indiquez un montant positif (ce que la banque a gardé sur le versement)."
        bien = rapprochement.bien_du_pret(pret)
        if frais and not bien:
            return None, (f"Le prêt {pret} n'a pas de bien : les frais retenus ne peuvent pas devenir une dépense. Indiquez le bien "
                          "sur la fiche du prêt, ou laissez les frais vides et saisissez-les en dépense à part.")
        return P("deblocage", rapprochement.VERIFIER, f"Déblocage du prêt {pret}", pret=pret, bien=bien, frais=frais), None
    if nature == "rejet":
        paiement = next(((l, f) for l, f in ctx.factures_payees() if str(f.pk) == post.get("piece_rejet")), None)
        if not paiement:
            return None, "Choisissez la facture dont le paiement a été rejeté."
        return rapprochement.proposition_rejet(*paiement), None
    if nature == "depense":
        bien = next((b for b in ctx.biens if str(b.pk) == post.get("bien")), None)
        rubrique = post.get("rubrique", "")
        manque = [m for m, ok in (("le bien", bien), ("la catégorie", rubrique)) if not ok]
        if manque:
            return None, f"Dépense à créer : indiquez {' et '.join(manque)}."
        if rubrique not in dict(rapprochement.FAMILLES_DEPENSE[rapprochement.famille_depense(bien)][1]):
            return None, f"La catégorie choisie ne s'applique pas à {bien} : choisissez-en une de sa liste."
        if rapprochement.est_recette(bien, rubrique):
            return None, ("Cette catégorie est une entrée d'argent (produit, remboursement d'assurance) : "
                          "elle ne va pas sur une dépense.")
        return P("depense", rapprochement.VERIFIER, "Dépense", bien=bien, fournisseur=post.get("fournisseur", "").strip(),
                 rubrique=rubrique), None
    if nature == "acompte_immo":
        bien = next((b for b in ctx.biens if str(b.pk) == post.get("bien_immo")), None)
        if not bien:
            return None, "Acompte sur immobilisation : choisissez le bien (en LMNP ou en société)."
        if rapprochement.famille_depense(bien) != "rubrique":
            return None, (f"{bien} n'est ni en LMNP ni en société : ses travaux ne s'amortissent pas, choisissez plutôt "
                          "« une dépense à créer » (ligne 9 de la 2044 / 2072).")
        chantier = post.get("chantier", "").strip()
        try:
            devis = _montant(post.get("devis_total", ""))
        except ValueError:
            return None, "Montant du devis illisible (ex. 12 500,00)."
        return P("acompte_immo", rapprochement.VERIFIER, f"Acompte sur immobilisation{' : ' + chantier if chantier else ''}", bien=bien,
                 fournisseur=post.get("fournisseur_immo", "").strip(), chantier=chantier, devis_total=devis), None
    if nature == "avoir":
        facture = next((f for f in ctx.pieces if str(f.pk) == post.get("piece")), None)
        bien = next((b for b in ctx.biens if str(b.pk) == post.get("bien")), None) or (facture.bien if facture else None)
        rubrique = post.get("rubrique", "") or (facture.codification if facture else "")
        manque = [m for m, ok in (("le bien", bien), ("la catégorie", rubrique)) if not ok]
        if manque:
            return None, f"Remboursement d'un avoir : indiquez {' et '.join(manque)} (ou la facture d'origine)."
        if rubrique not in dict(rapprochement.FAMILLES_DEPENSE[rapprochement.famille_depense(bien)][1]):
            return None, f"La catégorie choisie ne s'applique pas à {bien} : choisissez-en une de sa liste."
        return P("avoir", rapprochement.VERIFIER, f"Avoir : remboursement {post.get('fournisseur', '').strip() or ligne.libelle}",
                 bien=bien, fournisseur=post.get("fournisseur", "").strip() or (facture.fournisseur if facture else ""),
                 rubrique=rubrique, piece=facture), None
    if nature == "vente":
        bien = next((b for b in ctx.biens if str(b.pk) == post.get("bien_vendu")), None)
        return (rapprochement.vente_du_bien(ligne, bien), None) if bien else (None, "Choisissez le bien vendu.")
    if nature == "tresorerie":
        quoi = "Remboursement de compte courant" if debit else "Apport en compte courant"
        if post.get("repartir_associes"):
            parts, total = [], Decimal(0)
            for nom, texte in zip(post.getlist("part_associe"), post.getlist("part_montant")):
                try:
                    m = _montant(texte)
                except ValueError:
                    return None, f"{quoi} : montant illisible pour {nom} (ex. 604,00)."
                if m:
                    if m < 0:
                        return None, f"{quoi} : indiquez des montants positifs."
                    parts.append((nom.strip(), -m if debit else m))
                    total += m
            if len(parts) < 2:
                return None, f"{quoi} : pour répartir, indiquez un montant pour au moins deux associés."
            if total != abs(ligne.montant):
                return None, (f"{quoi} : la répartition fait {total} € au lieu de {abs(ligne.montant)} € "
                              f"(écart {abs(ligne.montant) - total} €).")
            noms = ", ".join(n for n, _ in parts)
            return P("tresorerie", rapprochement.VERIFIER, f"{quoi} : {noms}", parts_associes=parts), None
        associe = post.get("associe", "").strip()
        if associe == "__autre":  # ancien choix « Autre » : un virement interne se code en « Mouvement interne de trésorerie »
            associe = post.get("associe_autre", "").strip()
        if not associe:
            return None, f"{quoi} d'associé : choisissez l'associé."
        return P("tresorerie", rapprochement.VERIFIER, f"{quoi} : {associe}", associe=associe), None
    if nature == "virement":
        autre = next((c for c in ctx.comptes_tresorerie if str(c.pk) == post.get("compte_lie")), None)
        if not autre:
            return None, "Mouvement interne de trésorerie : choisissez l'autre compte de la même entité."
        return rapprochement.proposition_virement(ligne, autre), None
    if nature == "depot":
        bail = next((b for b in ctx.baux if str(b.pk) == post.get("bail")), None)
        if not bail:
            return None, "Dépôt de garantie : choisissez le bail."
        p = rapprochement.depot_du_bail(ligne, bail)
        if debit and post.get("retenue", "").strip():
            from .. import retenue_depot

            try:
                retenue = _montant(post.get("retenue"))
            except ValueError:
                return None, "Retenue sur caution : montant illisible (ex. 150,00)."
            if retenue < 0:
                return None, "Retenue sur caution : indiquez un montant positif."
            pour, motif = post.get("retenue_pour", ""), post.get("retenue_motif", "").strip()
            probleme = retenue_depot.erreur(bail, retenue, pour, motif)
            if probleme:
                return None, probleme
            detenu = bail.depot_detenu
            if retenue + abs(ligne.montant) > detenu:
                return None, (f"Rendu ({abs(ligne.montant)} €) + retenue ({retenue} €) dépassent le dépôt détenu ({detenu} €).")
            p.retenue, p.retenue_pour, p.retenue_motif = retenue, pour, motif
            p.titre += f" + {retenue} € retenus"
        return p, None
    if nature == "agence":
        agence = next((a for a in ctx.agences if str(a.pk) == post.get("agence")), None)
        if agence is None:
            return None, "Choisissez l'agence de gestion."
        solde = (post.get("agence_solde") or "").strip()
        if solde.isdigit():  # solde du récap annuel d'une année passée (virement de régularisation)
            from ..agence import recap_pour_solde

            annee = int(solde)
            if not ligne.date.year - 3 <= annee < ligne.date.year:
                return None, "Solde du récap : choisissez une année passée."
            recap = recap_pour_solde(agence, ligne, annee)
            sens = "versé par l'agence" if ligne.montant > 0 else "rendu à l'agence"
            return P("agence", rapprochement.VERIFIER, f"Solde du récap {annee} {sens} : {agence}", agence=agence, recap=recap), None
        return P("agence", rapprochement.VERIFIER, f"Acompte de l'agence {agence}", agence=agence), None
    if nature == "ignore":
        return P("ignore", rapprochement.VERIFIER, "Ignorer"), None
    if nature == "tva":
        from ..tva import assujetti

        if not assujetti(ligne.compte.proprietaire):
            return None, (f"TVA : {ligne.compte.proprietaire} n'est pas soumise à la TVA (régime de TVA à choisir sur la fiche "
                          "du propriétaire).")
        return P("tva", rapprochement.VERIFIER, "Paiement de TVA à l'État" if debit else "Remboursement de crédit de TVA"), None
    return None, "Choisissez ce qu'est cette ligne."


def _retenir(request, ligne, p):
    motif = normaliser(request.POST.get("motif", ""))
    if not request.POST.get("retenir") or not motif:
        return
    A = RegleRapprochement.Action
    action = {"loyer": A.LOYER, "tresorerie": A.TRESORERIE, "depense": A.DEPENSE, "pret": A.PRET, "deblocage": A.PRET, "depot": A.DEPOT,
              "ignore": A.IGNORER,
              "virement": A.VIREMENT}.get(p.nature)
    if p.parts_associes:  # une règle ne retient qu'un associé : la répartition reste à refaire à chaque ligne
        messages.info(request, "Répartition entre associés : pas de règle apprise, elle se choisit à chaque ligne.")
        return
    if action:
        # règle déjà là pour ce libellé (la plus précise qui vaut pour cette ligne : montant, année) : on la met à jour ;
        # sinon règle générale du libellé (sans montant ni année)
        regles = sorted(RegleRapprochement.objects.filter(compte=ligne.compte, motif=motif), key=lambda r: -r.precision)
        regle = next((r for r in regles if r.correspond(ligne)), None)
        cle = {"pk": regle.pk} if regle else {"compte": ligne.compte, "motif": motif, "montant": None, "annee": None}
        RegleRapprochement.objects.update_or_create(**cle, defaults={
            "action": action, "bail": p.bail if action in (A.LOYER, A.DEPOT) else None, "bien": p.bien if action == A.DEPENSE else None,
            "pret": p.pret if action == A.PRET else None, "associe": p.associe, "rubrique": p.rubrique, "fournisseur": p.fournisseur,
            "compte_lie": p.compte_lie if action == A.VIREMENT else None})


class _ChoixRefuse(Exception):
    pass


NATURES_GROUPEES = ("ignore", "depense", "pret", "tresorerie")


def _choisir_plusieurs(request, compte, filtre, ctx):
    """Lignes « Rien trouvé » cochées : un même choix appliqué à chacune (à ignorer, dépense à créer à son montant,
    échéance de prêt, compte courant d'associé). Une ligne refusée reste à traiter, avec son erreur affichée dessous."""
    nature = request.POST.get("nature")
    ids = [x for x in request.POST.getlist("lignes") if x.isdigit()]
    if nature not in NATURES_GROUPEES:
        messages.error(request, "Choix groupé : choisissez « à ignorer », « une dépense à créer », « une échéance de prêt » "
                                "ou « compte courant d'associé ».")
        return
    lignes = list(compte.lignes.filter(filtre, pk__in=ids, statut=LigneReleve.Statut.A_TRAITER).order_by("date", "pk"))
    if not lignes:
        messages.error(request, "Aucune ligne cochée : cochez les lignes « Rien trouvé » à traiter ensemble.")
        return
    faites, refusees = [], []
    for ligne in lignes:
        try:
            soldes.verifier(compte.pk, ligne.date)
            p, erreur = _choix_manuel(request, ligne, ctx)
            if p is None or not p.validable:
                raise _ChoixRefuse(erreur or "choix incomplet")
            alertes = rapprochement.controles(ligne, p, ctx)
            rapprochement.appliquer(ligne, p)
        except (_ChoixRefuse, soldes.AnneeVerrouillee) as e:
            refusees.append(ligne)
            _erreur_sous_la_ligne(request, ligne, str(e))
            continue
        faites.append(ligne)
        for a in alertes:
            messages.warning(request, f"À vérifier (ligne du {ligne.date:%d/%m/%Y}) : {a}")
    if faites:
        total = sum((l.montant for l in faites), Decimal(0))
        messages.success(request, f"{len(faites)} ligne(s) rapprochée(s) d'un coup : {dict(rapprochement.NATURES_CHOIX).get(nature, nature)} "
                                  f"(total {str(total).replace('.', ',')} €).")
    for l in refusees:
        messages.error(request, f"Ligne du {l.date:%d/%m/%Y} non rapprochée : {request.session['erreurs_releve'][str(l.pk)]}")


def _rechoisir(request, ligne, compte):
    """« Changer » sur une ligne déjà rapprochée : on défait l'ancien choix et on enregistre le nouveau d'un seul coup
    (si le nouveau choix est incomplet, rien n'est changé). Ex. un virement vers le compte de trésorerie saisi par
    erreur en mouvement d'associé. Renvoie (proposition, alertes)."""
    if ligne.miroir:
        raise _ChoixRefuse(f"cette ligne a été créée par l'appli : changez le virement d'origine sur le compte "
                           f"{ligne.compte_lie.nom if ligne.compte_lie else '(l autre compte)'}.")
    with transaction.atomic():
        ligne = rapprochement.derapprocher(ligne)
        ctx = rapprochement.Contexte(compte)
        p, erreur = _choix_manuel(request, ligne, ctx)
        if p is not None and not p.validable:
            p, erreur = None, erreur or "Choix incomplet : choisissez parmi les possibilités proposées."
        if p is None:
            raise _ChoixRefuse(erreur)
        alertes = rapprochement.controles(ligne, p, ctx)
        rapprochement.appliquer(ligne, p)
        _retenir(request, ligne, p)
    return p, alertes


def _ajouter_mouvement(request, compte):
    """Mouvement saisi à la main sur un compte sans relevé (intérêts d'un livret, frais…) : une ligne à rapprocher."""
    from datetime import datetime

    try:
        jour = datetime.strptime(request.POST.get("date", ""), "%Y-%m-%d").date()
        montant = _montant(request.POST.get("montant"))
    except ValueError:
        return "indiquez la date et le montant (ex. 12,50 ou -8,00)."
    libelle = request.POST.get("libelle", "").strip()
    if not montant or not libelle:
        return "indiquez le libellé et un montant différent de zéro (négatif pour une sortie)."
    if request.POST.get("sens") == "sortie":
        montant = -abs(montant)
    elif request.POST.get("sens") == "entree":
        montant = abs(montant)
    soldes.verifier(compte.pk, jour)
    rang = LigneReleve.objects.filter(compte=compte, date=jour, montant=montant, manuelle=True).count()
    LigneReleve.objects.create(compte=compte, date=jour, libelle=libelle[:255], montant=montant, manuelle=True,
                               empreinte=LigneReleve.calculer_empreinte(compte.pk, jour, montant, f"{libelle} MANUELLE", rang))
    return None


def _choix_lcd(ligne, post, ctx):
    """Versement Airbnb / Booking : réservations importées cochées, ou ventilation à la main (brut, commission, frais,
    taxe de séjour) qui crée la réservation. Le net doit égaler le virement (à 1 € près)."""
    from datetime import datetime

    P, R = rapprochement.Proposition, rapprochement.ReservationLCD
    cochees = [r for r in ctx.reservations if str(r.pk) in post.getlist("reservations")]
    if cochees:
        net = sum((r.net for r in cochees), Decimal(0))
        if abs(net - ligne.montant) > rapprochement.ARRONDI:
            return None, f"Les réservations cochées font {net} € net, le virement {ligne.montant} € : vérifiez la sélection."
        return P("lcd", rapprochement.VERIFIER, f"Versement de plateforme : {len(cochees)} réservation(s)", reservations=cochees), None
    lot = next((l for l in ctx.lots_lcd if str(l.pk) == post.get("lot_lcd")), None)
    try:
        montants = {c: _montant(post.get(c, "")) or Decimal(0) for c in ("brut", "commission", "frais", "taxe")}
        arrivee = datetime.strptime(post.get("arrivee", ""), "%Y-%m-%d").date()
        depart = datetime.strptime(post.get("depart", ""), "%Y-%m-%d").date()
    except ValueError:
        return None, "Versement de plateforme : cochez les réservations, ou indiquez le logement, les dates du séjour et le brut."
    if not lot or not montants["brut"] or depart <= arrivee:
        return None, "Versement de plateforme : indiquez le logement, les dates du séjour (départ après l'arrivée) et le brut."
    code = rapprochement.plateforme_du_libelle(ligne) or R.Plateforme.DIRECT
    airbnb = (post.get("plateforme_lcd") or code) == R.Plateforme.AIRBNB  # Airbnb ne retient pas la taxe de séjour
    net = montants["brut"] - montants["commission"] - montants["frais"] - (0 if airbnb else montants["taxe"])
    if abs(net - ligne.montant) > rapprochement.ARRONDI:
        formule = "Brut − commission − frais (Airbnb ne retient pas la taxe de séjour)" if airbnb else "Brut − commission − frais − taxe de séjour"
        return None, f"{formule} = {net} €, le virement fait {ligne.montant} € : corrigez les montants."
    nouvelle = {"lot": lot, "plateforme": post.get("plateforme_lcd") or code, "reference": f"RELEVE-{ligne.pk}",
                "voyageur": post.get("voyageur", "").strip()[:150], "arrivee": arrivee, "depart": depart,
                "montant_brut": montants["brut"], "commission": montants["commission"], "frais_service": montants["frais"],
                "taxe_sejour": montants["taxe"]}
    return P("lcd", rapprochement.VERIFIER, f"Versement de plateforme ventilé : brut {montants['brut']} €", nouvelle_reservation=nouvelle), None


def _choix_conciergerie(ligne, post, ctx):
    """Reversement de la conciergerie : logement, mois des séjours et répartition brut / commission / ménage / autres
    frais (proposée d'après les réservations et la facture du mois, modifiable). Un écart avec le virement est signalé."""
    from datetime import date as d

    if ligne.montant <= 0:
        return None, "Un reversement de la conciergerie est une entrée d'argent."
    from datetime import timedelta

    lot = next((l for l in ctx.lots_lcd if str(l.pk) == post.get("lot_conciergerie")), None) or (
        ctx.lots_lcd[0] if len(ctx.lots_lcd) == 1 else None)
    try:  # « 2026-04 » (champ mois), « 04/2026 » ; vide : le mois précédant le virement
        saisi = post.get("mois_conciergerie", "").strip()
        if not saisi:
            mois = (ligne.date.replace(day=1) - timedelta(days=1)).replace(day=1)
        elif "/" in saisi:
            m, a = saisi.split("/")[-2:]
            mois = d(int(a), int(m), 1)
        else:
            annee, m = saisi.split("-")[:2]
            mois = d(int(annee), int(m), 1)
    except ValueError:
        return None, f"Reversement de la conciergerie : mois des séjours « {post.get('mois_conciergerie')} » illisible (ex. 2026-04)."
    if not lot:
        return None, "Reversement de la conciergerie : choisissez le logement."
    proposee, reservations, facture, _ = rapprochement.repartition_conciergerie(ligne, lot, mois, ctx)
    repartition = {}
    noms = {"brut": "brut", "commission": "commission", "menage": "ménages", "autres": "autres frais"}
    for cle in rapprochement.CLES_CONCIERGERIE:
        saisi = post.get(f"{cle}_conciergerie", "").strip()
        try:
            repartition[cle] = (_montant(saisi) or Decimal(0)) if saisi else proposee[cle]
        except ValueError:
            return None, f"Reversement de la conciergerie : montant « {saisi} » illisible pour {noms[cle]}."
    if repartition["brut"] != proposee["brut"] and reservations:
        reservations = []  # brut corrigé à la main : une réservation du mois est créée à ce brut
    return rapprochement.Proposition("conciergerie", rapprochement.VERIFIER, f"Reversement de la conciergerie – {lot}", bien=lot.bien,
                                     lot=lot, mois=mois, repartition=repartition, reservations=reservations, facture=facture), None


def _montant_cherche(mot):
    """« 47 », « 47,00 », « 1 303,33 », « -3.27 € » → Decimal positif ; None si ce n'est pas un montant."""
    from decimal import Decimal, InvalidOperation

    texte = mot.replace("€", "").replace("\u00a0", "").replace("\u202f", "").replace(",", ".").lstrip("+-")
    if not texte or not any(c.isdigit() for c in texte):
        return None
    try:
        return Decimal(texte).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _erreur_sous_la_ligne(request, ligne, erreur):
    """L'erreur s'affiche aussi sur la ligne, formulaire « Changer » ouvert : le message du haut de page passait inaperçu."""
    erreurs = request.session.get("erreurs_releve", {})
    erreurs[str(ligne.pk)] = erreur
    request.session["erreurs_releve"] = erreurs


def _ignorer_justificatif(request, ligne, ignorer):
    from .. import controles

    cle = f"ligne:{ligne.pk}"
    if ignorer:
        libelle = f"{ligne.compte.nom} – {ligne.date:%d/%m/%Y} {ligne.libelle[:60]} : {abs(ligne.montant):.2f} €".replace(".", ",")
        ControleIgnore.objects.get_or_create(code="releve_justif", cle=cle, defaults={"libelle": libelle[:200]})
        messages.success(request, f"Ligne du {ligne.date:%d/%m/%Y} : justificatif non demandé (noté le "
                                  f"{timezone.localdate():%d/%m/%Y}, visible dans Contrôles).")
    else:
        ControleIgnore.objects.filter(code="releve_justif", cle=cle).delete()
        messages.success(request, f"Ligne du {ligne.date:%d/%m/%Y} : justificatif de nouveau demandé.")
    controles.oublier()


# filtre « Catégorie » du relevé : groupes dans l'ordre du menu déroulant
GROUPES_CATEGORIES = ["Catégorie de la dépense ou recette", "Ligne de la déclaration 2072 / 2044", "Type de mouvement"]
_LIBELLES_RUBRIQUES = {code: libelle for _, rubriques in PieceComptable.CHOIX_RUBRIQUES for code, libelle in rubriques}


def _categories_ligne(ligne):
    """[(clé, groupe, titre)] des catégories d'une ligne du relevé : sa nature (loyer, prêt…) et, pour une facture ou une
    dépense, la rubrique ou la ligne 2072 de la pièce (et de ses parts si elle est scindée) ; ligne à traiter : d'après la
    proposition de l'appli."""
    p = getattr(ligne, "prop", None) if ligne.statut == LigneReleve.Statut.A_TRAITER else None
    nature = p.nature if p else ligne.nature
    cats = []
    if nature:
        cats.append((f"n:{nature}", GROUPES_CATEGORIES[2], dict(LigneReleve.Nature.choices).get(nature, nature)))
    pieces = []
    piece = p.piece if p else ligne.piece
    if piece is not None:
        pieces = [piece] + list(piece.parts.all())
    # pièce d'un bien en LMNP, en société ou de la maison : sa rubrique ; en revenus fonciers : sa ligne 2072
    rubriques = [x.rubrique for x in pieces if x.rubrique and x.par_rubrique] + ([p.rubrique] if p and p.rubrique and not piece else [])
    lignes_2072 = [x.ligne for x in pieces if x.ligne and not x.par_rubrique]
    for r in dict.fromkeys(rubriques):
        cats.append((f"r:{r}", GROUPES_CATEGORIES[0], _LIBELLES_RUBRIQUES.get(r, r)))
    for n in dict.fromkeys(lignes_2072):
        cats.append((f"l:{n}", GROUPES_CATEGORIES[1], dict(PieceComptable.Ligne.choices).get(n, n)))
    return cats


def _choix_categories(categories):
    """[(groupe, [(clé, titre)])] pour le menu « Catégorie », triés par titre dans chaque groupe."""
    return [(g, sorted(((c, t) for c, (gg, t) in categories.items() if gg == g), key=lambda x: x[1].lower()))
            for g in GROUPES_CATEGORIES if any(gg == g for gg, _ in categories.values())]


def _dossier_du_releve(request):
    """Dossier de Ma comptabilité dont on regarde les comptes : ?dossier=<code> (lien depuis le dossier) le retient pour
    la suite de la navigation sur le relevé (liens et formulaires avec ?compte=) ; ?dossier=tous ou le relevé ouvert sans
    paramètre (menu) l'oublie."""
    from .. import dossiers

    if "dossier" in request.GET:
        code = request.GET["dossier"]
        request.session["releve_dossier"] = code if dossiers.trouver(code) else ""
    elif request.method == "GET" and "compte" not in request.GET:
        request.session.pop("releve_dossier", None)
    return dossiers.trouver(request.session.get("releve_dossier") or "")


TRIS = {"": "Date : récentes d'abord", "date_asc": "Date : anciennes d'abord",
        "montant_desc": "Montant décroissant", "montant_asc": "Montant croissant"}


def _trier_lignes(lignes, tri):
    """Ordre des lignes affichées (choix « Trier » du relevé). Les lignes arrivent triées par date décroissante ;
    à date ou montant égal, l'ordre d'arrivée est gardé (dernière importée d'abord)."""
    if tri == "date_asc":
        return sorted(lignes, key=lambda l: (l.date, l.pk))
    if tri == "montant_asc":
        return sorted(lignes, key=lambda l: l.montant)
    if tri == "montant_desc":
        return sorted(lignes, key=lambda l: l.montant, reverse=True)
    return lignes


def releve(request):
    comptes = list(CompteBancaire.objects.filter(actif=True).select_related("proprietaire"))
    dossier = _dossier_du_releve(request)
    if dossier:
        ids = {c.pk for c in soldes.comptes_du_dossier(dossier)}
        if request.GET.get("compte") and not any(str(i) == request.GET["compte"] for i in ids):
            dossier = None  # compte d'un autre dossier (virement vers un autre compte) : tous les comptes
            request.session.pop("releve_dossier", None)
        else:
            comptes = [c for c in comptes if c.pk in ids]
    compte = next((c for c in comptes if str(c.pk) == request.GET.get("compte")), None) or next(
        (c for c in comptes if c.mode == CompteBancaire.Mode.RELEVE), None) or (comptes[0] if comptes else None)
    peut_modifier = droits.niveau(request.user, "loyers") == droits.MODIFICATION
    contexte = {**admin.site.each_context(request), "title": "Relevé de banque", "comptes": comptes, "compte": compte,
                "peut_modifier": peut_modifier, "dossier": dossier}
    if compte is None:
        return render(request, "patrimoine/releve.html", contexte)
    # filtre « Année » : seules les lignes de cette année (onglets, compteurs, « Valider les sûres ») ; vide = toutes
    annees = sorted({d.year for d in compte.lignes.dates("date", "year")}, reverse=True)
    # même année que les autres pages de comptabilité : ?an=2025 la change pour toutes, ?an=toutes (ou vide) montre tout ;
    # sans paramètre, l'année fiscale gardée en session (si le compte a des lignes cette année-là), sinon toutes
    from ..declarations import annee_fiscale

    if "an" in request.GET:
        an = next((a for a in annees if str(a) == request.GET["an"]), None)
        if an:
            request.session["annee_fiscale"] = an
    else:
        an = next((a for a in annees if a == annee_fiscale(request)), None)
    # recherche : mots du libellé (ou du détail) et/ou montant (« 47 », « 47,00 », « -3,27 » : au signe près)
    cherche = request.GET.get("q", "").strip()
    filtre = Q(date__year=an) if an else Q()
    for mot in cherche.split():
        montant = _montant_cherche(mot)
        f = Q(libelle__icontains=mot) | Q(detail__icontains=mot)
        if montant is not None:
            f |= Q(montant=montant) | Q(montant=-montant)
        filtre &= f
    # tri de la liste : date (récentes d'abord par défaut, ou anciennes d'abord) ou montant (croissant / décroissant)
    tri = request.GET.get("tri", "") if request.GET.get("tri", "") in TRIS else ""
    suite = (f"&an={an}" if an else "&an=toutes") + (f"&q={quote(cherche)}" if cherche else "") + (
        f"&cat={quote(request.GET['cat'])}" if request.GET.get("cat") else "") + (f"&tri={tri}" if tri else "")
    retour = f"{reverse('releve_banque')}?compte={compte.pk}&onglet={request.GET.get('onglet', 'a_verifier')}{suite}"
    if request.method == "POST" and peut_modifier:
        action = request.POST.get("action")
        if action == "importer" and request.FILES.get("fichier"):
            f = request.FILES["fichier"]
            try:
                imp, ok = rapprochement.importer(compte, f.name, f.read())
            except ReleveIllisible as e:
                messages.error(request, f"Relevé non importé : {e}")
                return redirect(retour)
            texte = f"{imp.nb_lignes} ligne(s) lue(s), {imp.nb_nouvelles} nouvelle(s)"
            deja = imp.nb_lignes - imp.nb_nouvelles - sum(imp.ecartees.values())
            texte += f" ({deja} déjà importée(s), ignorées)." if deja > 0 else "."
            for annee_v, n in sorted(imp.ecartees.items()):
                messages.warning(request, f"{n} ligne(s) de {annee_v} non importée(s) : la saisie {annee_v} de ce compte est verrouillée. "
                                          f"Pour les importer, {ExerciceBancaire.comment_debloquer}.")
            (messages.success if ok is not False else messages.warning)(request, f"{texte} {imp.controle}")
            if imp.retrouvees:
                messages.info(request, f"{imp.retrouvees} virement(s) déjà suivi(s) depuis un autre compte retrouvé(s) dans ce relevé : "
                                       "la ligne créée par l'appli est remplacée par celle de la banque, sans doublon.")
            return redirect(retour)
        if action == "ajouter":
            try:
                erreur = _ajouter_mouvement(request, compte)
            except soldes.AnneeVerrouillee as e:
                erreur = str(e)
            if erreur:
                messages.error(request, f"Mouvement non ajouté : {erreur}")
            else:
                messages.success(request, "Mouvement ajouté : choisissez ce que c'est dans « Non reconnues » ou « À vérifier ».")
            return redirect(retour)
        ctx = rapprochement.Contexte(compte)
        if action == "valider_sures":
            lignes = compte.lignes.filter(filtre, statut=LigneReleve.Statut.A_TRAITER)
            if request.POST.get("choix"):
                # cases cochées dans la liste : seules ces lignes sûres sont validées
                cochees = [x for x in request.POST.getlist("sures") if x.isdigit()]
                if not cochees:
                    messages.error(request, "Aucune ligne cochée : cochez les lignes sûres à valider.")
                    return redirect(retour)
                lignes = lignes.filter(pk__in=cochees)
            n = rapprochement.valider_sures(compte, lignes)
            messages.success(request, f"{n} ligne(s) sûre(s) validée(s).")
            return redirect(retour)
        if action == "choisir_plusieurs":
            _choisir_plusieurs(request, compte, filtre, ctx)
            return redirect(retour)
        ligne = get_object_or_404(LigneReleve, pk=request.POST.get("ligne"), compte=compte)
        if action in ("ignorer_justificatif", "exiger_justificatif"):
            # pas de facture pour cette sortie (cas voulu) : plus d'alerte, avec la date notée (page Contrôles) ; rétablissable
            _ignorer_justificatif(request, ligne, action == "ignorer_justificatif")
            return redirect(retour)
        try:
            soldes.verifier(compte.pk, ligne.date)
        except soldes.AnneeVerrouillee as e:
            messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} non modifiée : {e}")
            _erreur_sous_la_ligne(request, ligne, str(e))
            return redirect(f"{retour}#ligne-{ligne.pk}")
        if action == "derapprocher":
            try:
                remise = rapprochement.derapprocher(ligne)
            except soldes.AnneeVerrouillee as e:
                messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} non modifiée : {e}")
                return redirect(retour)
            if remise.compte_id != compte.pk:  # ligne créée par l'appli : c'est le virement d'origine qui est remis à traiter
                messages.success(request, f"Ligne supprimée ; le virement du {remise.date:%d/%m/%Y} est remis à traiter sur le compte "
                                          f"{remise.compte.nom}.")
            else:
                messages.success(request, f"Ligne du {ligne.date:%d/%m/%Y} remise à traiter.")
        elif action == "rechoisir" and ligne.statut != LigneReleve.Statut.A_TRAITER:
            try:
                p, alertes = _rechoisir(request, ligne, compte)
            except (_ChoixRefuse, soldes.AnneeVerrouillee) as e:
                messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} non modifiée : {e}")
                _erreur_sous_la_ligne(request, ligne, str(e))
                return redirect(f"{retour}#ligne-{ligne.pk}")
            else:
                messages.success(request, f"Ligne du {ligne.date:%d/%m/%Y} changée : {p.titre}.")
                for a in alertes:
                    messages.warning(request, f"À vérifier (ligne du {ligne.date:%d/%m/%Y}) : {a}")
        elif action == "joindre":
            f = request.FILES.get("piece")
            bien = next((b for b in ctx.biens if str(b.pk) == request.POST.get("bien")), None)
            if not f:
                messages.error(request, "Choisissez le fichier du justificatif (PDF ou photo).")
            else:
                try:
                    piece = rapprochement.joindre_piece(ligne, f, bien)
                except rapprochement.PieceRefusee as e:
                    messages.error(request, f"Pièce non jointe : {e}.")
                else:
                    ici = quote(retour + "#ligne-" + str(ligne.pk), safe="/")
                    if getattr(piece, "conciergerie", None) == "eclatee":
                        # facture de conciergerie éclatée d'après le PDF : on montre son contrôle avec les réservations
                        messages.success(request, f"Facture de conciergerie jointe à la ligne du {ligne.date:%d/%m/%Y} et répartie "
                                                  "en commission, ménage et consommables d'après la facture.")
                        return redirect(f"{reverse('controle_conciergerie', args=[piece.pk])}?next={ici}")
                    if getattr(piece, "conciergerie", None) == "a_repartir":
                        messages.warning(request, f"Facture de conciergerie jointe à la ligne du {ligne.date:%d/%m/%Y}, mais elle n'a "
                                                  "pas pu être lue en entier ou son total diffère de la sortie : vérifiez la répartition "
                                                  "proposée et corrigez-la selon la facture.")
                        return redirect(f"{reverse('admin:patrimoine_piececomptable_scinder', args=[piece.pk])}?next={ici}")
                    messages.success(request, f"Justificatif joint à la ligne du {ligne.date:%d/%m/%Y} : {piece}.")
        elif action in ("valider", "choisir") and ligne.statut == LigneReleve.Statut.A_TRAITER:
            if action == "valider":
                p, erreur = rapprochement.proposer(ligne, ctx), None
            else:
                p, erreur = _choix_manuel(request, ligne, ctx)
            if p is not None and not p.validable:
                p, erreur = None, erreur or "Choix incomplet : choisissez parmi les possibilités proposées."
            if p is None:
                messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} non rapprochée : {erreur}")
                _erreur_sous_la_ligne(request, ligne, erreur)
                return redirect(f"{retour}#ligne-{ligne.pk}")
            else:
                alertes = rapprochement.controles(ligne, p, ctx)
                try:
                    rapprochement.appliquer(ligne, p)
                except soldes.AnneeVerrouillee as e:
                    messages.error(request, f"Ligne du {ligne.date:%d/%m/%Y} non rapprochée : {e}")
                    return redirect(retour)
                _retenir(request, ligne, p)
                messages.success(request, f"Ligne du {ligne.date:%d/%m/%Y} rapprochée : {p.titre}.")
                for a in alertes:
                    messages.warning(request, f"À vérifier (ligne du {ligne.date:%d/%m/%Y}) : {a}")
                if p.nature == "depense" and request.POST.get("repartir") and ligne.piece_id:
                    # dépense à partager entre plusieurs biens ou catégories : page « Scinder la facture » (une facture de
                    # conciergerie y est proposée répartie en commission, ménage, consommables et autres frais)
                    url = reverse("admin:patrimoine_piececomptable_scinder", args=[ligne.piece_id])
                    return redirect(f"{url}?next={quote(retour + '#ligne-' + str(ligne.pk), safe='/')}")
        return redirect(retour)
    ctx = rapprochement.Contexte(compte)
    for b in ctx.biens:
        b.famille_depense = rapprochement.famille_depense(b)
    toutes = list(compte.lignes.filter(filtre).select_related("versement__bail__lot", "piece__bien", "pret", "bien", "mouvement_depot__bail__lot",
                                                              "compte_lie").prefetch_related("piece__parts__bien").order_by("-date", "-pk"))
    a_traiter = [l for l in toutes if l.statut == LigneReleve.Statut.A_TRAITER]
    erreurs = request.session.pop("erreurs_releve", {})
    for l in toutes:
        l.erreur = erreurs.get(str(l.pk), "")
        l.mois_defaut = (l.date.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")  # reversement : mois précédent
        l.motif_propose = rapprochement.motif_propose(l.libelle)  # motif proposé pour « Retenir » (case décochée par défaut)
    for l in a_traiter:
        l.prop = rapprochement.proposer(l, ctx)
    # filtre « Catégorie » : type de mouvement ou catégorie de la dépense (rubrique, ligne 2072), choisi parmi celles présentes
    categories = {}
    for l in toutes:
        l.categories = _categories_ligne(l)
        for cle, groupe, titre in l.categories:
            categories[cle] = (groupe, titre)
    categorie = request.GET.get("cat", "")
    if categorie not in categories:
        categorie = ""
    if categorie:
        toutes = [l for l in toutes if any(c[0] == categorie for c in l.categories)]
        a_traiter = [l for l in a_traiter if any(c[0] == categorie for c in l.categories)]
    compte_onglets = {"a_verifier": [l for l in a_traiter if l.prop.certitude == rapprochement.VERIFIER],
                      "sures": [l for l in a_traiter if l.prop.certitude == rapprochement.SURE],
                      "aucune": [l for l in a_traiter if l.prop.certitude == rapprochement.AUCUNE],
                      "faites": [l for l in toutes if l.statut != LigneReleve.Statut.A_TRAITER], "toutes": toutes}
    onglet = request.GET.get("onglet") or ("a_verifier" if compte_onglets["a_verifier"] else "sures" if compte_onglets["sures"] else "aucune")
    paires = rapprochement.allers_retours([l for l in toutes if l.nature == "tresorerie" or (getattr(l, "prop", None) and l.prop.nature == "tresorerie")])
    ignores = dict(ControleIgnore.objects.filter(code="releve_justif").values_list("cle", "cree_le"))
    for l in toutes:
        if l.statut != LigneReleve.Statut.A_TRAITER:  # « Changer » sur une ligne rapprochée : le choix actuel pré-rempli
            l.prop = rapprochement.Proposition(l.nature, rapprochement.VERIFIER, l.get_nature_display(),
                                               associe="" if l.parts_associes else l.associe,
                                               parts_associes=[(x["associe"], Decimal(x["montant"])) for x in l.parts_associes],
                                               pret=l.pret, bien=l.bien, piece=l.piece, agence=l.agence, compte_lie=l.compte_lie,
                                               bail=l.versement.bail if l.versement_id else None)
        l.retour = paires.get(l.pk)
        l.a_justifier = rapprochement.a_justifier(l)
        l.justif_ignore = ignores.get(f"ligne:{l.pk}") if l.a_justifier else None
        l.a_justifier = l.a_justifier and not l.justif_ignore
        l.joindre = rapprochement.peut_joindre(l) and not (l.piece_id and l.piece.fichier)
    # lignes à classer d'une autre année que celle affichée : signalées pour ne rien laisser de côté
    ailleurs = {}
    if an:
        for d in compte.lignes.filter(statut=LigneReleve.Statut.A_TRAITER).exclude(date__year=an).values_list("date", flat=True):
            ailleurs[d.year] = ailleurs.get(d.year, 0) + 1
    contexte["a_classer_ailleurs"] = sorted(ailleurs.items())
    contexte.update({
        "onglets": [(c, t, len(compte_onglets[c])) for c, t in ONGLETS], "onglet": onglet,
        "lignes": _trier_lignes(compte_onglets.get(onglet, []), tri), "tri": tri, "tris": TRIS.items(),
        "par_jour": tri in ("", "date_asc"),
        "nb_sures": len(compte_onglets["sures"]), "dernier_import": compte.imports.first(),
        "baux": ctx.baux, "prets": ctx.prets, "biens": ctx.biens, "tous_les_biens": ctx.tous_les_biens, "agences": ctx.agences,
        "biens_vendus": [b for b in ctx.biens if b.vendu],
        "lots_lcd": ctx.lots_lcd, "reservations_lcd": sorted(ctx.reservations, key=lambda r: r.arrivee, reverse=True)[:100],
        "categories_depense": rapprochement.categories_depense(ctx.biens),
        "biens_immo": [b for b in ctx.biens if b.famille_depense == "rubrique"],
        "chantiers_en_cours": sorted({immos_en_cours.nom_chantier(a) for a in immos_en_cours.acomptes(
            [b for b in ctx.biens if b.famille_depense == "rubrique"])}),
        "retour_ici": request.get_full_path(), "annees": annees, "an": an, "cherche": cherche,
        "categorie": categorie, "categorie_titre": categories[categorie][1] if categorie else "",
        "choix_categories": _choix_categories(categories),
        "total_categorie": sum((l.montant for l in compte_onglets.get(onglet, [])), Decimal(0)) if categorie else None,
        "associes": compte.noms_associes, "comptes_tresorerie": ctx.comptes_tresorerie,
        "factures": sorted(ctx.pieces, key=lambda p: p.date or date.min, reverse=True)[:200],
        "factures_payees": ctx.factures_payees()[:200],
        "comptes_courants": rapprochement.comptes_courants(compte.proprietaire) if compte.proprietaire.tient_comptes_courants else [],
        "annees_verrouillees": sorted(ExerciceBancaire.annees_verrouillees(compte.pk)),
        "solde_actuel": tresorerie.solde_actuel(compte),
        "nb_regles": compte.regles.count(),
        **contexte_releve(request, compte),
    })
    for l in toutes:
        l.verrouillee = l.date.year in contexte["annees_verrouillees"]
        l.icone = ICONES.get(l.nature if l.statut != LigneReleve.Statut.A_TRAITER else l.prop.nature, "❔")
    n = {c: len(compte_onglets[c]) for c, _ in ONGLETS}
    contexte["tuiles"] = [(c, t, i, coul, n[c]) for c, t, i, coul in TUILES]
    contexte["nb_toutes"], contexte["nb_faites"] = n["toutes"], n["faites"]
    contexte["nb_a_traiter"] = n["sures"] + n["a_verifier"] + n["aucune"]
    contexte["pct_faites"] = round(100 * n["faites"] / n["toutes"]) if n["toutes"] else 0
    # choix groupé : seulement s'il y a ici des lignes « Rien trouvé » à cocher
    contexte["choix_groupe"] = any(l.statut == LigneReleve.Statut.A_TRAITER and l.prop.certitude == rapprochement.AUCUNE
                                   and not l.verrouillee for l in contexte["lignes"])
    return render(request, "patrimoine/releve.html", contexte)


def comptes_par_dossier(liste, biens_par_dossier):
    """Accueil de Ma comptabilité, bouton « Paramètres » de chaque carte : les comptes bancaires actifs qui portent les
    biens du dossier (cochés sur le compte, sinon tous ceux du titulaire), chacun avec sa façon d'être suivi."""
    comptes = list(CompteBancaire.objects.filter(actif=True).select_related("proprietaire").prefetch_related("biens"))
    a_traiter = {}
    for compte_id in LigneReleve.objects.filter(statut=LigneReleve.Statut.A_TRAITER, compte__actif=True).values_list("compte_id", flat=True):
        a_traiter[compte_id] = a_traiter.get(compte_id, 0) + 1
    resultat = {}
    for d in liste:
        ids = biens_par_dossier.get(d["code"], set())
        proprios = {d["proprietaire"].pk} if d["proprietaire"] else set()
        trouves = []
        for c in comptes:
            coches = {b.pk for b in c.biens.all() if b.proprietaire_id == c.proprietaire_id}
            if (coches & ids) if coches else (c.proprietaire_id in proprios or c.proprietaire_id in d.get("proprietaires_biens", set())):
                c.a_traiter = a_traiter.get(c.pk, 0)
                trouves.append(c)
        resultat[d["code"]] = trouves
    return resultat


@staff_member_required
def modes_comptes(request):
    """Enregistre le mode choisi sur l'accueil de Ma comptabilité : « tous » (un seul réglage pour tous les comptes)
    ou un choix par compte (champ mode_<pk>). Retour à l'accueil."""
    if request.method != "POST":
        return redirect("compta_accueil")
    valides = {CompteBancaire.Mode.SAISIE, CompteBancaire.Mode.RELEVE}
    tous = request.POST.get("tous")
    changes = []
    for compte in CompteBancaire.objects.filter(actif=True):
        choix = tous if tous in valides else request.POST.get(f"mode_{compte.pk}")
        if choix in valides and choix != compte.mode:
            compte.mode = choix
            compte.save(update_fields=["mode"])
            changes.append(compte)
    for c in changes:
        if c.mode == CompteBancaire.Mode.RELEVE:
            messages.success(request, f"{c.nom} : suivi par le relevé de banque. Ce qui est déjà saisi (loyers, factures) reste "
                                      f"tel quel ; en important le relevé, ces paiements sont retrouvés (« Déjà saisi ») et "
                                      f"reliés, sans doublon. Vous pouvez toujours saisir à la main en plus.")
        else:
            reste = LigneReleve.objects.filter(compte=c, statut=LigneReleve.Statut.A_TRAITER).count()
            messages.success(request, f"{c.nom} : suivi en saisie. Les lignes déjà rapprochées restent enregistrées et les relevés "
                                      f"importés sont gardés." + (f" Attention : {reste} ligne(s) du relevé restent à traiter ; "
                                      f"saisissez ces paiements à la main ou repassez en relevé pour les valider." if reste else ""))
    if not changes:
        messages.info(request, "Aucun changement.")
    from .. import dossiers

    dossier = dossiers.trouver(request.POST.get("retour", ""))  # paramètres de l'étape Trésorerie d'un dossier
    if dossier:
        return redirect(reverse("dossier_compta", args=[dossier["code"]]) + "?ouvert=comptes#etape-tresorerie")
    return redirect("compta_accueil")


def _montant(texte):
    t = (texte or "").replace(" ", "").replace("\xa0", "").replace(" ", "").replace("€", "").replace(",", ".").replace("−", "-")
    if not t:
        return None
    try:
        return Decimal(t).quantize(Decimal("0.01"))
    except ArithmeticError:
        raise ValueError(texte)


@staff_member_required
def controle_solde(request, pk, annee):
    """Contrôle du solde d'un compte pour une année (solde au 1/1, mouvements, solde de la banque au 31/12, écart) et
    verrouillage de la saisie de l'année sur ce compte. Ouvert depuis ⚙️ Paramètres de l'accueil de Ma comptabilité."""
    compte = get_object_or_404(CompteBancaire.objects.select_related("proprietaire"), pk=pk)
    if not 2000 <= annee <= timezone.localdate().year + 1:
        return redirect("controle_solde", pk, timezone.localdate().year)
    peut_modifier = droits.niveau(request.user, "loyers") == droits.MODIFICATION
    ici = reverse("controle_solde", args=[pk, annee])
    if request.method == "POST" and peut_modifier:
        action = request.POST.get("action")
        if action == "verrouiller":
            soldes.verrouiller(compte, annee)
            messages.success(request, f"Saisie {annee} du compte {compte.nom} verrouillée : plus d'import, de rapprochement ni de "
                                      f"modification des mouvements de {annee} sur ce compte.")
        elif action == "deverrouiller":
            if soldes.deverrouiller(compte, annee):
                messages.success(request, f"Saisie {annee} du compte {compte.nom} déverrouillée : vous pouvez de nouveau importer "
                                          f"et rapprocher. Pensez à reverrouiller une fois les corrections faites.")
        elif action == "soldes":
            ex = ExerciceBancaire.objects.filter(compte=compte, annee=annee).first()
            if ex and ex.verrouille:
                messages.error(request, f"Soldes non modifiés : {ex.motif}. Déverrouillez d'abord l'année.")
                return redirect(ici)
            try:
                initial = _montant(request.POST.get("solde_initial"))
                final = _montant(request.POST.get("solde_final"))
            except ValueError as e:
                messages.error(request, f"Montant illisible : « {e} ». Écrivez par exemple 1 234,56 ou -80,00.")
                return redirect(ici)
            ex = ex or ExerciceBancaire(compte=compte, annee=annee)
            if "solde_initial" in request.POST:
                ex.solde_initial = initial
            ex.solde_final = final
            ex.save()
            messages.success(request, "Soldes enregistrés.")
        elif action in ("hors_gestion", "hors_gestion_supprimer"):
            if ExerciceBancaire.est_verrouillee(compte.pk, annee):
                messages.error(request, f"Mouvement non modifié : saisie {annee} du compte {compte.nom} verrouillée. "
                                        f"Déverrouillez d'abord l'année.")
                return redirect(ici)
            if action == "hors_gestion_supprimer":
                MouvementHorsGestion.objects.filter(compte=compte, date__year=annee, pk=request.POST.get("mouvement") or 0).delete()
                messages.success(request, "Mouvement hors gestion supprimé.")
                return redirect(ici)
            motif = (request.POST.get("motif") or "").strip()[:200]
            nature = request.POST.get("nature")
            try:
                montant = _montant(request.POST.get("montant"))
                jour = date.fromisoformat(request.POST.get("date") or "")
            except ValueError:
                messages.error(request, "Montant ou date illisible. Écrivez le montant par exemple 1 234,56.")
                return redirect(ici)
            if not montant or not motif or nature not in MouvementHorsGestion.Nature.values or jour.year != annee:
                messages.error(request, f"Mouvement non ajouté : indiquez une date de {annee}, un motif et un montant non nul.")
                return redirect(ici)
            montant = abs(montant) if request.POST.get("sens") == "entree" else -abs(montant)
            MouvementHorsGestion.objects.create(compte=compte, date=jour, nature=nature, motif=motif, montant=montant)
            messages.success(request, f"Mouvement hors gestion ajouté ({motif}). Il compte dans le solde calculé, pas dans la 2072.")
        return redirect(ici)
    c = soldes.controle(compte, annee)
    contexte = {**admin.site.each_context(request), "title": f"Contrôle du solde {annee} · {compte.nom}", "compte": compte,
                "annee": annee, "c": c, "peut_modifier": peut_modifier, "natures": MouvementHorsGestion.Nature.choices,
                "precedente": reverse("controle_solde", args=[pk, annee - 1]),
                "suivante": reverse("controle_solde", args=[pk, annee + 1]) if annee <= timezone.localdate().year else None,
                "historique": ExerciceBancaire.objects.filter(compte=compte).exclude(verrouille_le=None).order_by("-annee")}
    return render(request, "patrimoine/controle_solde.html", contexte)


@staff_member_required
def comptes_courants(request, proprietaire):
    """Détail des comptes courants d'associés d'un titulaire : mouvements, solde cumulé, par associé et par année ;
    export CSV (Excel) et impression / PDF par le navigateur."""
    import csv

    from django.http import Http404, HttpResponse

    from ..models import Proprietaire

    if not droits.niveau(request.user, "loyers"):
        raise Http404
    titulaire = get_object_or_404(Proprietaire, pk=proprietaire)
    if not titulaire.tient_comptes_courants:  # SCI à l'IR : pas de comptes courants suivis
        raise Http404
    annees = sorted({d.year for d in LigneReleve.objects.filter(compte__proprietaire=titulaire, nature="tresorerie")
                     .dates("date", "year")} | set(rapprochement.ouvertures_comptes_courants(titulaire)), reverse=True)
    # même année que les autres pages de comptabilité : ?an=2025 la change pour toutes, ?an=toutes (ou vide) montre tout ;
    # sans paramètre, l'année fiscale gardée en session (si le compte a des lignes cette année-là), sinon toutes
    from ..declarations import annee_fiscale

    if "an" in request.GET:
        an = next((a for a in annees if str(a) == request.GET["an"]), None)
        if an:
            request.session["annee_fiscale"] = an
    else:
        an = next((a for a in annees if a == annee_fiscale(request)), None)
    associe = request.GET.get("associe") or None
    if request.method == "POST" and request.POST.get("action") == "changer_associe":
        if droits.niveau(request.user, "loyers") != droits.MODIFICATION:
            raise Http404
        _changer_associe(request, titulaire)
        return redirect(request.get_full_path())
    comptes = rapprochement.detail_comptes_courants(titulaire, associe, an)
    if request.GET.get("format") == "csv":
        reponse = HttpResponse(content_type="text/csv; charset=utf-8")
        nom = f"comptes-courants-{titulaire.pk}{f'-{an}' if an else ''}"
        reponse["Content-Disposition"] = f'attachment; filename="{nom}.csv"'
        reponse.write("\ufeff")
        w = csv.writer(reponse, delimiter=";")
        fr = lambda d: "" if d is None else f"{d:.2f}".replace(".", ",")
        w.writerow(["Associé", "Date", "Libellé", "Compte bancaire", "Apport", "Remboursement", "Solde"])
        for c in comptes:
            if an or c["ouverture"]:
                if c["ouverture"] == c["date_report"]:
                    w.writerow([c["associe"], f"31/12/{c['date_report'] - 1}", "Solde d'ouverture (bilan du comptable)", "", "", "", fr(c["report"])])
                else:
                    w.writerow([c["associe"], f"01/01/{c['date_report']}", "Solde au 1er janvier", "", "", "", fr(c["report"])])
            for m in c["mouvements"]:
                w.writerow([c["associe"], f"{m['date']:%d/%m/%Y}", m["libelle"], m["compte"], fr(m["apport"]), fr(m["remboursement"]), fr(m["solde"])])
        return reponse
    compte = CompteBancaire.objects.filter(proprietaire=titulaire, actif=True).first()
    noms = list(titulaire.associes.values_list("nom", flat=True))
    return render(request, "patrimoine/comptes_courants.html", {
        "noms_associes": noms, "peut_modifier": droits.niveau(request.user, "loyers") == droits.MODIFICATION,
        **admin.site.each_context(request), "title": f"Comptes courants d'associés – {titulaire}", "titulaire": titulaire,
        "comptes": comptes, "annees": annees, "an": an, "associe": associe, "compte": compte,
        "total": {k: sum((c[k] for c in comptes), Decimal(0)) for k in ("report", "apports", "remboursements", "solde")},
        "en_cours": an is not None and an >= timezone.localdate().year,
        "ouverture": next((c["ouverture"] for c in comptes if c["ouverture"]), None),
        "associes": [c["associe"] for c in rapprochement.detail_comptes_courants(titulaire)],
    })


def _changer_associe(request, titulaire):
    """Lignes cochées du détail des comptes courants : passées au compte courant d'un autre associé (erreur d'associé).
    Lignes du relevé (« ligne:pk ») et notes de frais (« note:pk ») ; rien dans une année verrouillée."""
    nouveau = (request.POST.get("nouvel_associe") or "").strip()
    if not titulaire.associes.filter(nom=nouveau).exists():
        messages.error(request, "Choisissez l'associé à mettre sur les lignes cochées.")
        return
    lignes, notes, parts = [], [], {}
    for v in request.POST.getlist("mouvement"):
        genre, _, pk = v.partition(":")
        if genre == "part":  # « part:pk:rang » : part d'une ligne répartie entre plusieurs associés
            pk, _, rang = pk.partition(":")
            if pk.isdigit() and rang.isdigit():
                parts.setdefault(int(pk), set()).add(int(rang))
        elif pk.isdigit():
            (lignes if genre == "ligne" else notes if genre == "note" else []).append(int(pk))
    if not lignes and not notes and not parts:
        messages.error(request, "Cochez au moins une ligne.")
        return
    faits, refus = 0, []
    for l in LigneReleve.objects.filter(pk__in=lignes, compte__proprietaire=titulaire, nature="tresorerie").select_related("compte"):
        if l.date.year in ExerciceBancaire.annees_verrouillees(l.compte_id):
            refus.append(f"{l.date:%d/%m/%Y} {l.libelle[:40]} (saisie {l.date.year} du compte {l.compte.nom} verrouillée)")
            continue
        if l.associe != nouveau:
            l.associe = nouveau
            l.save(update_fields=["associe"])
            faits += 1
    for l in LigneReleve.objects.filter(pk__in=parts, compte__proprietaire=titulaire, nature="tresorerie").select_related("compte"):
        if l.date.year in ExerciceBancaire.annees_verrouillees(l.compte_id):
            refus.append(f"{l.date:%d/%m/%Y} {l.libelle[:40]} (saisie {l.date.year} du compte {l.compte.nom} verrouillée)")
            continue
        change = False
        for i, part in enumerate(l.parts_associes):
            if i in parts[l.pk] and part["associe"] != nouveau:
                part["associe"], change = nouveau, True
                faits += 1
        if change:
            l.associe = ", ".join(x["associe"] for x in l.parts_associes)[:120]
            l.save(update_fields=["associe", "parts_associes"])
    for p in PieceComptable.objects.filter(pk__in=notes, bien__proprietaire=titulaire).exclude(payee_par_associe=""):
        if p.est_verrouillee():
            refus.append(f"note de frais {p.fournisseur or p.libelle} ({p.motif_verrou()})")
            continue
        if p.payee_par_associe != nouveau:
            p.payee_par_associe = nouveau
            p.save(update_fields=["payee_par_associe"])
            faits += 1
    if faits:
        messages.success(request, f"{faits} ligne{'s' if faits > 1 else ''} passée{'s' if faits > 1 else ''} au compte courant de {nouveau}.")
    elif not refus:
        messages.info(request, f"Les lignes cochées étaient déjà au nom de {nouveau}.")
    if refus:
        messages.error(request, "Non modifiée(s) : " + " ; ".join(refus) + ".")


@staff_member_required
def tresorerie_prevision(request):
    """Trésorerie : solde de chaque compte à la date des dernières lignes remontées, et prévision jour par jour avec les
    loyers attendus et les décaissements connus (prêts, dépenses récurrentes, factures à payer, opérations prévues)."""
    aujourdhui = timezone.localdate()
    try:
        horizon = int(request.GET.get("jours", tresorerie.HORIZON_JOURS))
    except ValueError:
        horizon = tresorerie.HORIZON_JOURS
    horizon = horizon if horizon in tresorerie.HORIZONS else tresorerie.HORIZON_JOURS
    comptes = list(tresorerie.comptes_suivis())
    choisi = next((c for c in comptes if str(c.pk) == request.GET.get("compte")), None)
    previsions = [tresorerie.prevision(c, aujourdhui, horizon) for c in ([choisi] if choisi else comptes)]
    connus = [p for p in previsions if p.depart]
    # repris de l'ancienne page « Banque et trésorerie » : lignes à classer et loyers pas vus sur le relevé
    from ..banque_tresorerie import loyers_pas_vus

    vus = [choisi] if choisi else comptes
    contexte = {**admin.site.each_context(request), "title": "Prévision", "comptes": comptes, "choisi": choisi,
                "nb_a_classer": sum(c.lignes.filter(statut="a_traiter").count() for c in vus),
                "nb_loyers": len(loyers_pas_vus(vus, aujourdhui)),
                "previsions": previsions, "horizon": horizon, "horizons": tresorerie.HORIZONS, "aujourdhui": aujourdhui,
                "total_actuel": sum((p.depart.solde for p in connus), Decimal(0)) if len(connus) > 1 else None,
                "total_final": sum((p.solde_final for p in connus), Decimal(0)) if len(connus) > 1 else None,
                "peut_modifier": droits.niveau(request.user, "loyers") == droits.MODIFICATION}
    return render(request, "patrimoine/tresorerie.html", contexte)


@staff_member_required
def banque_tresorerie(request):
    """Ancienne page « Banque et trésorerie » (une carte par compte), retirée le 27/12/2026 à la demande de Fabien : son
    contenu utile (solde, passage sous zéro, lignes à classer, loyers pas vus, opérations prévues) est sur la Prévision.
    L'adresse reste pour les favoris et redirige."""
    url = reverse("tresorerie_prevision")
    if request.GET.get("compte"):
        url += "?" + urlencode({"compte": request.GET["compte"]})
    return redirect(url)
