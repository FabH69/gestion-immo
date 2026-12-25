"""Contrôle du solde d'un compte bancaire par année, verrouillage de la saisie d'une année et reprise du solde au bilan.
Toutes les données sont fictives."""
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile

from . import rapprochement, soldes
from .models import (Bien, CompteBancaire, Echeance, ExerciceBancaire, ImportFEC, ImportReleve, LigneBilanOuverture, LigneReleve, Lot,
                     MouvementHorsGestion, PieceComptable,
                     Proprietaire, SoldeFEC, Versement)
from .test_banque import Base

D = Decimal


class SoldeBase(Base):
    def page_dossier(self, annee=2025):
        from . import dossiers

        code = next(d["code"] for d in dossiers.tous() if d["proprietaire"] == self.proprio)
        return f"/comptabilite/dossier/{code}/?annee={annee}"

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
        r = self.client.get(self.page_dossier())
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
        self.assertContains(self.client.get(self.page_dossier()), "🔒 2025 verrouillée")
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


class BilanOuvertureTests(SoldeBase):
    """Reprise de l'historique : bilan d'ouverture saisi ou repris des soldes d'un FEC, branché sur le solde au 1/1."""

    def setUp(self):
        super().setUp()
        self.sas = Proprietaire.objects.create(nom="SCI Tilleuls", type=Proprietaire.Type.SCI_IS)
        self.tilleuls = Bien.objects.create(proprietaire=self.sas, nom="Tilleuls", adresse="1 rue", code_postal="69001", ville="Lyon")
        Lot.objects.create(bien=self.tilleuls, designation="T3", type="appartement")
        self.cpt = CompteBancaire.objects.create(proprietaire=self.sas, nom="Compte Tilleuls", banque="Crédit Agricole")
        self.code = f"societe-{self.sas.pk}"
        self.url = f"/comptabilite/dossier/{self.code}/bilan-d-ouverture/"

    def test_onglet_et_saisie_a_la_main_donne_le_solde_au_1_1(self):
        r = self.client.get(self.url + "?annee=2026")
        self.assertContains(r, "Bilan d&#x27;ouverture")
        self.assertContains(r, "Actif au 31/12/2025")
        r = self.client.post(self.url, {"annee": "2026", "action": "saisie", f"n_cpt_{self.cpt.pk}": "1 250,00",
                                        "n_associes_libelle": "Martin", "n_associes_montant": "1250"}, follow=True)
        self.assertContains(r, "2 ligne(s) ajoutée(s)")
        self.assertContains(r, "équilibré")
        c = soldes.controle(self.cpt, 2026)
        self.assertEqual(c.initial, D("1250"))
        self.assertIn("bilan d'ouverture au 31/12/2025", c.origine_initial)
        self.assertTrue(c.initial_reprise)

    def test_soldes_du_fec_ranges_par_rubrique(self):
        import shutil
        import tempfile

        from django.test import override_settings

        from . import bilan_ouverture as bo
        from .test_fec import FEC, NOM

        dossier_prive = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier_prive, True)
        with override_settings(PRIVE_ROOT=dossier_prive):
            self.client.post(f"/comptabilite/dossier/{self.code}/reprise-fec/", {"fichier": SimpleUploadedFile(NOM, FEC)})
            imp = ImportFEC.objects.get()
            imp.etat = ImportFEC.Etat.IMPORTE
            imp.save()
            for compte, lib, debit, credit in (("51200000", "Banque Crédit Agricole", "1600", "1500"), ("45500000", "Compte courant associé", "0", "58000"),
                                               ("16400000", "Emprunt", "0", "120000"), ("40100000", "Fournisseurs", "1270.50", "1270.50")):
                SoldeFEC.objects.create(import_fec=imp, compte=compte, libelle=lib, debit=D(debit), credit=D(credit))
            r = self.client.post(self.url, {"annee": "2026", "action": "fec", "import_fec": imp.pk}, follow=True)
        self.assertContains(r, "4 solde(s) de bilan repris du FEC")
        lignes = {l.rubrique: l for l in LigneBilanOuverture.objects.all()}
        self.assertEqual(lignes["tresorerie"].montant, D("100"))
        self.assertEqual(lignes["tresorerie"].compte_bancaire, self.cpt)  # seul compte du dossier
        self.assertEqual((lignes["associes"].montant, lignes["emprunts"].montant), (D("58000"), D("120000")))
        self.assertEqual(soldes.controle(self.cpt, 2026).initial, D("100"))
        # résultat 2025 du FEC (1 600 de loyers − 6 770,50 de charges) ajouté aux capitaux propres
        self.assertEqual(lignes["capitaux"].montant, D("-5170.50"))
        self.assertEqual(lignes["capitaux"].libelle, "Résultat de l'exercice 2025 (perte, selon le FEC)")
        self.assertEqual(bo.rubrique_du_compte("44566", D("10")), "autre_actif")
        self.assertEqual(bo.rubrique_du_compte("21310000", D("10")), None)

    def test_compte_verrouille_refuse_la_modification(self):
        self.client.post(self.url, {"annee": "2026", "action": "saisie", f"n_cpt_{self.cpt.pk}": "500"})
        self.client.post(f"/comptabilite/compte/{self.cpt.pk}/2026/", {"action": "verrouiller"})
        l = LigneBilanOuverture.objects.get()
        r = self.client.post(self.url, {"annee": "2026", "action": "saisie", f"l_{l.pk}_montant": "600",
                                        f"l_{l.pk}_libelle": l.libelle, f"l_{l.pk}_compte": self.cpt.pk}, follow=True)
        self.assertContains(r, "Rien n&#x27;a été modifié")
        l.refresh_from_db()
        self.assertEqual(l.montant, D("500"))

    def test_pas_de_bilan_d_ouverture_pour_la_2072(self):
        from . import dossiers

        Bien.objects.filter(pk=self.bien.pk).update(regime_fiscal=Bien.RegimeFiscal.SCI_IR)
        code = next(d["code"] for d in dossiers.tous() if d["formulaire"] == "2072")
        self.assertEqual(self.client.get(f"/comptabilite/dossier/{code}/bilan-d-ouverture/").status_code, 404)


