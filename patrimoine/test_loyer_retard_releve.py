"""Loyer payé en retard sur le relevé : il règle le mois le plus ancien, jamais le mois en cours tout seul (Chazay,
décembre 2026 « payé » à tort) ; carte d'accueil des impayés à partir de 5 jours. Données fictives."""
from datetime import date, timedelta

from django.utils import timezone

from . import rapprochement
from .models import Echeance, LigneReleve, Paiement
from .templatetags.tableau_bord import JOURS_IMPAYE, _donnees_tableau_de_bord
from .test_banque import Base, D


class LoyerEnRetardSurLeReleveTests(Base):
    def setUp(self):
        super().setUp()
        Echeance.generer_pour_mois(date(2026, 12, 1))  # novembre et décembre dus, 840 € chacun

    def test_virement_de_decembre_regle_novembre_et_reste_a_verifier(self):
        l = self.ligne("VIR DURAND JEAN", "840", date(2026, 12, 2))
        p = self.proposer(l)
        self.assertEqual([e.periode for e, _ in p.parts], [date(2026, 10, 1)])  # le plus ancien dû (octobre)
        self.assertEqual(p.certitude, rapprochement.VERIFIER)
        self.assertIn("le plus ancien est réglé en premier", p.pourquoi)

    def test_validation_auto_ne_paie_plus_decembre_a_tort(self):
        Paiement.recu(self.echeance(self.bail, 10), date(2026, 10, 5), D("840"))
        self.ligne("VIR DURAND JEAN", "840", date(2026, 12, 2))
        rapprochement.valider_sures(self.compte, auto=True)
        self.assertEqual(self.echeance(self.bail, 12).statut, Echeance.Statut.A_PAYER)
        self.assertEqual(self.echeance(self.bail, 11).statut, Echeance.Statut.A_PAYER)
        self.assertEqual(LigneReleve.objects.get().statut, LigneReleve.Statut.A_TRAITER)

    def test_un_seul_loyer_du_reste_sur(self):
        for m in (10, 11):
            Paiement.recu(self.echeance(self.bail, m), date(2026, m, 5), D("840"))
        p = self.proposer(self.ligne("VIR DURAND JEAN", "840", date(2026, 12, 2)))
        self.assertEqual(([e.periode for e, _ in p.parts], p.certitude), ([date(2026, 12, 1)], rapprochement.SURE))

    def test_paiement_deja_saisi_a_quelques_centimes_relie_sans_doublon(self):
        """Novembre encaissé à la main (700,33 €) puis le virement (700 €) arrive : relié, décembre n'est pas payé."""
        v = Paiement.recu(self.echeance(self.bail, 10), date(2026, 12, 1), D("840.33")).versement
        p = self.proposer(self.ligne("VIR DURAND JEAN", "840", date(2026, 12, 2)))
        self.assertEqual(p.versement, v)
        self.assertFalse(p.parts)


class ImpayesCinqJoursTests(Base):
    def test_carte_accueil_compte_a_partir_de_5_jours(self):
        self.assertEqual(JOURS_IMPAYE, 5)
        aujourdhui = timezone.localdate()
        Echeance.objects.all().delete()
        e = Echeance.objects.create(bail=self.bail, periode=aujourdhui.replace(day=1), loyer_hc=D("800"), charges=D("40"),
                                    date_exigibilite=aujourdhui - timedelta(days=6))
        tb = _donnees_tableau_de_bord()
        self.assertEqual((tb["nb_impayes"], tb["jours_impaye"]), (1, 5))
        e.date_exigibilite = aujourdhui - timedelta(days=4)
        e.save()
        tb = _donnees_tableau_de_bord()
        self.assertEqual((tb["nb_impayes"], tb["nb_recents"]), (0, 1))


class ExpliquerLoyersTests(Base):
    def test_commande_explique_loyers_et_paiements(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Versement

        v = Versement.objects.create(bail=self.garage, date=date(2026, 10, 1), montant=D("130"))
        v.repartir([(self.echeance(self.garage, 10), D("65"))])
        sortie = StringIO()
        call_command("expliquer_loyers", "Garage", "--depuis", "2026-01", stdout=sortie)
        texte = sortie.getvalue()
        self.assertIn("Loyer 10/2026", texte)
        self.assertIn("[Payé]", texte)
        self.assertIn("avance non utilisée 65,00 €", texte)
