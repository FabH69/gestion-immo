"""Reprise deploiement/maj_loyers_pontcharra_agence.py : loyers 2025-2026 de Pontcharra encaissés par l'agence avant la
reprise des indices IRL 2025 (migration 0143), remis au loyer en vigueur. Données fictives."""
import importlib
from datetime import date
from decimal import Decimal as D

from django.apps import apps
from django.test import TestCase

from . import agence as ag
from .models import (AgenceGestion, Bail, Bien, DeclarationFaite, Echeance, LigneRecapAgence, Locataire, Lot, Proprietaire,
                     RecapAgence, RevisionLoyer, Versement)

migration = importlib.import_module("patrimoine.migrations.0143_irl_2025_pontcharra")
SCRIPT = "deploiement/maj_loyers_pontcharra_agence.py"


class MajLoyersPontcharraTests(TestCase):
    def setUp(self):
        self.alfab = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        self.agence = AgenceGestion.objects.create(nom="PIERREFEU", mot_releve="PIERREFEU")
        self.bien = Bien.objects.create(proprietaire=self.alfab, nom="Immeuble Pontcharra", adresse="14 rue Pierre Morel",
                                        code_postal="69490", ville="Vindry-sur-Turdine", agence=self.agence)
        # loyer saisi avant la reprise des indices : 420,92 € HC + 3 € de charges
        self.bail = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation="1er etage"), type=Bail.Type.NU,
                                        date_debut=date(2021, 7, 19), loyer_hc=D("420.92"), charges=D("3"), jour_echeance=1)
        self.bail.locataires.add(Locataire.objects.create(nom="FILAIRE", prenom="Thierry"))
        for a in (2025, 2026):
            for m in range(1, 13 if a == 2025 else 12):
                Echeance.generer_pour_mois(date(a, m, 1))
        ag.encaisser_loyers_agence(date(2026, 11, 30))
        migration.renseigner(apps, None)  # révision 19/07/2025 433,58 → 439,65 ; ne touche pas aux loyers payés

    def e(self, a, m):
        return Echeance.objects.get(bail=self.bail, periode=date(a, m, 1))

    def lancer(self):
        exec(open(SCRIPT, encoding="utf-8").read(), {})

    def test_loyers_remis_au_loyer_en_vigueur_et_paiement_agence_suit(self):
        self.assertEqual(self.e(2025, 1).loyer_hc, D("420.92"))  # avant : mauvais montant, déjà payé
        self.lancer()
        for (a, m), hc in {(2025, 1): "433.58", (2025, 7): "433.58", (2025, 8): "439.65", (2026, 1): "439.65"}.items():
            e = self.e(a, m)
            self.assertEqual((e.loyer_hc, e.charges, e.statut, e.montant_paye), (D(hc), D("3"), Echeance.Statut.PAYE, D(hc) + 3))
            self.assertEqual(Versement.objects.get(paiements__echeance=e, annule=False).mode, "agence")
        self.lancer()  # relancé : rien de plus
        self.assertEqual(Versement.objects.filter(paiements__echeance=self.e(2025, 8), annule=False).count(), 1)

    def test_ligne_du_recap_suit_si_elle_valait_l_ancien_du(self):
        recap = RecapAgence.objects.create(agence=self.agence, proprietaire=self.alfab, annee=2025)
        LigneRecapAgence.objects.create(recap=recap, echeance=self.e(2025, 8), montant=D("423.92"))
        LigneRecapAgence.objects.create(recap=recap, echeance=self.e(2025, 9), montant=D("400"))  # chiffre de l'agence
        self.lancer()
        self.assertEqual(LigneRecapAgence.objects.get(echeance=self.e(2025, 8)).montant, D("442.65"))
        self.assertEqual(self.e(2025, 8).montant_paye, D("442.65"))
        self.assertEqual(LigneRecapAgence.objects.get(echeance=self.e(2025, 9)).montant, D("400"))
        self.assertEqual(self.e(2025, 9).montant_paye, D("400"))

    def test_annee_verrouillee_pas_touchee(self):
        DeclarationFaite.objects.create(annee=2025, formulaire=DeclarationFaite.Formulaire.F2072, proprietaire=self.alfab,
                                        date_declaration=date(2026, 5, 20))
        with self.assertRaises(SystemExit):
            self.lancer()
        self.assertEqual(self.e(2025, 8).loyer_hc, D("420.92"))
        self.assertEqual(self.e(2026, 1).loyer_hc, D("439.65"))  # 2026 corrigé quand même

    def test_suppose_regle_2026_remplace_par_l_agence(self):
        # comme chez Fabien : 2026 réglé par des paiements « Supposé réglé (rattrapage 2026) », pas par l'agence
        for m in range(1, 12):
            e = self.e(2026, m)
            Versement.objects.filter(paiements__echeance=e).delete()
            e.refresh_from_db()
            Versement.objects.create(bail=self.bail, date=e.periode, montant=e.total, mode="virement",
                                     notes="Supposé réglé (rattrapage 2026)").repartir([(e, e.total)])
        self.lancer()
        e = self.e(2026, 3)
        self.assertEqual((e.loyer_hc, e.statut, e.montant_paye), (D("439.65"), Echeance.Statut.PAYE, D("442.65")))
        self.assertEqual(list(Versement.objects.filter(paiements__echeance=e, annule=False).values_list("mode", flat=True)), ["agence"])
        self.assertFalse(Versement.objects.filter(notes__startswith="Supposé réglé").exists())

    def test_bail_saute_par_la_migration_corrige_quand_meme(self):
        # chez Fabien : la migration 0143 n'avait rien fait (date de dernière révision déjà en 2026) → tout à 423,92 €
        RevisionLoyer.objects.all().delete()
        Bail.objects.filter(pk=self.bail.pk).update(loyer_hc=D("420.92"), date_derniere_revision=date(2026, 7, 19),
                                                    loyer_initial=D("420.92"))
        self.lancer()
        self.assertEqual((self.e(2025, 1).loyer_hc, self.e(2025, 8).loyer_hc, self.e(2026, 3).loyer_hc),
                         (D("433.58"), D("439.65"), D("439.65")))
        self.assertEqual(Bail.objects.get(pk=self.bail.pk).loyer_hc, D("439.65"))

    def test_les_4_baux(self):
        autres = {}
        for lot, nom, prenom, debut, loyer in (("RDC", "DESSEIGNE", "Karine", date(2016, 3, 8), "340"),
                                               ("2e", "DESSEIGNE", "Christelle", date(2002, 5, 1), "380"),
                                               ("3e", "MARGUARITTE", "Baptiste", date(2023, 9, 7), "560")):
            b = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation=lot), type=Bail.Type.NU, date_debut=debut,
                                    loyer_hc=D(loyer), charges=D("3"), jour_echeance=1)
            b.locataires.add(Locataire.objects.create(nom=nom, prenom=prenom))
            autres[lot] = b
            for m in range(1, 13):
                Echeance.generer_pour_mois(date(2025, m, 1))
        ag.encaisser_loyers_agence(date(2025, 12, 31))
        self.lancer()
        def hc(lot, m):
            return Echeance.objects.get(bail=autres[lot], periode=date(2025, m, 1)).loyer_hc
        self.assertEqual((hc("RDC", 1), hc("RDC", 12)), (D("345.86"), D("345.86")))
        self.assertEqual((hc("2e", 4), hc("2e", 5)), (D("392.34"), D("402.03")))
        self.assertEqual((hc("3e", 9), hc("3e", 10)), (D("567.93"), D("573.84")))

    def test_loyer_paye_par_le_locataire_signale(self):
        e = self.e(2026, 2)
        Versement.objects.filter(paiements__echeance=e).delete()
        e.refresh_from_db()
        Versement.objects.create(bail=self.bail, date=date(2026, 2, 3), montant=D("423.92"), mode="virement").repartir([(e, D("423.92"))])
        self.lancer()
        self.assertEqual(self.e(2026, 2).loyer_hc, D("420.92"))
