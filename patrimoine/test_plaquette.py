"""Plaquette des comptes, fiscalité (plafond des amortissements, liasse EFI), affectation du résultat et menu Juridique.
Données fictives, inspirées d'une SARL de famille à l'IR qui loue un local meublé."""
import io
import zipfile
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import dossiers, juridique, plaquette as pq
from .models import (Associe, Bien, ClotureExercice, EditionPlaquette, Immobilisation, LigneBilanOuverture, Lot, PieceComptable,
                     Proprietaire, ReportAmortissements)

D = Decimal
R = LigneBilanOuverture.Rubrique


class PlaquetteBase(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.sarl = Proprietaire.objects.create(nom="SARL Fictive", type=Proprietaire.Type.SARL_FAMILLE, representant="M. Paul Martin, gérant",
                                                adresse="1 rue de la Paix", code_postal="69000", ville="Lyon")
        self.bien = Bien.objects.create(proprietaire=self.sarl, nom="Le local", comptabilite="societe")
        self.lot = Lot.objects.create(bien=self.bien, designation="Local")
        Associe.objects.create(proprietaire=self.sarl, nom="Paul Martin", parts=D(60))
        Associe.objects.create(proprietaire=self.sarl, nom="Anne Martin", parts=D(40))
        self.code = f"societe-{self.sarl.pk}"
        self.dossier = dossiers.trouver(self.code)
        # immobilisations : 100 000 sur 25 ans et 7 000 de mobilier sur 7 ans, en service au 1/1/2025
        Immobilisation.objects.create(bien=self.bien, designation="Construction", categorie="gros_oeuvre", mise_en_service=date(2025, 1, 1),
                                      valeur=D(100000), duree=25)
        Immobilisation.objects.create(bien=self.bien, designation="Mobilier", categorie="mobilier", mise_en_service=date(2025, 1, 1),
                                      valeur=D(7000), duree=7)
        # bilan d'ouverture au 31/12/2024 : capital 1 000, emprunt 100 000, comptes courants 6 000 (pas de banque)
        for rub, lib, m in ((R.CAPITAUX, "Capital social", 1000), (R.EMPRUNTS, "Emprunt", 100000), (R.ASSOCIES, "Comptes courants", 6000)):
            LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=rub, libelle=lib, montant=D(m))

    def facture(self, rubrique, montant, jour=date(2025, 6, 1)):
        return PieceComptable.objects.create(bien=self.bien, rubrique=rubrique, montant=D(montant), date=jour, date_paiement=jour)


