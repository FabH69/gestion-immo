"""Bail de régularisation 2025 du garage de Saint-Genis (migration 0141) : créé une seule fois, loyers 2025 rapprochés."""
import importlib
from datetime import date
from decimal import Decimal as D

from django.apps import apps

from .models import Bail, Bien, Echeance, Locataire, Lot, Proprietaire
from .test_banque import Base

migration = importlib.import_module("patrimoine.migrations.0141_bail_garage_saint_genis_2025")


class BailGarageSaintGenisTests(Base):
    def setUp(self):
        super().setUp()
        self.alfab = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=self.alfab, nom="Garage St Genis", adresse="2 rue du Guillot", code_postal="69290",
                                   ville="Saint-Genis-les-Ollières", vendu=True, date_vente=date(2025, 8, 31))
        self.lot = Lot.objects.create(bien=bien, designation="Garage", type=Lot.Type.GARAGE, vendu=True)

    def lancer(self):
        migration.creer(apps, None)

    def test_cree_locataire_bail_et_loyers(self):
        self.lancer()
        bail = Bail.objects.get(lot=self.lot)
        self.assertEqual((bail.date_debut, bail.date_fin, bail.loyer_hc, bail.actif), (date(2025, 1, 1), date(2025, 8, 31), D("83"), False))
        self.assertEqual([l.nom for l in bail.locataires.all()], ["GRANGER"])
        loyers = list(bail.echeances.order_by("periode"))
        self.assertEqual([e.periode.month for e in loyers], list(range(1, 9)))
        self.assertTrue(all(e.loyer_hc == D("83") and e.statut == Echeance.Statut.A_PAYER for e in loyers))

    def test_relance_sans_doublon_et_locataire_existant_repris(self):
        loc = Locataire.objects.create(nom="Granger", prenom="Patrick")
        self.lancer()
        self.lancer()
        self.assertEqual(Bail.objects.filter(lot=self.lot).count(), 1)
        self.assertEqual(Echeance.objects.filter(bail__lot=self.lot).count(), 8)
        self.assertEqual(Locataire.objects.filter(nom__iexact="granger").count(), 1)
        self.assertEqual(list(Bail.objects.get(lot=self.lot).locataires.all()), [loc])

    def test_bail_existant_sur_2025_rien_cree(self):
        Bail.objects.create(lot=self.lot, type=Bail.Type.PARKING, date_debut=date(2021, 9, 1), loyer_hc=D("83"))
        self.lancer()
        self.assertEqual(Bail.objects.filter(lot=self.lot).count(), 1)

    def test_garage_vendu_prefere(self):
        autre = Bien.objects.create(proprietaire=self.alfab, nom="Garage 2", adresse="x", code_postal="69290", ville="Saint Genis les Ollières")
        Lot.objects.create(bien=autre, designation="Box", type=Lot.Type.GARAGE)
        self.lancer()
        self.assertEqual(Bail.objects.get(lot__bien__proprietaire=self.alfab).lot, self.lot)

    def test_garage_ambigu_rien_cree(self):
        autre = Bien.objects.create(proprietaire=self.alfab, nom="Garage 2", adresse="x", code_postal="69290", ville="Saint Genis les Ollières")
        Lot.objects.create(bien=autre, designation="Box", type=Lot.Type.GARAGE, vendu=True)
        self.lancer()
        self.assertFalse(Bail.objects.filter(lot__bien__proprietaire=self.alfab).exists())

    def test_virement_2025_propose_sur_le_bail(self):
        self.lancer()
        from .models import CompteBancaire
        self.compte = CompteBancaire.objects.create(proprietaire=self.alfab, nom="Compte ALFAB", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)
        p = self.proposer(self.ligne("VIR M GRANGER PATRICK LOYER GARAGE", "83", jour=date(2025, 3, 3)))
        self.assertEqual((p.nature, p.bail.lot), ("loyer", self.lot))
        self.assertEqual([e.periode for e, _ in p.parts], [date(2025, 1, 1)])  # le plus ancien loyer non payé
        self.assertEqual(p.certitude, "verifier", p.pourquoi)  # plusieurs loyers de 83 € dus : à vérifier


