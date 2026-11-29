"""Contrôle du solde d'un compte bancaire par année, verrouillage de la saisie d'une année et reprise du solde au bilan.
Toutes les données sont fictives."""
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile

from . import rapprochement, soldes
from .models import Bien, CompteBancaire, Echeance, ExerciceBancaire, ImportReleve, LigneReleve, Lot, Proprietaire, Versement
from .test_banque import Base

D = Decimal


class SoldeBase(Base):
    def releve(self, debut, fin, solde_debut, solde_fin, nom="releve.ofx", compte=None):
        return ImportReleve.objects.create(compte=compte or self.compte, fichier=nom, format="OFX", date_debut=debut, date_fin=fin,
                                           solde_debut=D(solde_debut), solde_fin=D(solde_fin))

    def annee_2025(self):
        """Relevés de 2025 : 1 000 € au début, +840 −86,40, 1 753,60 à la fin."""
        self.releve(date(2025, 1, 6), date(2025, 12, 15), "1000", "1753.60")
        self.ligne("VIR DURAND", "840", date(2025, 1, 6))
        self.ligne("PRLV EDF", "-86.40", date(2025, 12, 15))


class ControleTests(SoldeBase):
    def test_releve_ecart_nul_et_solde_repris_l_annee_suivante(self):
        self.annee_2025()
        c = soldes.controle(self.compte, 2025)
        self.assertEqual((c.source, c.initial, c.mouvements, c.banque, c.ecart), ("releve", D("1000"), D("753.60"), D("1753.60"), 0))
        self.assertEqual(c.etat, ("ok", "Solde vérifié"))
        suivante = soldes.controle(self.compte, 2026)
        self.assertEqual(suivante.initial, D("1753.60"))
        self.assertTrue(suivante.initial_reprise)
        self.assertIn("31/12/2025", suivante.origine_initial)

    def test_ligne_manquante_donne_un_ecart(self):
        self.releve(date(2025, 1, 6), date(2025, 12, 15), "1000", "1800")
        self.ligne("VIR DURAND", "840", date(2025, 1, 6))
        c = soldes.controle(self.compte, 2025)
        self.assertEqual(c.ecart, D("-40"))
        self.assertEqual(c.etat[0], "ko")

    def test_releve_a_cheval_ramene_au_31_12(self):
        self.releve(date(2025, 1, 6), date(2026, 1, 10), "1000", "1700")
        self.ligne("VIR DURAND", "840", date(2025, 1, 6))
        self.ligne("PRLV EDF", "-140", date(2026, 1, 10))
        c = soldes.controle(self.compte, 2025)
        self.assertEqual((c.banque, c.ecart), (D("1840"), 0))  # 1 700 au 10/01/2026, moins la ligne de janvier

    def test_saisie_soldes_a_la_main_et_mouvements_saisis(self):
        self.compte.mode = CompteBancaire.Mode.SAISIE
        self.compte.save()
        Versement.objects.create(bail=self.bail, date=date(2026, 10, 5), montant=D("840"))
        r = self.client.post(f"/comptabilite/compte/{self.compte.pk}/2026/", {"action": "soldes", "solde_initial": "1 000,00",
                                                                               "solde_final": "1 800"}, follow=True)
        self.assertContains(r, "Soldes enregistrés")
        self.assertContains(r, "Loyers reçus (hors agence)")
        c = soldes.controle(self.compte, 2026)
        self.assertEqual((c.source, c.initial, c.mouvements, c.banque, c.ecart), ("saisie", D("1000"), D("840"), D("1800"), D("-40")))

    def test_solde_initial_non_saisissable_quand_repris(self):
        self.annee_2025()
        r = self.client.get(f"/comptabilite/compte/{self.compte.pk}/2026/")
        self.assertNotContains(r, 'name="solde_initial"')
        self.assertContains(r, "solde au 31/12/2025")

    def test_accueil_compta_parametres_montre_le_solde(self):
        self.annee_2025()
        r = self.client.get("/comptabilite/?annee=2025")
        self.assertContains(r, "Solde vérifié")
        self.assertContains(r, f"/comptabilite/compte/{self.compte.pk}/2025/")
        self.assertContains(r, "Contrôler et verrouiller")


