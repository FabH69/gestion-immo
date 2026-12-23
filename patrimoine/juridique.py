"""Juridique des sociétés (SARL de famille, SCI) : assemblée annuelle d'approbation des comptes et documents Word à relire
puis signer — rapport de gestion, convocation, texte des résolutions, feuille de présence, procès-verbal d'approbation et
d'affectation, procès-verbal de poursuite de l'activité (capitaux propres inférieurs à la moitié du capital, SARL :
art. L. 223-42 du Code de commerce) — et le calendrier de l'année avec les formalités.

Les chiffres viennent de la plaquette des comptes (sociétés qui ont un bilan) ou de la 2072 (SCI à l'IR)."""
from datetime import date, timedelta
from decimal import Decimal

from . import docx_simple, dossiers, plaquette as pq
from .models import ClotureExercice, Proprietaire

ZERO = Decimal("0.00")
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

DOCUMENTS = [
    ("rapport", "Rapport de gestion du gérant", "Activité, résultats, situation financière, affectation proposée et perspectives."),
    ("convocation", "Convocation des associés", "Une lettre par associé, à envoyer au moins 15 jours avant l'assemblée avec les comptes, "
                                                "le rapport de gestion et le texte des résolutions."),
    ("resolutions", "Texte des résolutions", "Les projets de résolutions joints à la convocation."),
    ("presence", "Feuille de présence", "Associés présents ou représentés, nombre de parts, signatures."),
    ("pv_ago", "Procès-verbal d'approbation des comptes et d'affectation", "À recopier ou coller dans le registre des décisions, "
                                                                         "puis à déposer au greffe avec les comptes (SARL)."),
    ("pv_poursuite", "Procès-verbal de poursuite de l'activité", "Capitaux propres inférieurs à la moitié du capital (SARL, art. L. 223-42) : "
                                                                  "décision de ne pas dissoudre, à publier."),
]


def fr(v, dec=2):
    v = Decimal(v or 0).quantize(Decimal("0.01") if dec else Decimal(1))
    t = f"{abs(v):,.{dec}f}".replace(",", " ").replace(".", ",")
    return ("−" if v < 0 else "") + t + " €"


def date_fr(d):
    return f"{d.day}{'er' if d.day == 1 else ''} {MOIS[d.month - 1]} {d.year}" if d else "…"


def societes():
    """Dossiers des sociétés : récapitulatif société (bilan) et SCI à l'IR (2072)."""
    return [d for d in dossiers.tous() if d["proprietaire"] is not None and d["formulaire"] in ("societe", "2072")
            and d["proprietaire"].type != Proprietaire.Type.NOM_PROPRE]


def est_sarl(dossier):
    return dossier["proprietaire"].type == Proprietaire.Type.SARL_FAMILLE


def donnees(dossier, annee):
    p = dossier["proprietaire"]
    c = ClotureExercice.objects.filter(dossier=dossier["code"], annee=annee).first() or ClotureExercice(dossier=dossier["code"], annee=annee)
    associes = list(p.associes.all())
    d = {"dossier": dossier, "annee": annee, "p": p, "cloture": c, "associes": associes, "sarl": est_sarl(dossier),
         "forme": "société à responsabilité limitée" if est_sarl(dossier) else "société civile",
         "siege": " ".join(x for x in (p.adresse, p.code_postal, p.ville) if x) or "…",
         "gerant": p.representant or "le gérant", "biens": list(dossiers.biens(dossier, annee)), "calc": None}
    if dossier["formulaire"] == "societe":
        calc = pq.calculer(dossier, annee)
        b, t = calc["bilan"], calc["t"]
        d.update({"calc": calc, "ca": t["ca"], "ca1": calc["t1"]["ca"], "resultat": t["resultat"] if b["source"] != "arrete" else b["resultat"],
                  "resultat1": calc["t1"]["resultat"], "ebe": t["ebe"], "total_bilan": b["total_actif"],
                  "capitaux_propres": b["capitaux_propres"], "capital": b["capital_social"],
                  "emprunts": sum((x["montant"] for x in b["postes"]["emprunts"]), ZERO),
                  "tresorerie": sum((x["montant"] for x in b["postes"]["tresorerie"]), ZERO),
                  "affectation": calc["affectation"], "alerte": calc["alerte_capitaux"], "fiscal": calc["fisc"]["fiscal"],
                  "ir": calc["fisc"]["ir"]})
    else:  # SCI à l'IR : résultat foncier de la 2072
        _, resultat = dossiers.apercu(dossier, annee)
        _, resultat1 = dossiers.apercu(dossier, annee - 1)
        d.update({"ca": None, "ca1": None, "resultat": resultat or ZERO, "resultat1": resultat1 or ZERO, "ebe": None,
                  "total_bilan": None, "capitaux_propres": None, "capital": None, "emprunts": None, "tresorerie": None,
                  "affectation": None, "alerte": None, "fiscal": resultat or ZERO, "ir": True})
    d["date_ag"] = c.date_ag or date(annee + 1, 6, 15)
    d["lieu"] = c.lieu_ag or f"au siège social, {d['siege']}"
    d["heure"] = c.heure_ag or "10 h"
    d["president"] = c.president or d["gerant"]
    return d