class CalculTests(PlaquetteBase):
    def test_resultat_par_postes_et_plafond_des_amortissements(self):
        self.facture("pno", "300")
        self.facture("interets_pret", "2000")
        self.facture("taxe_fonciere", "700")
        calc = pq.calculer(self.dossier, 2025)
        t = calc["t"]
        self.assertEqual((t["externes"], t["impots"], t["financieres"], t["dotations"]), (D(300), D(700), D(2000), D(5000)))
        self.assertEqual(t["resultat"], D(-8000))  # aucun loyer : −300 −700 −2 000 −5 000
        f = calc["fisc"]
        self.assertTrue(f["ir"])  # SARL de famille : impôt sur le revenu, plafond art. 39 C
        self.assertEqual((f["deduit"], f["ard_fin"], f["fiscal"]), (D(0), D(5000), D(-3000)))
        self.assertEqual([a["part"] for a in f["associes"]], [D(-1200), D(-1800)])  # Anne 40 %, Paul 60 %

    def test_ard_reportes_utilises_l_annee_suivante(self):
        ReportAmortissements.objects.create(dossier=self.code, annee=2025, montant=D(1000))
        f = pq.calculer(self.dossier, 2025)["fisc"]
        self.assertEqual((f["ard_debut"], f["ard_fin"]), (D(1000), D(6000)))

    def test_bilan_calcule_equilibre_par_les_comptes_courants(self):
        self.facture("pno", "300")
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertEqual(b["source"], "calcule")
        self.assertEqual(b["immo"]["net"], D(102000))  # 107 000 − 5 000
        self.assertEqual(b["ecart"], 0)
        self.assertEqual(b["resultat"], D(-5300))
        cca = sum(x["montant"] for x in b["postes"]["associes"])
        self.assertEqual(cca, D(102000) - D(1000) + D(5300) - D(100000))  # actif − capital − résultat − emprunt
        self.assertEqual(b["mouvement_associes"], cca - D(6000))

    def test_bilan_arrete_par_le_bilan_d_ouverture_suivant(self):
        for rub, lib, m in ((R.CAPITAUX, "Capital social", 1000), (R.CAPITAUX, "Résultat de l'exercice", -5000),
                            (R.EMPRUNTS, "Emprunt", 99000), (R.ASSOCIES, "Comptes courants", 6000), (R.TRESORERIE, "Banque", -1000)):
            LigneBilanOuverture.objects.create(dossier=self.code, annee=2026, rubrique=rub, libelle=lib, montant=D(m))
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertEqual((b["source"], b["resultat"], b["capitaux_propres"]), ("arrete", D(-5000), D(-4000)))
        self.assertEqual(b["ecart"], 0)  # 102 000 − 1 000 = −4 000 + 99 000 + 6 000

    def test_alerte_capitaux_propres_inferieurs_a_la_moitie_du_capital(self):
        calc = pq.calculer(self.dossier, 2025)
        self.assertIsNotNone(calc["alerte_capitaux"])  # perte de 5 000 pour 1 000 de capital

    def test_liasse_efi(self):
        calc = pq.calculer(self.dossier, 2025)
        cases = {l["case"]: l["montant"] for bloc in calc["liasse"] for l in bloc["lignes"]}
        self.assertEqual(cases["028"], D(107000))
        self.assertEqual(cases["030"], D(5000))
        self.assertEqual(cases["254"], D(5000))
        self.assertEqual(cases["318"], D(5000))  # amortissements non déductibles réintégrés
        self.assertEqual(cases["372"], D(0)) if "372" in cases else None
        self.assertIn("2031-bis – Répartition entre associés (quote-part non professionnelle)", [b["titre"] for b in calc["liasse"]])


class AffectationTests(PlaquetteBase):
    def test_perte_en_report_a_nouveau_puis_reprise_l_annee_suivante(self):
        self.facture("pno", "300")
        a = pq.calculer(self.dossier, 2025)["affectation"]
        self.assertEqual((a["report_a_nouveau"], a["validee"]), (D(-5300), False))
        r = self.client.post(f"/comptabilite/dossier/{self.code}/plaquette/?annee=2025", {"action": "affectation", "annee": "2025"}, follow=True)
        self.assertContains(r, "Affectation du résultat 2025 validée")
        b26 = pq.bilan(self.dossier, 2026)
        self.assertEqual(b26["report"], D(-5300))
        self.assertEqual(b26["ecart"], 0)

    def test_benefice_reserve_legale_5_pour_cent_plafonnee(self):
        a = pq.affectation_proposee(self.dossier, D(10000), D(1000), D(0), D(0))
        self.assertEqual((a["reserve_legale"], a["report_a_nouveau"]), (D(100), D(9900)))  # 10 % du capital au plus

    def test_lmnp_tout_au_compte_de_l_exploitant(self):
        a = pq.affectation_proposee({"formulaire": "2031", "code": "2031", "proprietaire": None}, D(-840), D(0), D(0), D(0))
        self.assertEqual(a["exploitant"], D(-840))

    def test_pas_de_reserve_sur_une_perte(self):
        r = self.client.post(f"/comptabilite/dossier/{self.code}/plaquette/?annee=2025",
                             {"action": "affectation", "annee": "2025", "reserve_legale": "50"}, follow=True)
        self.assertContains(r, "Rien n&#x27;a été enregistré")
        self.assertFalse(ClotureExercice.objects.filter(validee_le__isnull=False).exists())


