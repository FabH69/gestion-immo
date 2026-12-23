"""Dépôt de garantie rattaché au bail en cours à sa date : locataire passé du Studio au T1 bis (cas MALGUID-AURIEL)."""
import importlib
from datetime import date
from decimal import Decimal as D

from django.apps import apps
from django.urls import reverse

from . import fiches
from .models import Bail, Locataire, Lot, MouvementDepot, Versement
from .test_banque import Base

T = MouvementDepot.Type


class DepotBonBailTests(Base):
    def setUp(self):
        super().setUp()
        self.loc = Locataire.objects.create(nom="Malguid", prenom="Tristan")
        self.studio = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation="Studio"), type=Bail.Type.MEUBLE,
                                          date_debut=date(2025, 7, 25), date_fin=date(2026, 3, 19), actif=False,
                                          loyer_hc=D("600"), charges=D("0"), jour_echeance=5, depot_garantie=D("1200"))
        self.t1 = Bail.objects.create(lot=Lot.objects.create(bien=self.bien, designation="T1 bis"), type=Bail.Type.MEUBLE,
                                      date_debut=date(2026, 3, 20), loyer_hc=D("700"), charges=D("70"), jour_echeance=5,
                                      depot_garantie=D("1400"))
        for b in (self.studio, self.t1):
            b.locataires.add(self.loc)

    def _donnees_fausses(self):
        """Comme en prod : la caution de 2025 sur le T1 bis, puis le transfert du Studio vers le T1 bis + complément."""
        v = Versement.objects.create(bail=self.t1, date=date(2025, 7, 25), montant=D("1200"), part_depot=D("1200"))
        v.enregistrer_depot()
        MouvementDepot.objects.create(bail=self.studio, type=T.RESTITUTION, date=date(2026, 3, 20), montant=D("1200"))
        MouvementDepot.objects.create(bail=self.t1, date=date(2026, 3, 20), montant=D("1200"), justification="Transfert")
        MouvementDepot.objects.create(bail=self.t1, date=date(2026, 3, 20), montant=D("200"), justification="Complément")
        return v

    def test_paiement_hors_bail_reconnu(self):
        msg = self.t1.erreur_paiement_hors_bail(date(2025, 7, 25))
        self.assertIn("Studio", msg)
        self.assertEqual(self.t1.erreur_paiement_hors_bail(date(2026, 1, 15)), "")  # dépôt avant l'entrée (≤ 4 mois) : admis
        self.assertEqual(self.studio.erreur_paiement_hors_bail(date(2025, 7, 25)), "")

    def test_migration_remet_la_caution_sur_le_studio(self):
        v = self._donnees_fausses()
        self.assertEqual(self.t1.depot_detenu, D("2600"))
        importlib.import_module("patrimoine.migrations.0130_depots_sur_le_bon_bail").remettre_sur_le_bon_bail(apps, None)
        self.assertEqual(Bail.objects.get(pk=self.t1.pk).depot_detenu, D("1400"))
        self.assertEqual(Bail.objects.get(pk=self.studio.pk).depot_detenu, D("0"))
        v.refresh_from_db()
        self.assertEqual(v.bail, self.studio)

    def test_fiche_signale_plus_que_prevu(self):
        self._donnees_fausses()
        f = fiches.Fiche("x")
        fiches._depot(f, Bail.objects.get(pk=self.t1.pk))
        self.assertIn("plus que les", f.bref[0]["detail"])
        self.assertEqual(f.bref[0]["classe"], "orange")

    def test_encaisser_refuse_le_mauvais_bail(self):
        r = self.client.post(reverse("admin:patrimoine_echeance_virement"), {
            "etape": "repartir", "bail": self.t1.pk, "date": "2025-07-25", "montant": "1800", "mode": "virement", "part_depot": "1200"})
        self.assertContains(r, "louait")
        self.assertFalse(Versement.objects.filter(bail=self.t1).exists())

    def test_encaisser_depot_refuse_le_mauvais_bail(self):
        r = self.client.post(reverse("depot_bail", args=[self.t1.pk, "encaisser"]),
                             {"date": "2025-07-25", "montant": "1200", "mode": "virement"})
        self.assertContains(r, "louait")
        self.assertFalse(MouvementDepot.objects.filter(bail=self.t1).exists())