def calendrier(d):
    """Échéances de l'année qui suit la clôture du 31/12."""
    a = d["annee"]
    ag = d["date_ag"]
    lignes = [(date(a, 12, 31), "Clôture de l'exercice", ""),
              (date(a + 1, 5, 19), "Liasse 2031 / 2033 en EFI" if d["dossier"]["formulaire"] == "societe" else "Déclaration 2072",
               "date exacte publiée chaque année (mi-mai)"),
              (ag - timedelta(days=15), "Envoi de la convocation, des comptes, du rapport de gestion et du texte des résolutions",
               "au moins 15 jours avant l'assemblée (lettre recommandée pour une SARL)"),
              (ag, "Assemblée d'approbation des comptes", f"au plus tard le 30 juin {a + 1} (6 mois après la clôture)")]
    if d["sarl"]:
        lignes.append((ag + timedelta(days=30), "Dépôt des comptes annuels et du PV d'affectation au greffe",
                       "1 mois après l'assemblée (2 mois en ligne sur le guichet unique) ; déclaration de confidentialité possible"))
        if d["alerte"]:
            lignes.append((ag + timedelta(days=120), "Décision sur la poursuite de l'activité (art. L. 223-42)",
                           "4 mois après l'approbation des comptes, puis annonce légale et dépôt au greffe"))
            lignes.append((date(a + 3, 12, 31), "Capitaux propres revenus à la moitié du capital au moins",
                           "sinon réduction du capital ; régularisation possible par bénéfices, augmentation de capital ou incorporation de comptes courants"))
    lignes.append((date(a + 1, 12, 15), "CFE", "paiement en ligne"))
    return sorted(lignes, key=lambda x: x[0])


# --- documents ---------------------------------------------------------------------------------------------------------
def _entete(d):
    p = d["p"]
    lignes = [p.nom, d["forme"].capitalize() + (f" au capital de {fr(d['capital'])}" if d["capital"] else ""),
              f"Siège social : {d['siege']}"]
    if p.rcs:
        lignes.append(p.rcs)
    return [("sous_titre", "\n".join(lignes))]


def _parts(a):
    return f"{a.parts} %" if a.parts is not None else "…"


def _affectation_texte(d):
    a, r = d["affectation"], d["resultat"]
    if a is None:
        return [f"L'assemblée constate que le résultat de l'exercice ({fr(r)}) revient aux associés en proportion de leurs droits, "
                f"chacun le déclarant pour sa part."]
    if r < 0:
        return [f"L'assemblée décide d'affecter la perte de l'exercice, soit {fr(r)}, en totalité au compte « Report à nouveau »."]
    out = [f"L'assemblée décide d'affecter le bénéfice de l'exercice, soit {fr(r)}, de la manière suivante :"]
    items = [(a["reserve_legale"], "à la réserve légale"), (a["reserves"], "aux autres réserves"),
             (a["distribution"], "aux associés, à titre de dividendes, en proportion de leurs parts"),
             (a["report_a_nouveau"], "au compte « Report à nouveau »")]
    return out + [("liste", [f"{fr(m)} {lib}" for m, lib in items if m])]


def _paragraphes(blocs):
    out = []
    for x in blocs:
        out.append(x if isinstance(x, tuple) else ("p", x))
    return out