class SoldesRepris(SoldeBase):
    """Soldes au 31/12 remplis sans relevé : bilan d'ouverture, FEC du comptable, création de la société, relevé plus
    récent ramené au 31/12. Années tenues par le comptable : plus demandées."""

    def setUp(self):
        super().setUp()
        self.sarl = Proprietaire.objects.create(nom="SARL Ormes", type=Proprietaire.Type.SARL_FAMILLE, date_immatriculation=date(2024, 3, 27))
        self.ormes = Bien.objects.create(proprietaire=self.sarl, nom="Ormes", adresse="1 rue", code_postal="69001", ville="Lyon")
        Lot.objects.create(bien=self.ormes, designation="Local", type="appartement")
        Bien.objects.filter(pk=self.ormes.pk).update(comptabilite="societe")
        self.courant = CompteBancaire.objects.create(proprietaire=self.sarl, nom="CE Ormes", banque="Caisse d'Epargne")
        self.livret = CompteBancaire.objects.create(proprietaire=self.sarl, nom="CE Ormes placement", banque="Caisse d'Epargne",
                                                    placement=True)
        self.code = f"societe-{self.sarl.pk}"

    def bilan_2025(self):
        for libelle, montant in (("512001 Banque (compte courant)", "793.89"), ("512002 Banque (compte excédent)", "4000.00")):
            LigneBilanOuverture.objects.create(dossier=self.code, annee=2025, rubrique="tresorerie", libelle=libelle, montant=D(montant))

    def test_bilan_d_ouverture_sans_compte_choisi_rattache_d_apres_le_libelle(self):
        self.bilan_2025()
        c = soldes.controle(self.courant, 2024)
        self.assertEqual((c.banque, c.point), (D("793.89"), date(2024, 12, 31)))
        self.assertIn("bilan d'ouverture au 31/12/2024", c.origine_banque)
        self.assertTrue(c.comptable)
        self.assertEqual(c.etat, ("ok", "Année tenue par le comptable"))
        self.assertEqual(soldes.controle(self.livret, 2024).banque, D("4000.00"))
        self.assertEqual(soldes.controle(self.livret, 2025).initial, D("4000.00"))
        self.assertFalse(soldes.controle(self.livret, 2025).comptable)

    def test_annee_du_comptable_plus_demandee_a_l_accueil(self):
        from . import controles

        self.bilan_2025()
        self.client.post(f"/comptabilite/compte/{self.courant.pk}/2024/", {"action": "soldes", "solde_initial": "", "solde_final": ""})
        annees = {(compte.pk, c.annee) for compte, c, _ in controles._soldes_a_verifier(date(2026, 12, 25))}
        self.assertNotIn((self.courant.pk, 2024), annees)
        self.assertNotIn((self.livret.pk, 2024), annees)
        r = self.client.get(f"/comptabilite/compte/{self.courant.pk}/2024/")
        self.assertContains(r, "tenue par votre comptable")

    def test_solde_du_512_du_fec_au_31_12(self):
        imp = ImportFEC.objects.create(dossier=self.code, nom_fichier="FEC2025.txt", empreinte="x", date_cloture=date(2025, 12, 31),
                                       etat=ImportFEC.Etat.IMPORTE)
        SoldeFEC.objects.create(import_fec=imp, compte="512001", libelle="Banque (compte courant)", debit=D("12000"), credit=D("11052.25"))
        SoldeFEC.objects.create(import_fec=imp, compte="512002", libelle="Banque (compte excédent)", debit=D("4088.06"), credit=D("0"))
        c = soldes.controle(self.courant, 2025)
        self.assertEqual(c.banque, D("947.75"))
        self.assertIn("FEC du comptable « FEC2025.txt », compte 512001", c.origine_banque)
        self.assertTrue(c.comptable)  # 2025 tenue par le comptable : première année dans l'appli 2026
        self.assertEqual(soldes.controle(self.livret, 2025).banque, D("4088.06"))
        self.assertEqual(soldes.controle(self.livret, 2026).initial, D("4088.06"))

    def test_societe_creee_dans_l_annee_part_de_zero(self):
        c = soldes.controle(self.courant, 2024)
        self.assertEqual(c.initial, D("0.00"))
        self.assertIn("immatriculée le 27/03/2024", c.origine_initial)

    def test_solde_saisi_a_la_main_garde(self):
        self.bilan_2025()
        ExerciceBancaire.objects.create(compte=self.courant, annee=2024, solde_initial=D("10"), solde_final=D("800"))
        c = soldes.controle(self.courant, 2024)
        self.assertEqual((c.initial, c.banque), (D("10"), D("800")))

    def test_releve_plus_recent_ramene_au_31_12_s_il_n_y_a_pas_de_trou(self):
        self.releve(date(2026, 1, 1), date(2026, 3, 31), "0", "1500", nom="synchro.json")
        self.ligne("VIR DURAND", "840", date(2026, 1, 6))
        self.ligne("VIR DURAND", "840", date(2026, 2, 6))
        c = soldes.controle(self.compte, 2025)
        self.assertEqual((c.banque, c.point), (D("-180"), date(2026, 3, 31)))
        self.assertIn("ramené au 31/12/2025", c.origine_banque)
        ImportReleve.objects.all().delete()
        self.releve(date(2026, 2, 15), date(2026, 3, 31), "0", "1500")  # rien entre le 1/1 et le 15/02 : pas de calcul
        self.assertIsNone(soldes.controle(self.compte, 2025).banque)

    def test_libelle_epargne_et_nom_de_banque(self):
        from .bilan_ouverture import compte_bancaire_du_libelle

        comptes = [self.courant, self.livret]
        self.assertEqual(compte_bancaire_du_libelle("Banque Caisse d'Epargne", comptes), self.courant)
        self.assertEqual(compte_bancaire_du_libelle("Livret A", comptes), self.livret)

