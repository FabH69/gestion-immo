"""Contrôles du relevé de banque : sorties sans justificatif (avec « Ignorer » qui garde une trace) et soldes au 31/12
pas encore vérifiés. Toutes les données sont fictives."""
from datetime import date
from decimal import Decimal

from . import accueil, controles, rapprochement
from .models import ControleIgnore, ExerciceBancaire, PieceComptable
from .test_soldes import SoldeBase

D = Decimal
AUJOURDHUI = date(2026, 12, 2)


class SansJustificatifTests(SoldeBase):
    def setUp(self):
        super().setUp()
        self.facture = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 28), fournisseur="EDF", montant=D("86.40"),
                                                     ligne="6")
        self.l = self.ligne("PRLV SEPA EDF FACT 1045", "-86.40", date(2026, 11, 12))
        rapprochement.appliquer(self.l, self.proposer(self.l))

    def test_controle_liste_la_sortie_avec_un_lien_vers_le_releve(self):
        lignes = controles.releve_sans_justificatif()
        self.assertEqual(len(lignes), 1)
        cle, libelle, url = lignes[0]
        self.assertEqual(cle, f"ligne:{self.l.pk}")
        self.assertIn("86,40 €", libelle)
        self.assertIn("onglet=faites", url)
        r = self.client.get(url)
        self.assertContains(r, "Sans justificatif")
        self.assertContains(r, "PRLV SEPA EDF")

    def test_page_controles_et_accueil(self):
        r = self.client.get("/controles/?ouvrir=releve_justif")
        self.assertContains(r, "Sorties du relevé sans justificatif")
        self.assertContains(r, 'id="releve_justif" open')
        r = self.client.get("/admin/")
        self.assertContains(r, "1 sortie sans justificatif")

    def test_frais_de_la_banque_non_demandes(self):
        frais = self.ligne("FRAIS TENUE DE COMPTE", "-3.00", date(2026, 11, 30))
        p = PieceComptable.objects.create(bien=self.bien, date=frais.date, fournisseur="Banque fictive", montant=D("3"), ligne="6")
        frais.piece, frais.statut, frais.nature = p, "rapprochee", "depense"
        frais.save()
        self.assertFalse(rapprochement.a_justifier(frais))
        self.assertEqual(len(controles.releve_sans_justificatif()), 1)

    def test_ignorer_depuis_le_releve_garde_une_trace_et_se_retablit(self):
        url = f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=faites"
        r = self.client.post(url, {"action": "ignorer_justificatif", "ligne": self.l.pk}, follow=True)
        self.assertContains(r, "justificatif non demandé")
        trace = ControleIgnore.objects.get(code="releve_justif")
        self.assertEqual(trace.cle, f"ligne:{self.l.pk}")
        self.assertIn("PRLV SEPA EDF", trace.libelle)
        self.assertContains(r, "ignoré le")
        self.assertEqual(controles.pour_accueil()[0], [])
        self.client.post(url, {"action": "exiger_justificatif", "ligne": self.l.pk})
        self.assertFalse(ControleIgnore.objects.exists())
        self.assertEqual(len(controles.pour_accueil()[0]), 1)

    def test_ne_pas_controler_depuis_la_page_controles_cache_aussi_le_releve(self):
        self.client.post("/controles/ecarter/", {"code": "releve_justif", "cle": f"ligne:{self.l.pk}", "libelle": "EDF"})
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=faites")
        self.assertContains(r, "ignoré le")

    def test_piece_jointe_plus_d_alerte(self):
        self.facture.fichier = "factures/edf.pdf"
        self.facture.save()
        self.assertEqual(controles.releve_sans_justificatif(), [])