class PagesTests(PlaquetteBase):
    def test_onglet_et_pdf_garde(self):
        r = self.client.get(f"/comptabilite/dossier/{self.code}/plaquette/?annee=2025")
        self.assertContains(r, "Plaquette des comptes 2025")
        self.assertContains(r, "Capitaux propres inférieurs à la moitié du capital")
        r = self.client.post(f"/comptabilite/dossier/{self.code}/plaquette/?annee=2025",
                             {"action": "editer", "annee": "2025", "partie_garde": "1", "partie_comptes": "1", "partie_annexe": "1",
                              "partie_fiscalite": "1", "partie_efi": "1", "commentaire": "Test"})
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertEqual(EditionPlaquette.objects.count(), 1)
        self.assertEqual(self.client.get(f"/comptabilite/plaquette/{EditionPlaquette.objects.get().pk}/").status_code, 200)

    def test_page_efi(self):
        r = self.client.get(f"/comptabilite/dossier/{self.code}/plaquette/efi/?annee=2025")
        self.assertContains(r, "2033-A")
        self.assertContains(r, "Copier")
        self.client.post(f"/comptabilite/dossier/{self.code}/plaquette/?annee=2025", {"action": "efi_fait", "annee": "2025"})
        self.assertIsNotNone(ClotureExercice.objects.get().efi_declaree_le)

    def test_onglet_dans_le_dossier(self):
        self.assertIn("plaquette", [o["code"] for o in dossiers.onglets(self.dossier, "accueil", 2025)])


class JuridiqueTests(PlaquetteBase):
    def texte(self, contenu):
        with zipfile.ZipFile(io.BytesIO(contenu)) as z:
            return z.read("word/document.xml").decode()

    def test_page_et_documents_word(self):
        r = self.client.get(f"/comptabilite/juridique/?dossier={self.code}&annee=2025")
        self.assertContains(r, "Procès-verbal de poursuite de l&#x27;activité")
        self.assertContains(r, "Calendrier")
        for doc in ("rapport", "convocation", "resolutions", "presence", "pv_ago", "pv_poursuite"):
            r = self.client.get(f"/comptabilite/juridique/document/{doc}/?dossier={self.code}&annee=2025")
            self.assertEqual(r.status_code, 200, doc)
            self.assertIn("SARL Fictive", self.texte(r.content), doc)
        pv = self.texte(self.client.get(f"/comptabilite/juridique/document/pv_ago/?dossier={self.code}&annee=2025").content)
        self.assertIn("Report à nouveau", pv)
        self.assertIn("Paul Martin, titulaire de 60", pv)
        poursuite = self.texte(self.client.get(f"/comptabilite/juridique/document/pv_poursuite/?dossier={self.code}&annee=2025").content)
        self.assertIn("L. 223-42", poursuite)

    def test_enregistrer_l_assemblee(self):
        self.client.post(f"/comptabilite/juridique/?dossier={self.code}&annee=2025",
                         {"dossier": self.code, "annee": "2025", "date_ag": "2026-06-10", "heure_ag": "18 h", "lieu_ag": "au siège",
                          "president": "Paul Martin", "quitus": "1", "conventions": ""})
        c = ClotureExercice.objects.get()
        self.assertEqual((c.date_ag, c.heure_ag), (date(2026, 6, 10), "18 h"))
        d = juridique.donnees(self.dossier, 2025)
        self.assertIn("10 juin 2026", self.texte(juridique.pv_ago(d)))

    def test_menu(self):
        r = self.client.get("/comptabilite/juridique/")
        self.assertContains(r, "SARL Fictive")


class AutresProduitsTests(PlaquetteBase):
    def test_aircover_autres_produits_et_interets_produits_financiers(self):
        self.facture("pno", "300")
        self.facture("indemnite_assur", "500")  # AirCover reçu après des dégâts : 758
        self.facture("produits_fin", "20")
        calc = pq.calculer(self.dossier, 2025)
        t = calc["t"]
        self.assertEqual((t["autres_produits"], t["produits_financiers"], t["produits_exploitation"]), (D(500), D(20), D(500)))
        self.assertEqual(t["resultat"], D(500 - 300 - 5000 + 20))
        cases = {l["case"]: l["montant"] for bloc in calc["liasse"] for l in bloc["lignes"]}
        self.assertEqual((cases["230"], cases["232"], cases["280"]), (D(500), D(500), D(20)))
        self.assertNotIn("indemnite_assur", [x["code"] for x in t["detail"]])  # pas dans les charges