class HorsGestionTests(SoldeBase):
    """Mouvements hors gestion (virement à un associé, apport, virement interne…) saisis sur la page Contrôle du solde."""

    def url(self, annee=2026):
        return f"/comptabilite/compte/{self.compte.pk}/{annee}/"

    def setUp(self):
        super().setUp()
        self.compte.mode = CompteBancaire.Mode.SAISIE
        self.compte.save()
        Versement.objects.create(bail=self.bail, date=date(2026, 10, 5), montant=D("840"))
        ExerciceBancaire.objects.create(compte=self.compte, annee=2026, solde_initial=D("1000"), solde_final=D("800"))

    def ajouter(self, **donnees):
        base = {"action": "hors_gestion", "date": "2026-11-02", "nature": "associe", "motif": "Remboursement CCA", "sens": "sortie",
                "montant": "1 040,00"}
        return self.client.post(self.url(), {**base, **donnees}, follow=True)

    def test_sortie_vers_associe_justifie_l_ecart(self):
        self.assertEqual(soldes.controle(self.compte, 2026).ecart, D("-1040"))
        r = self.ajouter()
        self.assertContains(r, "Mouvement hors gestion ajouté")
        self.assertContains(r, "Remboursement CCA")
        c = soldes.controle(self.compte, 2026)
        self.assertEqual((c.mouvements, c.ecart), (D("-200"), 0))
        self.assertIn(("Mouvements hors gestion (saisis ci-dessous, hors 2072)", D("-1040")), c.detail)

    def test_apport_en_entree_et_suppression(self):
        self.ajouter(nature="apport", sens="entree", montant="100")
        m = MouvementHorsGestion.objects.get()
        self.assertEqual(m.montant, D("100"))
        self.client.post(self.url(), {"action": "hors_gestion_supprimer", "mouvement": m.pk})
        self.assertFalse(MouvementHorsGestion.objects.exists())

    def test_date_hors_annee_ou_motif_vide_refuses(self):
        self.assertContains(self.ajouter(date="2025-12-31"), "Mouvement non ajouté")
        self.assertContains(self.ajouter(motif=" "), "Mouvement non ajouté")
        self.assertFalse(MouvementHorsGestion.objects.exists())

    def test_annee_verrouillee_refuse(self):
        soldes.verrouiller(self.compte, 2026)
        self.assertContains(self.ajouter(), "verrouillée")
        self.assertFalse(MouvementHorsGestion.objects.exists())

    def test_pas_compte_deux_fois_avec_un_releve(self):
        self.ajouter()
        self.ligne("VIR ASSOCIE", "-1040", date(2026, 11, 2))
        c = soldes.controle(self.compte, 2026)
        self.assertEqual((c.source, c.mouvements), ("releve", D("-1040")))
        self.assertContains(self.client.get(self.url()), "ne sont donc pas comptés ici")

    def test_absent_de_la_2072(self):
        self.ajouter()  # aucune pièce comptable ni ligne de relevé créée : rien n'entre dans la 2072 ni la compta
        self.assertFalse(PieceComptable.objects.exists())
        self.assertFalse(LigneReleve.objects.exists())