class RepriseVirementsGrangerTests(Base):
    """Virements validés avant le bail de régularisation (sur l'ancien bail terminé en 2024), puis reprise maj_granger_2025."""

    lancer = BailGarageSaintGenisTests.lancer

    def setUp(self):
        super().setUp()
        self.alfab = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=self.alfab, nom="Garages St Genis", adresse="2 rue du Guillot", code_postal="69290",
                                   ville="Saint-Genis-les-Ollières", vendu=True, date_vente=date(2025, 8, 31))
        self.lot = Lot.objects.create(bien=bien, designation="Garage St Genis 1", type=Lot.Type.GARAGE, vendu=True)
        from .models import CompteBancaire
        self.ancien = Bail.objects.create(lot=self.lot, type=Bail.Type.PARKING, date_debut=date(2021, 9, 1),
                                          date_fin=date(2024, 9, 1), actif=False, loyer_hc=D("75"))
        self.ancien.locataires.add(Locataire.objects.create(nom="GRANGER", prenom="Patrick"))
        self.compte = CompteBancaire.objects.create(proprietaire=self.alfab, nom="Compte ALFAB", banque="Banque fictive",
                                                    mode=CompteBancaire.Mode.RELEVE)

    def reprise(self):
        exec(open("deploiement/maj_granger_2025.py", encoding="utf-8").read(), {})

    def test_virements_remis_sur_les_loyers_du_mois(self):
        from . import rapprochement
        from .models import LigneReleve
        for m in range(1, 7):  # validés avant la mise à jour : sur l'ancien bail
            ligne = self.ligne(f"VIR GRANGER 10278-20-2500{m}", "83", jour=date(2025, m, 3))
            p = self.proposer(ligne)
            p.bail = self.ancien
            p.parts = []
            rapprochement.appliquer(ligne, p)
        juillet = self.ligne("VIR GRANGER 10278-20-25183450030", "83", jour=date(2025, 7, 2))
        LigneReleve.objects.filter(pk=juillet.pk).update(statut=LigneReleve.Statut.IGNOREE)
        self.ligne("VIR GRANGER 10278-20-25213450031", "83", jour=date(2025, 8, 1))
        self.lancer()
        self.reprise()
        bail = Bail.objects.get(lot=self.lot, date_debut=date(2025, 1, 1))
        statuts = list(bail.echeances.order_by("periode").values_list("statut", flat=True))
        self.assertEqual(statuts, [Echeance.Statut.PAYE] * 8)
        self.assertFalse(self.ancien.versements.exists())
        self.assertFalse(LigneReleve.objects.exclude(statut=LigneReleve.Statut.RAPPROCHEE).exists())
        self.reprise()  # relancée : rien ne bouge
        self.assertEqual(sum(e.montant_paye for e in bail.echeances.all()), D("664"))

    def suite(self):
        exec(open("deploiement/maj_granger_2025_suite.py", encoding="utf-8").read(), {})

    def test_suite_paiements_saisis_a_la_main_et_aout_le_31_juillet(self):
        """Janvier et février reliés à des paiements saisis sur l'ancien bail (loyers 2025 en trop sur ce bail),
        août payé le 31/07 (2e virement de juillet) : après la suite, les 8 loyers sont payés, rien en double."""
        from .models import LigneReleve, Paiement
        self.lancer()
        for m in (1, 2):
            e = Echeance.objects.create(bail=self.ancien, periode=date(2025, m, 1), loyer_hc=D("83"), date_exigibilite=date(2025, m, 1))
            p = Paiement.recu(e, date(2025, m, 3), D("83"))
            ligne = self.ligne(f"VIR GRANGER 10278-20-2500{m}", "83", jour=date(2025, m, 3))
            LigneReleve.objects.filter(pk=ligne.pk).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="loyer",
                                                           versement=p.versement, cree=False)
        Echeance.objects.create(bail=self.ancien, periode=date(2025, 8, 1), loyer_hc=D("83"), date_exigibilite=date(2025, 8, 1))
        for m in range(3, 8):
            self.ligne(f"VIR GRANGER 10278-20-2510{m}", "83", jour=date(2025, m, 2))
        self.ligne("VIR GRANGER 10278-20-25213450031", "83", jour=date(2025, 7, 31))
        self.reprise()
        self.suite()
        bail = Bail.objects.get(lot=self.lot, date_debut=date(2025, 1, 1))
        self.assertEqual(list(bail.echeances.order_by("periode").values_list("statut", flat=True)), [Echeance.Statut.PAYE] * 8)
        self.assertFalse(Echeance.objects.filter(bail=self.ancien, periode__year=2025).exists())
        self.assertFalse(self.ancien.versements.exists())
        self.suite()  # relancée : rien ne bouge
        self.assertEqual(sum(e.montant_paye for e in bail.echeances.all()), D("664"))