class EngagementTests(PlaquetteBase):
    """SARL de famille (2031) : les charges comptent à la date de la facture, pas du paiement ; ce qui n'est pas payé au 31/12
    va en dettes ; les dépôts de garantie du bilan viennent des baux."""

    def test_facture_2024_payee_en_2025_hors_charges_2025(self):
        PieceComptable.objects.create(bien=self.bien, rubrique="comptable", montant=D(500), date=date(2024, 12, 20),
                                      date_paiement=date(2025, 1, 10))
        self.facture("pno", "300")
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["externes"], D(300))
        self.assertEqual(dossiers.pieces(self.dossier, 2025).count(), 1)

    def test_facture_de_decembre_payee_en_janvier_dans_les_dettes(self):
        PieceComptable.objects.create(bien=self.bien, rubrique="comptable", montant=D(600), date=date(2025, 12, 15),
                                      date_paiement=date(2026, 1, 5))
        calc = pq.calculer(self.dossier, 2025)
        self.assertEqual(calc["t"]["externes"], D(600))
        b = calc["bilan"]
        self.assertEqual(sum(x["montant"] for x in b["postes"]["dettes"]), D(600))
        self.assertEqual(b["ecart"], 0)

    def test_dettes_du_bilan_d_avant_soldees(self):
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=R.DETTES, libelle="Factures non parvenues",
                                           montant=D("1697.40"))
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertEqual(b["postes"]["dettes"], [])

    def test_depots_de_garantie_depuis_les_baux(self):
        from .models import Bail, MouvementDepot

        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2025, 3, 1), loyer_hc=D(1300))
        MouvementDepot.objects.create(bail=bail, date=date(2025, 3, 1), montant=D(2600))
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertEqual(sum(x["montant"] for x in b["postes"]["depots"]), D(2600))
        self.assertEqual(b["ecart"], 0)


# Tableau Caisse d'Épargne d'un prêt de 300 000 € en différé total (intérêts reportés puis ajoutés au capital le 05/06/2025) :
# (date, capital, intérêts, accessoires, capital restant dû, intérêts reportés)
TABLEAU_DIFFERE = [
    ("2024-05-22", "0", "0", "4050", "300000", "0"), ("2024-05-31", "0", "0", "402", "300000", "0"),
    ("2024-07-05", "0", "0", "78.12", "300000", "1056.80"), ("2024-08-05", "0", "0", "54.50", "300000", "2031.65"),
    ("2024-09-05", "0", "0", "54.50", "300000", "3007.50"), ("2024-10-05", "0", "0", "54.50", "300000", "4105.26"),
    ("2024-11-05", "0", "0", "54.50", "300000", "5207.22"), ("2024-12-05", "0", "0", "54.50", "300000", "6311.70"),
    ("2025-01-05", "0", "0", "54.50", "300000", "7489.20"), ("2025-02-05", "0", "0", "54.50", "300000", "8666.70"),
    ("2025-03-05", "0", "0", "54.50", "300000", "9844.20"), ("2025-04-05", "0", "0", "54.50", "300000", "11021.70"),
    ("2025-05-05", "0", "0", "54.50", "300000", "12199.20"), ("2025-06-05", "0", "0", "54.50", "313262.02", "114.68"),
    ("2025-07-05", "852.20", "1344.23", "54.50", "312409.82", "0"), ("2025-08-05", "855.54", "1226.21", "54.50", "311554.28", "0"),
    ("2025-09-05", "858.90", "1222.85", "54.50", "310695.38", "0"), ("2025-10-05", "862.27", "1219.48", "54.50", "309833.11", "0"),
    ("2025-11-05", "865.66", "1216.09", "54.50", "308967.45", "0"), ("2025-12-05", "869.05", "1212.70", "54.50", "308098.40", "0"),
]