class SoldeFinAnneeTests(SoldeBase):
    def test_ecart_signale_puis_verrouillage_le_retire(self):
        self.releve(date(2025, 1, 6), date(2025, 12, 15), "1000", "1800")
        self.ligne("VIR DURAND", "840", date(2025, 1, 6))
        lignes = controles.soldes_fin_annee(AUJOURDHUI)
        self.assertEqual(len(lignes), 1)
        cle, libelle, url = lignes[0]
        self.assertEqual(cle, f"solde:{self.compte.pk}:2025")
        self.assertIn("31/12/2025 : Écart", libelle)
        self.assertEqual(url, f"/comptabilite/compte/{self.compte.pk}/2025/")
        ExerciceBancaire.objects.create(compte=self.compte, annee=2025, verrouille=True)
        self.assertEqual(controles.soldes_fin_annee(AUJOURDHUI), [])

    def test_solde_verifie_sans_ecart_non_signale(self):
        self.annee_2025()
        self.assertEqual(controles.soldes_fin_annee(AUJOURDHUI), [])

    def test_solde_de_la_banque_inconnu(self):
        self.releve(date(2025, 1, 6), date(2025, 6, 30), "1000", "1840")
        self.ligne("VIR DURAND", "840", date(2025, 1, 6))
        self.ligne("PRLV EDF", "-86.40", date(2025, 12, 15))
        # relevé de juin seulement : solde juste au 30/06, pas encore contrôlé au 31/12
        lignes = controles.soldes_fin_annee(AUJOURDHUI)
        self.assertEqual(len(lignes), 1)
        self.assertIn("importez le relevé de décembre", lignes[0][1])

    def test_annee_en_cours_et_compte_sans_donnees_non_controles(self):
        self.ligne("VIR DURAND", "840", date(2026, 3, 6))
        self.assertEqual(controles.soldes_fin_annee(AUJOURDHUI), [])

    def test_accueil_et_ne_pas_controler(self):
        self.releve(date(2025, 1, 6), date(2025, 12, 15), "1000", "1800")
        self.ligne("VIR DURAND", "840", date(2025, 1, 6))
        r = self.client.get("/admin/")
        self.assertContains(r, f"{self.compte.nom} 31/12/2025 : ")
        self.client.post("/controles/ecarter/", {"code": "solde_fin_annee", "cle": f"solde:{self.compte.pk}:2025", "libelle": "x"})
        self.assertEqual(controles.pour_accueil()[1], [])


class AccueilNouvellesDonneesTests(SoldeBase):
    def test_reglages_enregistres_avant_montrent_les_nouvelles_lignes(self):
        r = accueil.normaliser({"blocs": [{"code": "compta", "donnees": ["factures"]}]})
        compta = next(b for b in r["blocs"] if b["code"] == "compta")
        self.assertEqual(compta["donnees"], ["factures", "justificatifs", "soldes"])

    def test_decochees_apres_restent_decochees(self):
        r = accueil.normaliser({"blocs": [{"code": "compta", "donnees": ["factures"], "vues": [c for c, *_ in accueil.COMPTA]}]})
        compta = next(b for b in r["blocs"] if b["code"] == "compta")
        self.assertEqual(compta["donnees"], ["factures"])


class SuiviDepuisTests(SoldeBase):
    """« Suivi à partir de l'année » (SCI ALFAB à partir de 2025) : les années d'avant ne ressortent plus dans les rappels."""

    def setUp(self):
        super().setUp()
        # 2024 : soldes inconnus ; 2025 : relevé complet
        self.ligne("VIR DURAND", "500", date(2024, 6, 6))
        self.releve(date(2025, 1, 6), date(2025, 12, 15), "1000", "1840")
        self.ligne("VIR DURAND", "840", date(2025, 1, 6))

    def test_sans_reglage_2024_ressort(self):
        cles = [c for c, *_ in controles.soldes_fin_annee(AUJOURDHUI)]
        self.assertIn(f"solde:{self.compte.pk}:2024", cles)

    def test_annees_d_avant_retirees_et_1er_janvier_pas_repris_de_2024(self):
        self.compte.suivi_depuis = 2025
        self.compte.save()
        cles = [c for c, *_ in controles.soldes_fin_annee(AUJOURDHUI)]
        self.assertNotIn(f"solde:{self.compte.pk}:2024", cles)
        from . import soldes
        c = soldes.controle(self.compte, 2025)
        self.assertNotIn("31/12/2024", c.origine_initial)
        self.assertEqual(c.initial, D("1000"))  # solde de début du relevé de janvier 2025
        self.assertEqual(c.ecart, 0)

    def test_sortie_sans_justificatif_de_2024_retiree(self):
        facture = PieceComptable.objects.create(bien=self.bien, date=date(2024, 10, 28), fournisseur="EDF", montant=D("86.40"), ligne="6")
        l = self.ligne("PRLV SEPA EDF", "-86.40", date(2024, 11, 12))
        l.piece, l.statut, l.nature = facture, "rapprochee", "depense"
        l.save()
        self.assertEqual(len(controles.releve_sans_justificatif()), 1)
        self.compte.suivi_depuis = 2025
        self.compte.save()
        self.assertEqual(controles.releve_sans_justificatif(), [])

    def test_champ_dans_les_reglages_du_compte(self):
        r = self.client.get(f"/admin/patrimoine/comptebancaire/{self.compte.pk}/change/")
        self.assertContains(r, "suivi_depuis")
