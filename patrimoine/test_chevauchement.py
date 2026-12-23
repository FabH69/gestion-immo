"""Nouveau locataire entré avant la fin du préavis de l'ancien : loyer de l'ancien arrêté la veille (loi de 1989, art. 15),
trop-perçu rendu avec le dépôt de garantie ou gardé en avance pour un virement à part."""
from datetime import date
from decimal import Decimal as D

from . import chevauchement
from .models import Bail, Echeance, Locataire, MouvementDepot, Paiement, Versement
from .test_banque import Base


class ChevauchementBase(Base):
    def setUp(self):
        super().setUp()
        self.bail.depot_garantie = D("800")
        self.bail.date_fin, self.bail.actif = date(2026, 11, 30), False  # préavis jusqu'au 30/11
        self.bail.save()
        MouvementDepot.objects.create(bail=self.bail, date=date(2026, 1, 1), montant=D("800"))
        self.nov = self.echeance(self.bail, 11)
        Paiement.recu(self.nov, date(2026, 11, 5), D("840"))  # novembre payé en entier
        self.nouveau = Bail.objects.create(lot=self.bail.lot, type=Bail.Type.NU, date_debut=date(2026, 11, 21),
                                           loyer_hc=D("820"), charges=D("40"))
        self.nouveau.locataires.add(Locataire.objects.create(nom="Martin", prenom="Léa"))


class ChevauchementTests(ChevauchementBase):

    def test_calcul_trop_percu(self):
        c = chevauchement.calcul(self.bail)
        self.assertEqual((c["suivant"], c["fin_loyer"], c["jours"]), (self.nouveau, date(2026, 11, 20), 10))
        # 800 × 20/30 = 533,33 + 40 × 20/30 = 26,67 → 560 dus, 840 payés
        self.assertEqual(c["trop_percu"], D("280.00"))
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_fin, date(2026, 11, 30))  # rien d'enregistré par le calcul

    def test_pas_de_chevauchement(self):
        self.nouveau.date_debut = date(2026, 12, 1)
        self.nouveau.save()
        self.assertIsNone(chevauchement.calcul(self.bail))

    def test_annee_bloquee_rien_propose(self):
        from .models import SaisieBloquee

        SaisieBloquee.bloquer(self.bien, 2026)
        self.assertIsNone(chevauchement.calcul(self.bail))

    def test_appliquer_garde_en_avance(self):
        chevauchement.appliquer(self.bail)
        self.bail.refresh_from_db()
        self.nov.refresh_from_db()
        self.assertEqual((self.bail.date_fin, self.bail.actif), (date(2026, 11, 20), False))
        self.assertEqual((self.nov.total, self.nov.montant_paye, self.nov.statut), (D("560.00"), D("560.00"), Echeance.Statut.PAYE))
        v = Versement.objects.get(bail=self.bail)
        self.assertEqual((v.avance, v.rembourse), (D("280.00"), D("0")))
        self.assertEqual(sum(p.montant for p in Paiement.objects.filter(echeance__bail=self.bail, date__month=11)), D("560.00"))  # recette
        self.assertIsNone(chevauchement.calcul(self.bail))  # appliqué : plus rien à proposer

    def test_mois_suivant_deja_paye_retire(self):
        self.bail.date_fin = date(2026, 12, 15)
        self.bail.save()
        dec = Echeance.objects.create(bail=self.bail, periode=date(2026, 12, 1), loyer_hc=D("800"), charges=D("40"),
                                      date_exigibilite=date(2026, 12, 5))
        Paiement.recu(dec, date(2026, 12, 3), D("840"))
        c = chevauchement.calcul(self.bail)
        self.assertEqual(c["trop_percu"], D("1120.00"))
        chevauchement.appliquer(self.bail, rembourser_le=date(2026, 12, 10))
        self.assertFalse(Echeance.objects.filter(bail=self.bail, periode=date(2026, 12, 1)).exists())
        self.assertEqual(sum(v.rembourse for v in Versement.objects.filter(bail=self.bail)), D("1120.00"))
        self.assertEqual(chevauchement.avance_a_rendre(self.bail), D("0"))

    def test_restitution_rend_le_trop_percu(self):
        url = f"/baux/{self.bail.pk}/depot/restituer/"
        r = self.client.get(url)
        self.assertContains(r, "Nouveau locataire entré avant la fin du préavis")
        self.assertContains(r, "Arrêter son loyer le 20/11/2026")
        self.assertContains(r, "280,00")
        r = self.client.post(url, {"date": "2026-12-10", "mode": "virement", "montant": "800", "arreter_loyer": "on",
                                   "rendre_trop_percu": "on"}, follow=True)
        self.assertContains(r, "virement total à faire au locataire : 1")
        self.assertEqual(self.bail.depot_detenu, D("0"))
        v = Versement.objects.get(bail=self.bail)
        self.assertEqual((v.rembourse, v.date_remboursement, v.avance), (D("280.00"), date(2026, 12, 10), D("0")))

    def test_restitution_trop_percu_a_part(self):
        self.client.post(f"/baux/{self.bail.pk}/depot/restituer/",
                         {"date": "2026-12-10", "mode": "virement", "montant": "800", "arreter_loyer": "on"})
        v = Versement.objects.get(bail=self.bail)
        self.assertEqual((v.rembourse, v.avance), (D("0"), D("280.00")))
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_fin, date(2026, 11, 20))

    def test_restitution_sans_arreter_le_loyer(self):
        self.client.post(f"/baux/{self.bail.pk}/depot/restituer/",
                         {"date": "2026-12-10", "mode": "virement", "montant": "800", "rendre_trop_percu": "on"})
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_fin, date(2026, 11, 30))
        self.assertEqual(Versement.objects.get(bail=self.bail).rembourse, D("0"))

    def test_fiche_du_bail_et_bouton(self):
        r = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/")
        self.assertContains(r, "arrête le 20/11/2026 (loi de 1989, art. 15)")
        self.assertContains(r, "Arrêter son loyer le 20/11/2026")
        r = self.client.post(f"/baux/{self.bail.pk}/arreter-loyer/", follow=True)
        self.assertContains(r, "Trop-perçu à lui rendre : 280")
        self.bail.refresh_from_db()
        self.assertEqual(self.bail.date_fin, date(2026, 11, 20))

    def test_avance_deja_la_proposee_a_la_restitution(self):
        chevauchement.appliquer(self.bail)
        r = self.client.get(f"/baux/{self.bail.pk}/depot/restituer/")
        self.assertContains(r, "Lui rendre le trop-perçu de loyer (280")
        self.assertNotContains(r, "Arrêter son loyer")


