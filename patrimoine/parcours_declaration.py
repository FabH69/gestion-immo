"""Parcours compta, lot 4 : de la clôture à la déclaration.

- calendrier(annee, cartes) : les échéances qui suivent l'année des revenus, en haut de chaque dossier (ses échéances), chacune avec
  son état tiré des données (clôtures, déclarations cochées, assemblées, dépôt au greffe).
- statut(dossier, annee) : déclaré, clôturé ou provisoire, repris sur « Ma déclaration de revenus » à côté de chaque case.
- chaine(dossier, annee, carte) : l'onglet « Déclaration » d'un dossier, dans l'ordre (clôture, cerfa, déclaration
  effectuée, 2042, puis plaquette, assemblée et greffe pour une société).
- archive(dossier, annee) : un zip de l'année (factures, tableaux des factures, du relevé et des attestations)."""
import csv
import io
import os
import unicodedata
import zipfile
from datetime import date, timedelta

from django.urls import reverse
from django.utils import timezone

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
PROCHE = 45  # jours : une échéance proche passe en orange


def date_pro(annee_depot):
    """Déclarations professionnelles (2072, 2031, liasse société) : 2e jour ouvré après le 1er mai, + 15 jours en ligne."""
    d, n = date(annee_depot, 5, 1), 0
    while n < 2:
        d += timedelta(days=1)
        if d.weekday() < 5 and d != date(annee_depot, 5, 8):
            n += 1
    return d + timedelta(days=15)


def en_clair(d):
    return f"{d.day}{'er' if d.day == 1 else ''} {MOIS[d.month - 1]} {d.year}"


def _declaration(dossier, annee):
    from .models import DeclarationFaite

    pid = dossier["proprietaire"].pk if dossier.get("proprietaire") else None
    return DeclarationFaite.objects.filter(annee=annee, formulaire=dossier["formulaire"], proprietaire_id=pid, active=True).first()


def statut(dossier, annee):
    """{etat, libelle, url} : déclaré (case cochée), clôturé (saisie bloquée) ou provisoire (recalculé à chaque saisie)."""
    from .models import ClotureSaisie

    url = reverse("dossier_declaration", args=[dossier["code"]]) + f"?annee={annee}"
    d = _declaration(dossier, annee)
    if d:
        return {"etat": "ok", "libelle": f"Déclaré le {d.date_declaration:%d/%m/%Y}", "url": url}
    c = ClotureSaisie.active_de(dossier["code"], annee)
    if c:
        return {"etat": "lock", "libelle": f"Clôturé le {c.cloturee_le:%d/%m/%Y}", "url": url}
    return {"etat": "todo", "libelle": "Provisoire", "url": url}


def _etat(fait, echeance, aujourdhui):
    if fait:
        return "ok"
    if echeance < aujourdhui:
        return "ko"
    return "todo" if (echeance - aujourdhui).days <= PROCHE else "futur"


