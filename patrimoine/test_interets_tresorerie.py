"""Intérêts créditeurs d'un compte de trésorerie (compte excédent, livret) : classés en « Produits financiers » (compte 761)
sur un bien du titulaire, comptés dans la plaquette et la liasse (case 280). Données fictives."""
from datetime import date
from decimal import Decimal

from . import plaquette as pq, rapprochement
from .models import Bien, CompteBancaire, LigneReleve, PieceComptable, Proprietaire
from .test_plaquette import PlaquetteBase

D = Decimal
URL = "/loyers/releve-de-banque/"


class InteretsCompteTresorerieTests(PlaquetteBase):
    def setUp(self):
        super().setUp()
        self.excedent = CompteBancaire.objects.create(proprietaire=self.sarl, nom="Compte excédent", banque="Caisse fictive",
                                                      placement=True, solde_initial=D("4000"), date_solde_initial=date(2024, 12, 31))

    def interets(self, montant="8.06", jour=date(2025, 12, 31), compte=None):
        compte = compte or self.excedent
        return LigneReleve.objects.create(compte=compte, date=jour, libelle="Intérêts", montant=D(montant), manuelle=True,
                                          empreinte=LigneReleve.calculer_empreinte(compte.pk, jour, D(montant), "Intérêts", 0))

    def test_interets_proposes_en_produits_financiers(self):
        p = rapprochement.proposer(self.interets(), rapprochement.Contexte(self.excedent))
        self.assertEqual((p.nature, p.rubrique, p.bien), ("avoir", "produits_fin", self.bien))
        self.assertTrue(p.validable)

    def test_valider_compte_dans_la_plaquette_et_la_liasse(self):
        l = self.interets()
        self.client.post(f"{URL}?compte={self.excedent.pk}", {"action": "valider", "ligne": l.pk})
        l.refresh_from_db()
        self.assertEqual(l.statut, "rapprochee")
        produit = PieceComptable.objects.get(rubrique="produits_fin")
        self.assertEqual((produit.bien, produit.montant, produit.get_rubrique_display()), (self.bien, D("8.06"), "Produits financiers"))
        calc = pq.calculer(self.dossier, 2025)
        self.assertEqual(calc["t"]["produits_financiers"], D("8.06"))
        self.assertEqual(calc["t"]["resultat"], D("-5000") + D("8.06"))  # dotations 5 000, aucun loyer
        cases = {x["case"]: x["montant"] for bloc in calc["liasse"] for x in bloc["lignes"]}
        self.assertEqual(cases["280"], D("8"))  # liasse à l'euro

    def test_choix_a_la_main_dans_la_liste(self):
        r = self.client.get(f"{URL}?compte={self.excedent.pk}&onglet=a_verifier")
        self.assertNotContains(r, "Produits financiers (intérêts reçus)")  # aucune ligne encore
        l = self.interets("3.10", date(2025, 6, 30))
        r = self.client.get(f"{URL}?compte={self.excedent.pk}&onglet=a_verifier")
        self.assertContains(r, "Produits financiers (intérêts reçus)")
        self.assertContains(r, "Le local")
        self.client.post(f"{URL}?compte={self.excedent.pk}", {"action": "choisir", "ligne": l.pk, "nature": "avoir",
                                                               "bien": self.bien.pk, "rubrique": "produits_fin"})
        l.refresh_from_db()
        self.assertEqual((l.statut, l.piece.rubrique, l.piece.montant), ("rapprochee", "produits_fin", D("3.10")))

    def test_pas_de_loyer_ni_facture_sur_le_compte_de_tresorerie(self):
        PieceComptable.objects.create(bien=self.bien, rubrique="pno", montant=D("8.06"), date=date(2025, 3, 1))
        ctx = rapprochement.Contexte(self.excedent)
        self.assertEqual((ctx.baux, ctx.pieces, ctx.prets), ([], [], []))
        self.assertEqual(ctx.biens, [self.bien])
        self.assertFalse(self.excedent.biens_geres().exists())

    def test_plusieurs_biens_choisir_le_bien(self):
        Bien.objects.create(proprietaire=self.sarl, nom="Le second local", comptabilite="societe")
        p = rapprochement.proposer(self.interets(), rapprochement.Contexte(self.excedent))
        self.assertEqual((p.nature, p.rubrique, p.bien), ("avoir", "produits_fin", None))
        self.assertFalse(p.validable)

    def test_lmnp_aussi(self):
        moi = Proprietaire.objects.create(nom="Paul Martin", type=Proprietaire.Type.NOM_PROPRE)
        meuble = Bien.objects.create(proprietaire=moi, nom="Studio meublé", comptabilite="lmnp")
        livret = CompteBancaire.objects.create(proprietaire=moi, nom="Livret", placement=True)
        p = rapprochement.proposer(self.interets(compte=livret), rapprochement.Contexte(livret))
        self.assertEqual((p.nature, p.rubrique, p.bien), ("avoir", "produits_fin", meuble))

    def test_location_nue_interets_ignores(self):
        sci = Proprietaire.objects.create(nom="SCI Nue", type=Proprietaire.Type.SCI_IR)
        Bien.objects.create(proprietaire=sci, nom="Appartement nu")
        livret = CompteBancaire.objects.create(proprietaire=sci, nom="Livret SCI", placement=True)
        p = rapprochement.proposer(self.interets(compte=livret), rapprochement.Contexte(livret))
        self.assertEqual(p.nature, "ignore")  # hors 2072 / 2044
