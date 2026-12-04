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