def calendrier(annee, liste=None, aujourdhui=None):
    """Échéances de la déclaration des revenus « annee », dans l'ordre : [{date, quand, libelle, detail, etat, url}].
    etat : ok (fait), ko (date passée, pas fait), todo (dans moins de 45 jours), futur."""
    from . import dossiers
    from .models import ClotureExercice

    aujourdhui = aujourdhui or timezone.localdate()
    liste = dossiers.tous() if liste is None else liste
    a1 = annee + 1
    lignes = []
    if not liste:
        return lignes
    st = {d["code"]: statut(d, annee) for d in liste}
    finis = [d for d in liste if st[d["code"]]["etat"] in ("ok", "lock")]
    reste = [d for d in liste if d not in finis]
    lignes.append({"date": date(a1, 1, 31), "quand": f"janvier {a1}", "libelle": f"Clôturer {annee}",
                   "detail": (st[liste[0]["code"]]["libelle"] if len(liste) == 1
                              else f"{len(finis)} dossier{'s' if len(finis) > 1 else ''} sur {len(liste)}"),
                   "etat": "futur" if aujourdhui.year < a1 else _etat(not reste, date(a1, 1, 31), aujourdhui),
                   "url": reverse("dossier_cloture", args=[reste[0]["code"]]) + f"?annee={annee}" if reste else ""})
    pro = date_pro(a1)
    for formulaire, nom in (("2072", "2072"), ("2031", "Liasse 2031 / 2033 (LMNP)"), ("societe", "Liasse de la société")):
        concernes = [d for d in liste if d["formulaire"] == formulaire]
        if not concernes:
            continue
        a_faire = [d for d in concernes if st[d["code"]]["etat"] != "ok"]
        noms = ", ".join(d["titre"] for d in concernes) if formulaire != "2031" else ""
        lignes.append({"date": pro, "quand": f"vers le {en_clair(pro)}", "libelle": nom, "detail": noms or "en ligne (EFI)",
                       "etat": _etat(not a_faire, pro, aujourdhui),
                       "url": (st[a_faire[0]["code"]] if a_faire else st[concernes[0]["code"]])["url"]})
    foyer = [d for d in liste if d["formulaire"] in ("2044", "2072", "2031")]
    if foyer:
        nom_propre = next((d for d in liste if d["formulaire"] == "2044"), None)
        fin = date(a1, 6, 5)
        lignes.append({"date": fin, "quand": f"fin mai – début juin {a1}", "libelle": "Déclaration de revenus 2042"
                       + (" et 2044" if nom_propre else ""), "detail": "date selon le département, publiée en avril",
                       # un seul dossier (calendrier d'un dossier) : fait quand sa déclaration est cochée
                       "etat": _etat((len(liste) == 1 or nom_propre is not None) and st[(nom_propre or liste[0])["code"]]["etat"] == "ok",
                                     fin, aujourdhui),
                       "url": reverse("declaration_revenus") + f"?annee={annee}"})
    from .juridique import est_sarl

    for d in liste:
        if d["formulaire"] != "societe":
            continue
        c = ClotureExercice.objects.filter(dossier=d["code"], annee=annee).first()
        url = reverse("juridique") + f"?dossier={d['code']}&annee={annee}"
        ag = date(a1, 6, 30)
        lignes.append({"date": ag, "quand": f"30 juin {a1} au plus tard", "libelle": "Assemblée d'approbation des comptes",
                       "detail": d["titre"], "etat": _etat(bool(c and c.date_ag and c.date_ag <= aujourdhui), ag, aujourdhui), "url": url})
        if est_sarl(d):
            greffe = (c.date_ag if c and c.date_ag else ag) + timedelta(days=30)
            lignes.append({"date": greffe, "quand": f"vers le {en_clair(greffe)}", "libelle": "Dépôt des comptes au greffe",
                           "detail": f"{d['titre']} · 1 mois après l'assemblée",
                           "etat": _etat(bool(c and c.depot_greffe_le), greffe, aujourdhui), "url": url})
    return sorted(lignes, key=lambda x: x["date"])