def _resolutions(d):
    a, c = d["annee"], d["cloture"]
    res = [("Première résolution – Approbation des comptes",
            [f"L'assemblée, après avoir entendu la lecture du rapport de gestion du gérant, approuve les comptes de l'exercice clos le "
             f"31 décembre {a} tels qu'ils lui ont été présentés" + (f", qui font apparaître un résultat de {fr(d['resultat'])}" if d["resultat"] is not None else "")
             + ", ainsi que les opérations traduites dans ces comptes ou résumées dans ce rapport."]),
           ("Deuxième résolution – Affectation du résultat", _affectation_texte(d))]
    n = 3
    if c.quitus:
        res.append((f"{_rang(n)} résolution – Quitus au gérant",
                    [f"L'assemblée donne quitus entier et sans réserve au gérant, {d['gerant']}, pour sa gestion pendant l'exercice clos le 31 décembre {a}."]))
        n += 1
    if d["sarl"]:
        conv = (c.conventions or "").strip()
        res.append((f"{_rang(n)} résolution – Conventions réglementées",
                    [f"L'assemblée prend acte des conventions visées à l'article L. 223-19 du Code de commerce : {conv}, et les approuve, "
                     "le ou les associés intéressés ne prenant pas part au vote." if conv else
                     "L'assemblée prend acte qu'aucune convention visée à l'article L. 223-19 du Code de commerce n'a été conclue au cours de l'exercice."]))
        n += 1
    res.append((f"{_rang(n)} résolution – Pouvoirs",
                ["L'assemblée donne tous pouvoirs au porteur d'un original, d'une copie ou d'un extrait du présent procès-verbal pour "
                 "accomplir les formalités de dépôt et de publicité."]))
    return res


def _rang(n):
    return ["", "Première", "Deuxième", "Troisième", "Quatrième", "Cinquième", "Sixième", "Septième"][n] if n < 8 else f"{n}e"


def rapport(d):
    a = d["annee"]
    b = [("titre", "Rapport de gestion du gérant"), *_entete(d),
         ("sous_titre", f"Assemblée générale ordinaire du {date_fr(d['date_ag'])} – exercice clos le 31 décembre {a}"),
         ("p", "Mesdames, Messieurs les associés,"),
         ("p", f"Nous vous avons réunis pour vous rendre compte de l'activité de la société pendant l'exercice clos le 31 décembre {a}, "
               "et soumettre à votre approbation les comptes de cet exercice et l'affectation du résultat."),
         ("h1", "1. Activité de la société"),
         ("p", "La société a pour activité la location de biens immobiliers : " + (", ".join(x.nom for x in d["biens"]) or "…") + ".")]
    if d["ca"] is not None:
        evol = f", contre {fr(d['ca1'])} en {a - 1}" if d["ca1"] else ""
        b.append(("p", f"Les loyers encaissés s'élèvent à {fr(d['ca'])}{evol}."))
    b.append(("h1", "2. Résultats"))
    lignes = [["", str(a), str(a - 1)]]
    if d["ca"] is not None:
        t, t1 = d["calc"]["t"], d["calc"]["t1"]
        for lib, k in (("Chiffre d'affaires", "ca"), ("Excédent brut d'exploitation", "ebe"), ("Dotations aux amortissements", "dotations"),
                       ("Charges financières", "financieres"), ("Résultat de l'exercice", "resultat")):
            lignes.append([lib, fr(t[k]), fr(t1[k])])
        lignes[-1][1] = fr(d["resultat"])
    else:
        lignes.append(["Résultat foncier (2072)", fr(d["resultat"]), fr(d["resultat1"])])
    b.append(("tableau", lignes))
    if d["ir"]:
        b.append(("p", f"La société étant soumise à l'impôt sur le revenu, son résultat fiscal ({fr(d['fiscal'])}) est imposé chez les "
                       "associés, chacun pour sa part."))
    if d["total_bilan"] is not None:
        b += [("h1", "3. Situation financière au 31 décembre " + str(a)),
              ("tableau", [["Poste", "Montant"], ["Total du bilan", fr(d["total_bilan"])], ["Capitaux propres", fr(d["capitaux_propres"])],
                           ["Emprunts (capital restant dû)", fr(d["emprunts"])], ["Trésorerie", fr(d["tresorerie"])]])]
        if d["alerte"]:
            b.append(("p", f"Les capitaux propres ({fr(d['capitaux_propres'])}) sont inférieurs à la moitié du capital social. "
                           "Conformément à l'article L. 223-42 du Code de commerce, les associés devront décider, dans les quatre mois "
                           "qui suivent l'approbation des comptes, s'il y a lieu à dissolution anticipée de la société. Nous vous proposerons "
                           "de poursuivre l'activité."))
    b += [("h1", ("4" if d["total_bilan"] is not None else "3") + ". Affectation du résultat"), *_paragraphes(_affectation_texte(d)),
          ("p", "Aucun dividende n'a été distribué au titre des trois exercices précédents (art. 243 bis du CGI)."
                if d["affectation"] and not d["ir"] else "")]
    faits = (d["cloture"].faits_marquants or "").strip()
    b += [("h1", "Faits marquants, événements depuis la clôture et perspectives"),
          ("p", faits or "Aucun événement important n'est survenu depuis la clôture de l'exercice. La société poursuit la location de ses biens.")]
    if d["sarl"]:
        conv = (d["cloture"].conventions or "").strip()
        b += [("h1", "Conventions réglementées (art. L. 223-19)"),
              ("p", conv or "Aucune convention n'a été conclue entre la société et l'un de ses gérants ou associés au cours de l'exercice.")]
    b += [("p", "Nous vous invitons à approuver les résolutions qui vous sont soumises."),
          ("p", f"Fait à …, le {date_fr(d['date_ag'] - timedelta(days=16))}"), ("signatures", [f"Le gérant\n{d['gerant']}"])]
    return docx_simple.document([x for x in b if x[1] != ""])


