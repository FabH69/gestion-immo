"""Indices IRL 2025 des 4 baux de Pontcharra (migration 0143) : indice, dernière révision, loyer et révision 2025."""
import importlib
from datetime import date
from decimal import Decimal as D

from django.apps import apps
from django.test import TestCase

from .models import Bail, Bien, Echeance, Locataire, Lot, Proprietaire, RevisionLoyer

migration = importlib.import_module("patrimoine.migrations.0143_irl_2025_pontcharra")


class Irl2025PontcharraTests(TestCase):
    def setUp(self):
        alfab = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=alfab, nom="Pontcharra", adresse="14 rue Pierre Morel", code_postal="69490",
                                        ville="Vindry-sur-Turdine")
        self.rdc = self._bail("RDC", "Desseigne", "Karine", date(2016, 3, 8), D("345.86"))
        self.premier = self._bail("1er", "FILAIRE", "Thierry", date(2021, 7, 19), D("433.58"))
        self.deuxieme = self._bail("2e", "DESSEIGNE", "Christelle", date(2002, 5, 1), D("392.34"))
        self.troisieme = self._bail("3e", "Marguaritte", "Baptiste", date(2023, 9, 7), D("567.93"))

    def _bail(self, lot, nom, prenom, debut, loyer):
        bail = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation=lot), type=Bail.Type.NU,
                                   date_debut=debut, loyer_hc=loyer, charges=D("5"))
        bail.locataires.add(Locataire.objects.create(nom=nom, prenom=prenom))
        return bail

    def lancer(self):
        migration.renseigner(apps, None)

    def test_indices_et_loyers(self):
        self.lancer()
        attendu = {
            self.rdc.pk: ("T4", D("142.06"), date(2024, 3, 8), D("345.86"), "IRL T4 2023 : 142,06"),
            self.premier.pk: ("T1", D("145.47"), date(2025, 7, 19), D("439.65"), "IRL T1 2025 : 145,47"),
            self.deuxieme.pk: ("T3", D("144.51"), date(2025, 5, 1), D("402.03"), "IRL T3 2024 : 144,51"),
            self.troisieme.pk: ("T2", D("146.68"), date(2025, 9, 7), D("573.84"), "IRL T2 2025 : 146,68"),
        }
        for pk, valeurs in attendu.items():
            b = Bail.objects.get(pk=pk)
            self.assertEqual((b.irl_trimestre, b.irl_valeur, b.date_derniere_revision, b.loyer_hc, b.indice_reference), valeurs)

    def test_revision_2025_historique_et_loyer_au(self):
        self.lancer()
        b = Bail.objects.get(pk=self.premier.pk)
        r = b.revisions.get()
        self.assertEqual((r.ancien_loyer, r.ancien_irl, r.nouvel_irl, r.trimestre, r.appliquee),
                         (D("433.58"), D("143.46"), D("145.47"), "T1 2025", True))
        self.assertEqual(b.loyer_au(date(2025, 7, 1)), D("433.58"))
        self.assertEqual(b.loyer_au(date(2025, 8, 1)), D("439.65"))
        self.assertFalse(Bail.objects.get(pk=self.rdc.pk).revisions.exists())  # pas de révision en 2025 au RDC

    def test_relance_sans_doublon(self):
        self.lancer()
        self.lancer()
        self.assertEqual(RevisionLoyer.objects.count(), 3)

    def test_loyers_non_payes_passent_au_nouveau_montant(self):
        b = self.troisieme
        sept = Echeance.objects.create(bail=b, periode=date(2025, 9, 1), loyer_hc=D("567.93"), charges=D("5"),
                                       date_exigibilite=date(2025, 9, 1))
        octo = Echeance.objects.create(bail=b, periode=date(2025, 10, 1), loyer_hc=D("567.93"), charges=D("5"),
                                       date_exigibilite=date(2025, 10, 1))
        corrige = Echeance.objects.create(bail=b, periode=date(2025, 11, 1), loyer_hc=D("567.93"), charges=D("5"),
                                          date_exigibilite=date(2025, 11, 1), ajustee=True)
        self.lancer()
        for e, loyer in ((sept, "567.93"), (octo, "573.84"), (corrige, "567.93")):
            e.refresh_from_db()
            self.assertEqual(e.loyer_hc, D(loyer))

    def test_revision_plus_recente_non_touchee(self):
        Bail.objects.filter(pk=self.premier.pk).update(date_derniere_revision=date(2026, 7, 19), loyer_hc=D("450"))
        self.lancer()
        b = Bail.objects.get(pk=self.premier.pk)
        self.assertEqual((b.loyer_hc, b.date_derniere_revision), (D("450"), date(2026, 7, 19)))
        self.assertFalse(b.revisions.exists())

    def test_locataire_introuvable_ou_ambigu(self):
        Locataire.objects.filter(nom="FILAIRE").update(nom="AUTRE")
        autre = Bien.objects.create(proprietaire=self.bien.proprietaire, nom="Lyon", adresse="1 rue", code_postal="69001", ville="Lyon")
        double = Bail.objects.create(lot=Lot.objects.create(bien=autre, designation="A"), type=Bail.Type.NU,
                                     date_debut=date(2020, 1, 1), loyer_hc=D("500"))
        double.locataires.add(Locataire.objects.create(nom="Desseigne", prenom="Karine"))
        self.lancer()
        self.assertEqual(Bail.objects.get(pk=self.premier.pk).loyer_hc, D("433.58"))  # introuvable : rien
        self.assertEqual(Bail.objects.get(pk=self.rdc.pk).irl_trimestre, "T4")  # 2 baux : celui de Pontcharra
        self.assertEqual(Bail.objects.get(pk=double.pk).irl_trimestre, "")
