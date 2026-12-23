"""Relevé de banque : filtre « Catégorie » (rubrique, ligne 2072, type de mouvement). Données fictives."""
from datetime import date
from decimal import Decimal

from django.test import TestCase

from . import rapprochement
from .models import Bien, LigneReleve, PieceComptable, Proprietaire
from .test_banque import Base

D = Decimal
URL = "/loyers/releve-de-banque/"


class FiltreCategorieTests(Base):
    def setUp(self):
        super().setUp()
        perso = Proprietaire.objects.create(nom="Paul Martin", type=Proprietaire.Type.NOM_PROPRE)
        self.lmnp = Bien.objects.create(proprietaire=perso, nom="Studio LMNP", adresse="2 rue", code_postal="69000",
                                        ville="Lyon", regime_fiscal=Bien.RegimeFiscal.LMNP)
        # deux dépenses rapprochées en rubrique, une en ligne 2072, un loyer, une ligne à traiter
        self.elec = self._depense("PRLV EDF ELEC", "-60.00", "electricite")
        self.elec2 = self._depense("PRLV EDF ELEC DEC", "-40.50", "electricite", date(2026, 12, 3))
        self.tf = self._depense("DGFIP TAXE FONCIERE", "-900.00", "taxe_fonciere")
        piece = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 2), fournisseur="Syndic", montant=D("120"), ligne="6")
        self.syndic = self.ligne("PRLV SYNDIC", "-120.00")
        rapprochement.appliquer(self.syndic, rapprochement.Proposition("facture", rapprochement.SURE, "Facture", piece=piece))
        self.loyer = self.ligne("VIR DURAND LOYER", "840.00")
        rapprochement.appliquer(self.loyer, self.proposer(self.loyer))
        self.inconnue = self.ligne("CB MAGASIN BRICOLAGE", "-54.90")

    def _depense(self, libelle, montant, rubrique, jour=date(2026, 11, 8)):
        l = self.ligne(libelle, montant, jour)
        rapprochement.appliquer(l, rapprochement.Proposition("depense", rapprochement.SURE, "Dépense", bien=self.lmnp,
                                                             rubrique=rubrique, fournisseur="F"))
        return l

    def get(self, **params):
        return self.client.get(URL, {"compte": self.compte.pk, "an": "2026", **params})

    def test_menu_propose_les_categories_presentes(self):
        r = self.get(onglet="toutes")
        self.assertContains(r, 'name="cat"')
        groupes = dict(r.context["choix_categories"])
        self.assertIn(("r:electricite", "Électricité"), groupes["Catégorie de la dépense ou recette"])
        self.assertIn(("r:taxe_fonciere", "Taxe foncière"), groupes["Catégorie de la dépense ou recette"])
        self.assertNotIn("r:eau", [c for c, _ in groupes["Catégorie de la dépense ou recette"]])  # absente : pas proposée
        self.assertIn("l:6", [c for c, _ in groupes["Ligne de la déclaration 2072 / 2044"]])
        self.assertIn("n:loyer", [c for c, _ in groupes["Type de mouvement"]])

    def test_filtre_electricite_et_total(self):
        r = self.get(onglet="toutes", cat="r:electricite")
        self.assertEqual({l.pk for l in r.context["lignes"]}, {self.elec.pk, self.elec2.pk})
        self.assertEqual(r.context["total_categorie"], D("-100.50"))
        self.assertContains(r, "Électricité</b> : 2 lignes")
        # les compteurs des onglets suivent le filtre
        self.assertEqual(dict((c, n) for c, _, n in r.context["onglets"])["faites"], 2)
        self.assertEqual(dict((c, n) for c, _, n in r.context["onglets"])["aucune"], 0)
        # les liens des onglets gardent la catégorie
        self.assertContains(r, "&cat=r%3Aelectricite")

    def test_filtre_ligne_2072_et_nature(self):
        self.assertEqual([l.pk for l in self.get(onglet="toutes", cat="l:6").context["lignes"]], [self.syndic.pk])
        self.assertEqual([l.pk for l in self.get(onglet="faites", cat="n:loyer").context["lignes"]], [self.loyer.pk])

    def test_facture_scindee_trouvee_par_chaque_rubrique(self):
        piece = self.elec.piece
        PieceComptable.objects.create(bien=self.lmnp, date=piece.date, montant=D("10"), rubrique="eau", piece_mere=piece)
        r = self.get(onglet="toutes", cat="r:eau")
        self.assertEqual([l.pk for l in r.context["lignes"]], [self.elec.pk])

    def test_categorie_inconnue_ignoree_et_annee_combinee(self):
        r = self.get(onglet="toutes", cat="r:nimporte")
        self.assertEqual(r.context["categorie"], "")
        self.assertEqual(len(r.context["lignes"]), 6)
        r = self.get(onglet="toutes", cat="r:electricite", an="2026", q="DEC")
        self.assertEqual([l.pk for l in r.context["lignes"]], [self.elec2.pk])

    def test_action_garde_la_categorie_au_retour(self):
        r = self.client.post(f"{URL}?compte={self.compte.pk}&onglet=toutes&an=2026&cat=r:electricite",
                             {"action": "ignorer_justificatif", "ligne": self.elec.pk})
        self.assertIn("cat=r%3Aelectricite", r["Location"])