class DiffereTests(PlaquetteBase):
    """Prêt en différé total : les intérêts sont une charge de l'année où ils courent (reportés puis capitalisés)."""

    def setUp(self):
        super().setUp()
        from .models import LigneEcheancier, Pret

        LigneBilanOuverture.objects.filter(dossier=self.code, rubrique=R.EMPRUNTS).delete()
        self.pret = Pret.objects.create(proprietaire=self.sarl, bien=self.bien, banque="Caisse d'Épargne", reference="861288E",
                                        montant=D(300000), taux=D("4.71"), duree_mois=240, date_premiere_echeance=date(2024, 5, 22))
        for i, (j, cap, intr, acc, rest, rep) in enumerate(TABLEAU_DIFFERE, 1):
            LigneEcheancier.objects.create(pret=self.pret, rang=i, date=date.fromisoformat(j), capital=D(cap), interets=D(intr),
                                           assurance=D(acc), restant=D(rest), interets_reportes=D(rep))

    def test_interets_de_l_annee_comme_le_comptable(self):
        par_an = {}
        for jour, m in self.pret.interets_courus():
            par_an[jour.year] = par_an.get(jour.year, D(0)) + m
        self.assertEqual(par_an, {2024: D("6311.70"), 2025: D("14391.88")})  # payés 7 441,56 + capitalisés 6 950,32
        t = pq.calculer(self.dossier, 2025)["t"]
        self.assertEqual(t["financieres"], D("14391.88"))
        self.assertEqual(t["externes"], 12 * D("54.50"))  # assurance emprunteur : 616, charges externes

    def test_bilan_emprunt_avec_interets_capitalises_et_courus(self):
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertEqual([x["montant"] for x in b["postes"]["emprunts"]], [D("308098.40")])
        self.assertEqual(self.pret.interets_reportes_au(date(2024, 12, 31)), D("6311.70"))

    def test_commande_remplit_les_reportes(self):
        import json
        from pathlib import Path

        from django.conf import settings

        from .management.commands.interets_reportes import appliquer

        self.pret.lignes.update(interets_reportes=0)
        donnees = json.loads((Path(settings.BASE_DIR) / "deploiement/reprise/h-invest-pret-interets-reportes.json").read_text("utf-8"))
        out = []
        courus = appliquer(donnees, enregistrer=False, sortie=out.append)
        self.assertEqual(courus[2025], D("14391.88"))
        self.assertFalse(self.pret.lignes.exclude(interets_reportes=0).exists())  # simulation
        appliquer(donnees, enregistrer=True, sortie=out.append)
        self.assertEqual(self.pret.lignes.get(date=date(2024, 12, 5)).interets_reportes, D("6311.70"))

    def test_lecture_colonne_reportes_caisse_d_epargne(self):
        from . import tableaux_amortissement as ta

        l = ta.lire_ligne("013 05/05/2025 54,50 0,00 0,00 54,50 300 000,00 12 199,20 0,00")
        self.assertEqual((l["restant"], l["reportes"]), (D("300000.00"), D("12199.20")))


class CreancesTests(PlaquetteBase):
    def test_loyer_de_decembre_paye_en_janvier(self):
        from .models import Bail, Echeance, Versement

        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2025, 1, 1), loyer_hc=D(800))
        dec = Echeance.objects.create(bail=bail, periode=date(2025, 12, 1), loyer_hc=D(800), date_exigibilite=date(2025, 12, 5))
        Versement.objects.create(bail=bail, date=date(2026, 1, 8), montant=D(800)).repartir([(dec, D(800))])
        calc = pq.calculer(self.dossier, 2025)
        self.assertEqual(calc["t"]["ca"], D(800))  # compte en 2025, mois loué
        self.assertEqual(sum(x["montant"] for x in calc["bilan"]["postes"]["creances"]), D(800))

    def test_reversement_conciergerie_de_decembre(self):
        from .models import EncaissementLCD

        self.lot.exploitation = "courte"
        self.lot.save()
        EncaissementLCD.objects.create(lot=self.lot, mois=date(2025, 12, 1), ca=D("1349"), menage=D("269.80"))
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=R.CREANCES, libelle="Acompte", montant=D(345))
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertEqual(sum(x["montant"] for x in b["postes"]["creances"]), D("1349"))
        self.assertEqual(sum(x["montant"] for x in b["postes"]["dettes"]), D("269.80"))
        self.assertEqual(b["ecart"], 0)