class ConserverTests(ChevauchementBase):
    """Bouton « Conserver » : le loyer reste dû jusqu'à la fin du bail (option à retirer de la version commercialisable)."""

    def test_conserver_garde_le_loyer(self):
        r = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/")
        self.assertContains(r, "Conserver jusqu'au 30/11/2026")
        r = self.client.post(f"/baux/{self.bail.pk}/conserver-loyer/", follow=True)
        self.assertContains(r, "Loyer conservé jusqu&#x27;au 30/11/2026")
        self.assertContains(r, "Revenir sur ce choix")
        self.assertNotContains(r, "Arrêter son loyer")
        self.bail.refresh_from_db()
        self.nov.refresh_from_db()
        self.assertTrue(self.bail.loyer_conserve_preavis)
        self.assertEqual((self.bail.date_fin, self.nov.total, self.nov.montant_paye), (date(2026, 11, 30), D("840"), D("840")))
        self.assertIsNone(chevauchement.calcul(self.bail))
        r = self.client.get(f"/baux/{self.bail.pk}/depot/restituer/")
        self.assertNotContains(r, "Nouveau locataire entré avant la fin du préavis")

    def test_revenir_sur_ce_choix(self):
        self.client.post(f"/baux/{self.bail.pk}/conserver-loyer/")
        self.client.post(f"/baux/{self.bail.pk}/conserver-loyer/", {"annuler": "1"})
        self.bail.refresh_from_db()
        self.assertFalse(self.bail.loyer_conserve_preavis)
        self.assertEqual(chevauchement.calcul(self.bail)["trop_percu"], D("280.00"))

    def test_bouton_restitution(self):
        r = self.client.get(f"/baux/{self.bail.pk}/depot/restituer/")
        self.assertContains(r, "Conserver le loyer jusqu'au 30/11/2026")

    def test_reglage_coupe_version_commerciale(self):
        from django.test import override_settings

        chevauchement.conserver(self.bail)
        with override_settings(OPTION_CONSERVER_LOYER_PREAVIS=False):
            self.assertIsNotNone(chevauchement.calcul(self.bail))  # l'arrêt du loyer est de nouveau proposé
            r = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/")
            self.assertContains(r, "Arrêter son loyer le 20/11/2026")
            self.assertNotContains(r, "Conserver")
            self.client.post(f"/baux/{self.bail.pk}/conserver-loyer/", {"annuler": "1"})
            self.bail.refresh_from_db()
            self.assertTrue(self.bail.loyer_conserve_preavis)  # bouton coupé : rien ne change