class VerrouTests(SoldeBase):
    URL = "/loyers/releve-de-banque/"

    def verrouiller(self, annee=2025):
        return self.client.post(f"/comptabilite/compte/{self.compte.pk}/{annee}/", {"action": "verrouiller"}, follow=True)

    def test_verrouiller_puis_deverrouiller(self):
        r = self.verrouiller()
        self.assertContains(r, "Saisie 2025 du compte Compte SCI verrouillée")
        self.assertTrue(ExerciceBancaire.est_verrouillee(self.compte.pk, 2025))
        self.assertContains(self.client.get("/comptabilite/?annee=2025"), "🔒 2025 verrouillée")
        r = self.client.post(f"/comptabilite/compte/{self.compte.pk}/2025/", {"action": "deverrouiller"}, follow=True)
        self.assertContains(r, "déverrouillée")
        self.assertFalse(ExerciceBancaire.est_verrouillee(self.compte.pk, 2025))
        self.assertContains(r, "Historique : 2025 verrouillée le")

    def test_import_ecarte_les_lignes_de_l_annee_verrouillee(self):
        self.verrouiller()
        csv = b"Date;Libelle;Montant\n30/12/2025;VIR DURAND;840,00\n03/01/2026;PRLV EDF;-86,40\n"
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "importer", "fichier": SimpleUploadedFile("a.csv", csv)},
                             follow=True)
        self.assertContains(r, "1 ligne(s) de 2025 non importée(s)")
        self.assertEqual(list(LigneReleve.objects.values_list("date", flat=True)), [date(2026, 1, 3)])

    def test_rapprochement_et_derapprochement_refuses(self):
        l = self.ligne("VIR SEPA M DURAND JEAN", "840", date(2025, 11, 8))
        self.verrouiller()
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "valider", "ligne": l.pk}, follow=True)
        self.assertContains(r, "non modifiée")
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.A_TRAITER)
        self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "valider_sures"})
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.A_TRAITER)
        r = self.client.get(f"{self.URL}?compte={self.compte.pk}&onglet=toutes")
        self.assertContains(r, "Saisie verrouillée sur ce compte pour")

    def test_saisie_des_soldes_refusee_quand_verrouillee(self):
        self.verrouiller()
        r = self.client.post(f"/comptabilite/compte/{self.compte.pk}/2025/", {"action": "soldes", "solde_final": "5"}, follow=True)
        self.assertContains(r, "Soldes non modifiés")
        self.assertIsNone(ExerciceBancaire.objects.get().solde_final)

    def test_encaisser_le_mois_refuse_sur_compte_en_saisie_verrouille(self):
        self.compte.mode = CompteBancaire.Mode.SAISIE
        self.compte.save()
        self.verrouiller(2026)
        e = self.echeance(self.bail, 10)
        r = self.client.post("/loyers/encaisser-le-mois/?mois=2026-10", {"un": e.pk}, follow=True)
        self.assertContains(r, "non encaissé")
        self.assertFalse(Versement.objects.exists())

    def test_autre_compte_non_concerne(self):
        autre = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Autre", mode=CompteBancaire.Mode.RELEVE)
        self.verrouiller()
        imp, _ = rapprochement.importer(autre, "a.csv", b"Date;Libelle;Montant\n30/12/2025;VIR DURAND;840,00\n")
        self.assertEqual(imp.nb_nouvelles, 1)


class BilanTests(SoldeBase):
    def setUp(self):
        super().setUp()
        self.lmnp = Proprietaire.objects.create(nom="Moi", type=Proprietaire.Type.NOM_PROPRE)
        self.studio = Bien.objects.create(proprietaire=self.lmnp, nom="Studio", adresse="2 rue", code_postal="69000", ville="Lyon",
                                          regime_fiscal=Bien.RegimeFiscal.LMNP)
        Lot.objects.create(bien=self.studio, designation="Studio")
        self.cpt = CompteBancaire.objects.create(proprietaire=self.lmnp, nom="Compte LMNP", mode=CompteBancaire.Mode.SAISIE)
        ExerciceBancaire.objects.create(compte=self.cpt, annee=2025, solde_initial=D("500"), solde_final=D("2500"))

    def test_disponibilites_sur_le_dossier_lmnp(self):
        r = self.client.get("/comptabilite/dossier/2031/?annee=2025")
        self.assertContains(r, "Bilan au 31/12/2025 · Trésorerie")
        self.assertContains(r, "2033-A, ligne 084")
        self.assertContains(r, "Compte LMNP")
        self.assertContains(r, "500,00")

    def test_pas_de_bilan_pour_la_2072(self):
        from . import dossiers

        code = next(d["code"] for d in dossiers.tous() if d["formulaire"] == "2072")
        Bien.objects.filter(pk=self.bien.pk).update(regime_fiscal=Bien.RegimeFiscal.SCI_IR)
        r = self.client.get(f"/comptabilite/dossier/{code}/?annee=2025")
        self.assertNotContains(r, "Bilan au 31/12")

    def test_bilan_lmnp_2031(self):
        r = self.client.get("/lmnp/?annee=2025")
        self.assertContains(r, "Disponibilités (2033-A, ligne 084)")
        self.assertContains(r, "500,00")