class SaisieIncompleteTests(PlaquetteBase):
    """Plaquette d'une année où des lignes du relevé ou des factures restent à saisir : alerte, lien, édition bloquée sauf
    « Éditer quand même un projet » (PDF marqué Provisoire)."""
    def setUp(self):
        super().setUp()
        from .models import CompteBancaire, LigneReleve

        self.url = f"/comptabilite/dossier/{self.code}/plaquette/?annee=2025"
        self.compte = CompteBancaire.objects.create(proprietaire=self.sarl, nom="Compte SARL", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)
        for i, (jour, lib, m) in enumerate(((date(2025, 3, 2), "VIR TRUST REI", "869.16"), (date(2025, 5, 4), "PRLV ENEDIS", "-418.68"),
                                           (date(2026, 1, 5), "PRLV ENEDIS", "-50"))):
            LigneReleve.objects.create(compte=self.compte, date=jour, libelle=lib, montant=D(m),
                                       empreinte=LigneReleve.calculer_empreinte(self.compte.pk, jour, D(m), lib, i))

    def editer(self, **extra):
        return self.client.post(self.url, {"action": "editer", "annee": "2025", "partie_garde": "1", "partie_comptes": "1", **extra})

    def test_alerte_avec_le_nombre_et_le_lien_vers_le_releve_de_l_annee(self):
        m = pq.calculer(self.dossier, 2025)["incomplet"]
        self.assertEqual((m["nb_lignes"], m["vide"]), (2, False))  # la ligne de 2026 ne compte pas
        r = self.client.get(self.url)
        self.assertContains(r, "Saisie incomplète pour 2025")
        self.assertContains(r, f"{reverse('releve_banque')}?compte={self.compte.pk}&amp;an=2025")
        self.assertContains(r, "2 lignes du relevé de banque 2025 pas encore saisies")
        self.assertContains(r, "Éditer quand même un projet")
        self.assertContains(self.client.get(f"/comptabilite/dossier/{self.code}/plaquette/efi/?annee=2025"), "Saisie incomplète pour 2025")

    def test_edition_bloquee_puis_projet_provisoire(self):
        r = self.editer()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(EditionPlaquette.objects.count(), 0)
        r = self.editer(quand_meme="1")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertEqual(EditionPlaquette.objects.count(), 1)

    def test_lignes_saisies_plus_d_alerte(self):
        from .models import LigneReleve

        LigneReleve.objects.filter(date__year=2025).update(statut=LigneReleve.Statut.IGNOREE)
        m = pq.calculer(self.dossier, 2025)["incomplet"]
        self.assertTrue(m["vide"])
        r = self.client.get(self.url)
        self.assertNotContains(r, "Saisie incomplète")
        self.assertEqual(self.editer()["Content-Type"], "application/pdf")

    def test_facture_a_classer_compte_aussi(self):
        from .models import LigneReleve

        LigneReleve.objects.all().delete()
        PieceComptable.objects.create(bien=self.bien, montant=D(100), date=date(2025, 6, 1))  # déposée, pas classée
        m = pq.incomplet(self.dossier, 2025)
        self.assertEqual((m["nb_lignes"], m["nb_factures"]), (0, 1))
        self.assertContains(self.client.get(self.url), "1 facture déposée pas encore classée")
        self.assertEqual(self.editer().status_code, 302)

    def test_premiere_annee_loyer_de_decembre_d_avant_recu_en_janvier(self):
        from .models import Bail, Echeance, Versement

        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.MEUBLE, date_debut=date(2024, 1, 1), loyer_hc=D(800))
        dec = Echeance.objects.create(bail=bail, periode=date(2024, 12, 1), loyer_hc=D(800), date_exigibilite=date(2024, 12, 5))
        Versement.objects.create(bail=bail, date=date(2025, 1, 8), montant=D(800)).repartir([(dec, D(800))])
        # 2025 = 1re année de l'appli (bilan d'ouverture 2025) : ce loyer n'est dans aucun bilan, il compte en 2025
        from . import lmnp

        self.assertEqual(sum(r["montant"] for r in lmnp._recettes_baux(self.lot, 2025) if "encaissés" in r["libelle"]), D(800))
        # 2026 sans bilan d'ouverture du comptable : le loyer de décembre 2025 reçu en janvier 2026 reste en 2025 (créance)
        dec25 = Echeance.objects.create(bail=bail, periode=date(2025, 12, 1), loyer_hc=D(800), date_exigibilite=date(2025, 12, 5))
        Versement.objects.create(bail=bail, date=date(2026, 1, 8), montant=D(800)).repartir([(dec25, D(800))])
        self.assertFalse(any("encaissés" in r["libelle"] for r in lmnp._recettes_baux(self.lot, 2026)))
        # bilan d'ouverture 2026 repris du comptable (sans cette créance) : il compte en 2026
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2026, rubrique=R.CAPITAUX, libelle="Capital", montant=D(1000))
        self.assertEqual(sum(r["montant"] for r in lmnp._recettes_baux(self.lot, 2026) if "encaissés" in r["libelle"]), D(800))