def convocation(d):
    a = d["annee"]
    blocs = []
    for i, x in enumerate(d["associes"] or [None]):
        if i:
            blocs.append(("saut", None))
        blocs += [*_entete(d), ("p", f"À : {x.nom if x else '…'}"),
                  ("p", "Lettre recommandée avec accusé de réception" if d["sarl"] else "Lettre simple ou remise en main propre"),
                  ("gras", f"Objet : convocation à l'assemblée générale ordinaire annuelle – exercice {a}"),
                  ("p", "Madame, Monsieur,"),
                  ("p", f"Vous êtes convoqué(e) à l'assemblée générale ordinaire des associés de {d['p'].nom} qui se tiendra le "
                        f"{date_fr(d['date_ag'])} à {d['heure']}, {d['lieu']}, à l'effet de délibérer sur l'ordre du jour suivant :"),
                  ("liste", _ordre_du_jour(d)),
                  ("p", "Vous trouverez joints à cette lettre : les comptes annuels de l'exercice, le rapport de gestion du gérant et le texte "
                        "des projets de résolutions. Vous pouvez vous faire représenter par votre conjoint ou par un autre associé, au moyen "
                        "d'un pouvoir écrit."),
                  ("p", "Veuillez agréer, Madame, Monsieur, l'expression de mes salutations distinguées."),
                  ("p", f"Le {date_fr(d['date_ag'] - timedelta(days=16))}"), ("signatures", [f"Le gérant\n{d['gerant']}"])]
    return docx_simple.document(blocs)


def _ordre_du_jour(d):
    a = d["annee"]
    o = ["Rapport de gestion du gérant sur l'exercice clos le 31 décembre " + str(a),
         "Approbation des comptes de l'exercice", "Affectation du résultat"]
    if d["cloture"].quitus:
        o.append("Quitus au gérant")
    if d["sarl"]:
        o.append("Conventions visées à l'article L. 223-19 du Code de commerce")
    o.append("Pouvoirs pour les formalités")
    return o


def resolutions(d):
    blocs = [("titre", "Texte des projets de résolutions"), *_entete(d),
             ("sous_titre", f"Assemblée générale ordinaire du {date_fr(d['date_ag'])}")]
    for titre, corps in _resolutions(d):
        blocs += [("h1", titre), *_paragraphes(corps)]
    return docx_simple.document(blocs)


def presence(d):
    lignes = [["Associé", "Parts", "Présent ou représenté par", "Signature"]]
    lignes += [[x.nom, _parts(x), "", ""] for x in d["associes"]] or [["", "", "", ""]]
    lignes.append(["Total", f"{sum((x.parts or 0) for x in d['associes'])} %", "", ""])
    blocs = [("titre", "Feuille de présence"), *_entete(d),
             ("sous_titre", f"Assemblée générale du {date_fr(d['date_ag'])} à {d['heure']}, {d['lieu']}"),
             ("tableau", lignes),
             ("p", "Certifiée exacte par le président de séance."), ("signatures", [f"Le président de séance\n{d['president']}"])]
    return docx_simple.document(blocs)


def _presents(d):
    if not d["associes"]:
        return [("p", "Sont présents ou représentés : …")]
    total = sum((x.parts or 0) for x in d["associes"])
    return [("p", "Sont présents ou représentés :"), ("liste", [f"{x.nom}, titulaire de {_parts(x)} des parts" for x in d["associes"]]),
            ("p", f"soit {total} % des parts sociales. L'assemblée peut valablement délibérer.")]