def chaine(dossier, annee, carte, aujourdhui=None):
    """Étapes de l'onglet « Déclaration » d'un dossier : [{code, titre, texte, etat, url, bouton}].
    etat : ok, todo (à faire maintenant), vide (pas encore), info (à consulter)."""
    from .models import ClotureExercice, ClotureSaisie
    from .juridique import est_sarl

    aujourdhui = aujourdhui or timezone.localdate()
    f, code = dossier["formulaire"], dossier["code"]
    cloture = ClotureSaisie.active_de(code, annee)
    declaree = carte.get("declaree")
    ce = ClotureExercice.objects.filter(dossier=code, annee=annee).first()
    fini = annee < aujourdhui.year
    etapes = [{"code": "cloture", "titre": f"Clôturer {annee}",
               "texte": (f"Clôturé le {cloture.cloturee_le:%d/%m/%Y}." if cloture else
                         "Déclaration cochée sans clôture : la saisie est verrouillée par la déclaration." if declaree else
                         "La checklist de l'année, puis le bouton « Clôturer »." if fini else
                         "Possible à partir du 1er janvier."),
               "etat": "ok" if cloture or declaree else ("todo" if fini else "vide"),
               "url": reverse("dossier_cloture", args=[code]) + f"?annee={annee}", "bouton": "Ouvrir la clôture"}]
    pret = bool(cloture or declaree)
    etapes.append({"code": "cerfa", "titre": f"Vérifier la {dossier['cerfa']}",
                   "texte": "Les montants à recopier, ligne par ligne." + ("" if pret else " Provisoire tant que l'année n'est pas clôturée."),
                   "etat": "ok" if declaree else ("todo" if pret else "info"), "url": carte["lien"], "bouton": carte["libelle_lien"]})
    if f == "2031":
        etapes.append({"code": "efi", "titre": "Déclarer la liasse en ligne (EFI)",
                       "texte": f"Vers le {en_clair(date_pro(annee + 1))}." + (f" Déclarée le {ce.efi_declaree_le:%d/%m/%Y}." if ce and ce.efi_declaree_le else ""),
                       "etat": "ok" if (ce and ce.efi_declaree_le) or declaree else ("todo" if pret else "vide"),
                       "url": reverse("plaquette_efi", args=[code]) + f"?annee={annee}", "bouton": "Montants à recopier"})
    quand = {"2044": "avec la 2042, fin mai – début juin", "societe": f"vers le {en_clair(date_pro(annee + 1))}"}.get(f, f"vers le {en_clair(date_pro(annee + 1))}")
    etapes.append({"code": "declaree", "titre": "Déclaration effectuée le …",
                   "texte": (f"Cochée le {declaree.date_declaration:%d/%m/%Y} : la saisie reste verrouillée." if declaree
                             else f"À cocher une fois déposée sur impots.gouv.fr ({quand})."),
                   "etat": "ok" if declaree else ("todo" if pret else "vide"), "url": "", "bouton": "", "formulaire": True})
    if f in ("2044", "2072", "2031"):
        textes = {"2044": "La 2044 donne les cases 4BA à 4BD.", "2072": "Votre part dans la SCI passe sur la 2044 du foyer, puis sur la 2042.",
                  "2031": "Le résultat du bilan donne la case 5NA ou 5NY de la 2042-C-PRO."}
        etapes.append({"code": "2042", "titre": "Recopier sur ma 2042", "texte": textes[f], "etat": "todo" if declaree else "vide",
                       "url": reverse("declaration_revenus") + f"?annee={annee}", "bouton": "Ma déclaration de revenus"})
    if f in ("2031", "societe"):
        etapes.append({"code": "plaquette", "titre": "Plaquette des comptes",
                       "texte": "Bilan, compte de résultat et annexe en PDF" + (f", affectation validée le {ce.validee_le:%d/%m/%Y}." if ce and ce.validee_le else "."),
                       "etat": "ok" if ce and ce.validee_le else ("todo" if pret else "vide"),
                       "url": reverse("plaquette", args=[code]) + f"?annee={annee}", "bouton": "Ouvrir la plaquette"})
    if f == "societe":
        url = reverse("juridique") + f"?dossier={code}&annee={annee}"
        etapes.append({"code": "ag", "titre": "Assemblée d'approbation des comptes",
                       "texte": (f"Tenue le {ce.date_ag:%d/%m/%Y}." if ce and ce.date_ag else f"Au plus tard le 30 juin {annee + 1} : convocation, rapport de gestion, PV."),
                       "etat": "ok" if ce and ce.date_ag and ce.date_ag <= aujourdhui else ("todo" if pret else "vide"), "url": url, "bouton": "Juridique"})
        if est_sarl(dossier):
            etapes.append({"code": "greffe", "titre": "Dépôt des comptes au greffe",
                           "texte": (f"Déposés le {ce.depot_greffe_le:%d/%m/%Y}." if ce and ce.depot_greffe_le else "1 mois après l'assemblée (2 mois en ligne)."),
                           "etat": "ok" if ce and ce.depot_greffe_le else ("todo" if ce and ce.date_ag else "vide"), "url": url, "bouton": "Noter la date"})
    etapes.append({"code": "archive", "titre": f"Archiver {annee}", "texte": "Un zip de l'année : factures, tableau des factures, du relevé et des attestations.",
                   "etat": "info", "url": reverse("dossier_archive", args=[code]) + f"?annee={annee}", "bouton": "Télécharger le zip"})
    return etapes


def sources_2042(annee):
    """Dossiers qui alimentent la 2042 : {"foncier": [...], "lmnp": [...]} avec le statut de chacun."""
    from . import dossiers

    res = {"foncier": [], "lmnp": []}
    for d in dossiers.tous():
        cle = {"2044": "foncier", "2072": "foncier", "2031": "lmnp"}.get(d["formulaire"])
        if cle:
            res[cle].append({"code": d["code"], "titre": d["titre"], "cerfa": d["cerfa"], **statut(d, annee)})
    return res


# --- archive ---------------------------------------------------------------------------------------------------------
def _nom(texte):
    texte = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode()
    garde = "".join(c if c.isalnum() or c in "-_" else "_" for c in (texte or "").strip())[:40].strip("_")
    return garde or "piece"