class ExtourneFnpTests(PlaquetteBase):
    def test_facture_non_parvenue_du_bilan_d_ouverture_pas_comptee_deux_fois(self):
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=R.DETTES,
                                           libelle="408100 Fournisseurs – factures non parvenues", montant=D(500))
        self.facture("comptable", "600", jour=date(2025, 3, 10))  # honoraires 2024 facturés en 2025
        t = pq.calculer(self.dossier, 2025)["t"]
        self.assertEqual(t["externes"], D(100))
        self.assertIn("extourne_fnp", [x["code"] for x in t["detail"]])
        self.assertEqual(pq.calculer(self.dossier, 2025)["bilan"]["ecart"], 0)

    def test_dette_fournisseur_ordinaire_pas_extournee(self):
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=R.DETTES, libelle="401 Fournisseurs", montant=D(500))
        self.facture("comptable", "600", jour=date(2025, 3, 10))
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["externes"], D(600))


class AjustementTests(PlaquetteBase):
    def test_ajustements_calent_le_resultat_sur_le_comptable(self):
        from .management.commands.ajuster_sur_plaquette import ajuster
        from .models import AjustementComptable

        self.facture("taxe_fonciere", "890")
        donnees = {"societe": "Fictive", "comptable": "Cabinet 2025", "annee": 2025, "ajustements_exclus": ["dotations", "resultat"],
                   "resultat": {"impots": ["Impôts et taxes", "1189.08"], "ca": ["CA", "500.00"], "dotations": ["Dotations", "1"]}}
        out = []
        ajuster(donnees, enregistrer=False, sortie=out.append)
        self.assertFalse(AjustementComptable.objects.exists())
        ajuster(donnees, enregistrer=True, sortie=out.append)
        ajuster(donnees, enregistrer=True, sortie=out.append)  # relancé : remplace, ne cumule pas
        self.assertEqual(sorted((a.poste, a.montant) for a in AjustementComptable.objects.all()), [("ca", D(500)), ("impots", D("299.08"))])
        calc = pq.calculer(self.dossier, 2025)
        t = calc["t"]
        self.assertEqual((t["impots"], t["ca"], t["dotations"]), (D("1189.08"), D(500), D(5000)))
        self.assertIn("Ajustement selon le comptable – écart avec la plaquette Cabinet 2025", [x["libelle"] for x in t["detail"]])
        self.assertEqual(calc["bilan"]["ecart"], 0)

    def test_ligne_408_de_la_conciergerie_pas_extournee(self):
        LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique=R.DETTES,
                                           libelle="408100 Conciergerie : ménage de décembre à payer", montant=D("269.80"))
        self.facture("comptable", "600", jour=date(2025, 3, 10))
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["externes"], D(600))
