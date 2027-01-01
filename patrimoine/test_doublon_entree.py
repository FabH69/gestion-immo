"""Virement d'entrée du relevé (dépôt + premier loyer au prorata) alors que le premier loyer est déjà payé par un
paiement repris de l'historique : le virement remplace ce paiement, sans avance qui s'imputerait sur un loyer suivant
(BOUVET janvier 2027 « payé en partie » 653,33 €). Données fictives."""
from datetime import date
from decimal import Decimal

from . import rapprochement
from .models import Bail, Echeance, LigneReleve, Locataire, Lot, Paiement, Versement
from .test_banque import Base

D = Decimal


class DoublonEntreeTests(Base):
    def setUp(self):
        super().setUp()
        lot = Lot.objects.create(bien=self.bien, designation="Studio")
        self.neuf = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 6, 3), loyer_hc=D("650"), charges=D("50"),
                                        jour_echeance=10, depot_garantie=D("650"))
        self.neuf.locataires.add(Locataire.objects.create(nom="Bouvet", prenom="Lucie"))
        # juin au prorata (653,34) déjà payé par la reprise de l'historique, sans ligne de relevé
        self.juin = Echeance.objects.create(bail=self.neuf, periode=date(2026, 6, 1), nature="loyer", loyer_hc=D("606.67"),
                                            charges=D("46.67"), date_exigibilite=date(2026, 6, 10))
        self.histo = Paiement.recu(self.juin, date(2026, 6, 1), D("653.67"), notes="Repris du suivi historique – BOUVET").versement

    def _janvier(self):
        return Echeance.objects.create(bail=self.neuf, periode=date(2027, 1, 1), nature="loyer", loyer_hc=D("650"), charges=D("50"),
                                       date_exigibilite=date(2027, 1, 10))

    def test_le_virement_remplace_le_paiement_repris(self):
        l = self.ligne("VIR INST MLLE BOUVET LUCIE VIREM", "1303.33", jour=date(2026, 6, 2))
        p = self.proposer(l)
        self.assertEqual(p.remplace, self.histo)
        self.assertEqual(p.part_depot, D("650"))
        self.assertIn("déjà encaissé", p.titre)
        rapprochement.appliquer(l, p)
        l.save()
        self.histo.refresh_from_db()
        self.juin.refresh_from_db()
        self.assertTrue(self.histo.annule)
        self.assertFalse(self.histo.paiements.exists())
        self.assertEqual(self.juin.statut, Echeance.Statut.PAYE)  # 653,33 reçus + 0,01 d'arrondi
        self.assertEqual(self.juin.remise, D("0.01"))
        self.assertEqual(l.versement.avance, 0)
        self.assertEqual(self.neuf.mouvements_depot.get().montant, D("650"))
        janvier = self._janvier()
        Versement.imputer_avances(janvier)
        janvier.refresh_from_db()
        self.assertEqual(janvier.statut, Echeance.Statut.A_PAYER)

    def test_defaire_la_ligne_retablit_le_paiement_repris(self):
        l = self.ligne("VIR INST MLLE BOUVET LUCIE VIREM", "1303.33", jour=date(2026, 6, 2))
        rapprochement.appliquer(l, self.proposer(l))
        l.save()
        rapprochement.derapprocher(LigneReleve.objects.get(pk=l.pk))
        self.histo.refresh_from_db()
        self.juin.refresh_from_db()
        self.assertFalse(self.histo.annule)
        self.assertEqual(self.juin.montant_paye, D("653.34"))
        self.assertEqual((self.juin.statut, self.juin.remise), (Echeance.Statut.PAYE, 0))
        self.assertFalse(self.neuf.mouvements_depot.exists())

    def test_reprise_des_donnees_deja_validees(self):
        # état d'avant la correction : virement validé en « dépôt + avance », avance imputée sur janvier
        l = self.ligne("VIR INST MLLE BOUVET LUCIE VIREM", "1303.33", jour=date(2026, 6, 2))
        v = Versement.objects.create(bail=self.neuf, date=l.date, montant=D("1303.33"), part_depot=D("650"), notes="Relevé")
        v.enregistrer_depot()
        LigneReleve.objects.filter(pk=l.pk).update(versement=v, cree=True, nature="loyer", statut=LigneReleve.Statut.RAPPROCHEE)
        janvier = self._janvier()
        Versement.imputer_avances(janvier)
        janvier.refresh_from_db()
        self.assertEqual(janvier.montant_paye, D("653.33"))

        messages = rapprochement.corriger_doublons_entree()
        self.assertEqual(len(messages), 1)
        janvier.refresh_from_db()
        self.juin.refresh_from_db()
        self.histo.refresh_from_db()
        self.assertEqual((janvier.montant_paye, janvier.statut), (0, Echeance.Statut.A_PAYER))
        self.assertEqual(self.juin.statut, Echeance.Statut.PAYE)
        self.assertTrue(self.histo.annule)
        self.assertEqual(v.avance, 0)
        self.assertEqual(rapprochement.corriger_doublons_entree(), [])  # relancé : rien

    def test_vraie_avance_sans_doublon_gardee(self):
        l = self.ligne("VIR INST MLLE BOUVET LUCIE VIREM", "700.00", jour=date(2026, 12, 28))
        v = Versement.objects.create(bail=self.neuf, date=l.date, montant=D("700"), notes="Relevé")
        LigneReleve.objects.filter(pk=l.pk).update(versement=v, cree=True, nature="loyer", statut=LigneReleve.Statut.RAPPROCHEE)
        janvier = self._janvier()
        Versement.imputer_avances(janvier)
        self.assertEqual(rapprochement.corriger_doublons_entree(), [])
        janvier.refresh_from_db()
        self.assertEqual(janvier.statut, Echeance.Statut.PAYE)