def pv_ago(d):
    a = d["annee"]
    blocs = [("titre", "Procès-verbal de l'assemblée générale ordinaire"), *_entete(d),
             ("sous_titre", f"Séance du {date_fr(d['date_ag'])}"),
             ("p", f"Le {date_fr(d['date_ag'])}, à {d['heure']}, les associés de {d['p'].nom} se sont réunis en assemblée générale ordinaire, "
                   f"{d['lieu']}, sur convocation du gérant."), *_presents(d),
             ("p", f"L'assemblée est présidée par {d['president']}."),
             ("p", "Le président rappelle que les comptes annuels, le rapport de gestion et le texte des résolutions ont été adressés aux "
                   "associés au moins quinze jours avant l'assemblée, et que ces documents ont été tenus à leur disposition au siège."),
             ("p", "Ordre du jour :"), ("liste", _ordre_du_jour(d)),
             ("p", "Le président donne lecture du rapport de gestion. Après discussion, il met aux voix les résolutions suivantes :")]
    for titre, corps in _resolutions(d):
        blocs += [("h1", titre), *_paragraphes(corps), ("italique", "Cette résolution est adoptée à l'unanimité des associés présents ou représentés.")]
    blocs += [("p", "L'ordre du jour étant épuisé, la séance est levée. De tout ce qui précède, il a été dressé le présent procès-verbal, "
                    "signé par le président de séance et le gérant, et reporté sur le registre des décisions."),
              ("signatures", [f"Le président de séance\n{d['president']}", f"Le gérant\n{d['gerant']}"])]
    return docx_simple.document(blocs)


def pv_poursuite(d):
    a, c = d["annee"], d["cloture"]
    jour = c.date_poursuite or d["date_ag"]
    cap = d["capitaux_propres"]
    blocs = [("titre", "Procès-verbal de l'assemblée générale extraordinaire"), *_entete(d),
             ("sous_titre", f"Séance du {date_fr(jour)} – poursuite de l'activité (art. L. 223-42 du Code de commerce)"),
             ("p", f"Le {date_fr(jour)}, à {d['heure']}, les associés de {d['p'].nom} se sont réunis en assemblée générale extraordinaire, "
                   f"{d['lieu']}, sur convocation du gérant."), *_presents(d),
             ("p", "Les associés présents ou représentés détenant plus du quart des parts sociales, l'assemblée peut valablement délibérer. "
                   f"Elle est présidée par {d['president']}."),
             ("p", "Ordre du jour : décision à prendre en application de l'article L. 223-42 du Code de commerce ; pouvoirs pour les formalités."),
             ("p", f"Le président expose que les comptes de l'exercice clos le 31 décembre {a}, approuvés le {date_fr(d['date_ag'])}, "
                   f"font apparaître des capitaux propres de {fr(cap)}, inférieurs à la moitié du capital social de {fr(d['capital'])}, "
                   "du fait des pertes constatées. Il appartient aux associés de décider s'il y a lieu à dissolution anticipée de la société."),
             ("h1", "Première résolution – Poursuite de l'activité"),
             ("p", "L'assemblée, après avoir entendu l'exposé du président et pris connaissance des comptes, décide, en application de "
                   "l'article L. 223-42 du Code de commerce, qu'il n'y a pas lieu de prononcer la dissolution anticipée de la société, "
                   "et de poursuivre son activité."),
             ("p", f"Elle prend acte que la société devra, au plus tard à la clôture du deuxième exercice suivant celui au cours duquel la "
                   f"perte a été constatée (approbation des comptes en {a + 1}), soit au 31 décembre {a + 3}, avoir reconstitué ses capitaux propres à hauteur de la moitié au moins "
                   "du capital social ou, à défaut, réduire son capital d'un montant au moins égal à celui des pertes qui n'ont pu être imputées "
                   "sur les réserves."),
             ("italique", "Cette résolution, mise aux voix, est adoptée à la majorité des deux tiers au moins des parts détenues par les associés "
                          "présents ou représentés (à l'unanimité)."),
             ("h1", "Deuxième résolution – Pouvoirs"),
             ("p", "L'assemblée donne tous pouvoirs au porteur d'un original, d'une copie ou d'un extrait du présent procès-verbal pour accomplir "
                   "les formalités de publicité : insertion dans un journal d'annonces légales, dépôt au greffe du tribunal de commerce et "
                   "inscription au registre du commerce et des sociétés."),
             ("italique", "Cette résolution est adoptée à l'unanimité des associés présents ou représentés."),
             ("p", "L'ordre du jour étant épuisé, la séance est levée. De tout ce qui précède, il a été dressé le présent procès-verbal, signé "
                   "par le président de séance et le gérant, et reporté sur le registre des décisions."),
             ("signatures", [f"Le président de séance\n{d['president']}", f"Le gérant\n{d['gerant']}"])]
    return docx_simple.document(blocs)


GENERATEURS = {"rapport": rapport, "convocation": convocation, "resolutions": resolutions, "presence": presence, "pv_ago": pv_ago,
               "pv_poursuite": pv_poursuite}