def _csv(lignes):
    s = io.StringIO()
    w = csv.writer(s, delimiter=";")
    w.writerows(lignes)
    return "﻿" + s.getvalue()  # BOM : Excel lit les accents


def _montant(m):
    return "" if m is None else f"{m:.2f}".replace(".", ",")


def archive(dossier, annee, comptes=None):
    """Zip de l'année d'un dossier : (nom du fichier, octets). comptes : comptes bancaires du dossier (relevé)."""
    from . import dossiers
    from .models import AttestationPret

    tampon = io.BytesIO()
    pieces = dossiers.pieces(dossier, annee).order_by("date_paiement", "date", "pk")
    manquants = 0
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        tableau = [["Date", "Payée le", "Bien", "Fournisseur", "Objet", "Ligne", "Rubrique", "Montant TTC", "Fichier"]]
        for p in pieces:
            fichier = ""
            if p.fichier:
                ext = os.path.splitext(p.fichier.name)[1].lower() or ".pdf"
                fichier = f"factures/{(p.date_paiement or p.date or date(annee, 1, 1)):%Y-%m-%d}_{_nom(p.fournisseur or p.libelle)}_{p.pk}{ext}"
                try:
                    with p.fichier.open("rb") as f:
                        z.writestr(fichier, f.read())
                except (OSError, ValueError):
                    fichier, manquants = "(fichier introuvable)", manquants + 1
            tableau.append([p.date and f"{p.date:%d/%m/%Y}", p.date_paiement and f"{p.date_paiement:%d/%m/%Y}", p.bien.nom,
                            p.fournisseur, p.libelle, p.get_ligne_display() if p.ligne else "", p.get_rubrique_display() if p.rubrique else "",
                            _montant(p.montant), fichier])
        z.writestr("factures.csv", _csv(tableau))
        att = AttestationPret.objects.filter(pret__bien__in=dossiers.biens(dossier), annee=annee).select_related("pret", "pret__bien")
        z.writestr("attestations_emprunt.csv", _csv([["Prêt", "Bien", "Année", "Intérêts", "Assurance et frais"]]
                                                    + [[str(a.pret), a.pret.bien.nom if a.pret.bien_id else "", a.annee,
                                                        "Non disponible" if a.non_disponible else _montant(a.interets),
                                                        "" if a.non_disponible else _montant(a.assurance)] for a in att]))
        nb_lignes = 0
        if comptes:
            rel = [["Compte", "Date", "Libellé", "Montant", "Statut", "Rapprochée avec"]]
            for c in comptes:
                for l in c.lignes.filter(date__year=annee).select_related("piece", "pret", "bien").order_by("date", "pk"):
                    avec = l.piece and (l.piece.fournisseur or l.piece.libelle) or (str(l.pret) if l.pret_id else "") or (l.bien.nom if l.bien_id else "")
                    rel.append([c.nom, f"{l.date:%d/%m/%Y}", l.libelle, _montant(l.montant), l.get_statut_display(), avec or ""])
                    nb_lignes += 1
            z.writestr("releve_bancaire.csv", _csv(rel))
        lignes, _ = dossiers.apercu(dossier, annee)
        z.writestr("apercu_declaration.csv", _csv([[dossier["cerfa"], annee]] + [[l, _montant(m)] for l, m, _ in lignes]))
        st = statut(dossier, annee)
        z.writestr("LISEZMOI.txt", "\n".join([
            f"{dossier['titre']} · {dossier['cerfa']} · revenus {annee}",
            f"Archive créée le {timezone.localdate():%d/%m/%Y} · état : {st['libelle']}",
            "",
            f"factures.csv : {pieces.count()} facture(s) de l'année, avec le nom du fichier joint dans le dossier factures/",
            f"releve_bancaire.csv : {nb_lignes} ligne(s) de relevé" if comptes else "Pas de compte bancaire rattaché à ce dossier.",
            "attestations_emprunt.csv : intérêts et assurance repris des attestations de la banque",
            "apercu_declaration.csv : lignes clés de la déclaration",
        ] + ([f"Attention : {manquants} fichier(s) de facture introuvable(s) sur le serveur."] if manquants else [])) + "\n")
    return f"{_nom(dossier['titre'])}_{dossier['formulaire']}_{annee}.zip", tampon.getvalue()
