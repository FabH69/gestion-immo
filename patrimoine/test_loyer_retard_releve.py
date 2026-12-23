"""Loyer payé en retard sur le relevé : il règle le mois le plus ancien, jamais le mois en cours tout seul (Chazay,
décembre 2026 « payé » à tort) ; carte d'accueil des impayés à partir de 5 jours. Données fictives."""
from datetime import date, timedelta

from django.utils import timezone

from . import rapprochement
from .models import Bail, Echeance, LigneReleve, Paiement, Versement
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


class VieuxVirementTests(Base):
    """Johannel : deux virements du relevé du 16/09/2025 (130 €) réglaient octobre à décembre 2026."""

    def setUp(self):
        super().setUp()
        Bail.objects.filter(pk=self.garage.pk).update(date_debut=date(2021, 7, 1))
        self.garage.refresh_from_db()
        Echeance.generer_pour_mois(date(2026, 12, 1))

    def test_virement_de_2025_ne_regle_pas_les_loyers_de_2026(self):
        p = self.proposer(self.ligne("VIR FABRICE JOHANNEL", "130", date(2025, 9, 16)))
        self.assertEqual(p.parts, [])
        self.assertEqual(p.certitude, rapprochement.VERIFIER)

    def test_virement_recent_regle_toujours_deux_mois(self):
        p = self.proposer(self.ligne("VIR FABRICE JOHANNEL", "130", date(2026, 10, 3)))
        self.assertEqual([e.periode.month for e, _ in p.parts], [10, 11])

    def test_vieille_avance_jamais_imputee_sur_un_nouveau_loyer(self):
        Versement.objects.create(bail=self.garage, date=date(2025, 9, 16), montant=D("130"))
        e = Echeance.objects.create(bail=self.garage, periode=date(2027, 1, 1), loyer_hc=D("65"), charges=D("0"),
                                    date_exigibilite=date(2027, 1, 1))
        Versement.imputer_avances(e)
        e.refresh_from_db()
        self.assertEqual(e.statut, Echeance.Statut.A_PAYER)

    def test_migration_rend_les_loyers_dus(self):
        import importlib

        from django.apps import apps

        v = Versement.objects.create(bail=self.garage, date=date(2025, 9, 16), montant=D("130"))
        v.repartir([(self.echeance(self.garage, 10), D("65")), (self.echeance(self.garage, 11), D("65"))])
        l = self.ligne("VIR FABRICE JOHANNEL", "130", date(2025, 9, 16))
        LigneReleve.objects.filter(pk=l.pk).update(versement=v, statut=LigneReleve.Statut.RAPPROCHEE)
        recent = Paiement.recu(self.echeance(self.garage, 12), date(2026, 12, 1), D("65"))
        importlib.import_module("patrimoine.migrations.0136_loyers_payes_par_un_vieux_virement").retirer(apps, None)
        self.assertEqual([self.echeance(self.garage, m).statut for m in (10, 11, 12)],
                         [Echeance.Statut.A_PAYER, Echeance.Statut.A_PAYER, Echeance.Statut.PAYE])
        v.refresh_from_db()
        self.assertEqual(v.avance, D("130"))
        self.assertTrue(Paiement.objects.filter(pk=recent.pk).exists())


class AffecterVieilleAvanceTests(VieuxVirementTests):
    def test_affecter_ne_regle_que_l_annee_du_virement(self):
        from django.contrib.auth.models import User

        e = Echeance.objects.create(bail=self.garage, periode=date(2025, 12, 1), loyer_hc=D("65"), charges=D("0"),
                                    date_exigibilite=date(2025, 12, 1))
        v = Versement.objects.create(bail=self.garage, date=date(2025, 9, 16), montant=D("130"))
        self.client.force_login(User.objects.filter(is_superuser=True).first())
        self.client.post("/admin/patrimoine/versement/", {"action": "affecter_avance", "_selected_action": [v.pk], "appliquer": "1"})
        e.refresh_from_db()
        self.assertEqual(e.statut, Echeance.Statut.PAYE)
        self.assertEqual(self.echeance(self.garage, 10).statut, Echeance.Statut.A_PAYER)  # octobre 2026 pas touché
        v.refresh_from_db()
        self.assertEqual(v.avance, D("65"))


class MoisReglesALaMainTests(VieuxVirementTests):
    """330 € le 06/05/2025 = janvier à avril 2025 (65 €) + 70 € en mai : 5 € payés en trop."""

    def test_changer_avec_mois_regles_cree_les_loyers_manquants(self):
        l = self.ligne("VIR FABRICE JOHANNEL", "330", date(2025, 5, 6))
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "choisir", "ligne": l.pk, "nature": "loyer", "bail": self.garage.pk,
                              "mois_du": "2025-01", "mois_au": "2025-05"}, follow=True)
        self.assertEqual(r.status_code, 200)
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.RAPPROCHEE)
        loyers = Echeance.objects.filter(bail=self.garage, periode__year=2025).order_by("periode")
        self.assertEqual([(e.periode.month, e.statut) for e in loyers], [(m, Echeance.Statut.PAYE) for m in range(1, 6)])
        self.assertEqual(l.versement.avance, D("5"))
        self.assertEqual(self.echeance(self.garage, 10).statut, Echeance.Statut.A_PAYER)  # 2026 pas touché

    def test_mois_hors_bail_refuse(self):
        from . import rapprochement as r

        l = self.ligne("VIR FABRICE JOHANNEL", "130", date(2025, 5, 6))
        p, erreur = r.loyers_des_mois(l, self.garage, "2020-01", "2020-02")
        self.assertIsNone(p)
        self.assertIn("en dehors des dates du bail", erreur)


class RepriseJohannel330Tests(VieuxVirementTests):
    """deploiement/maj_johannel_2025.py : lancé par la mise à jour, règle janvier à mai 2025 avec la ligne du 06/05/2025."""

    def lancer(self):
        from pathlib import Path
        from django.conf import settings
        exec(open(Path(settings.BASE_DIR) / "deploiement" / "maj_johannel_2025.py", encoding="utf-8").read(), {"__name__": "maj"})

    def test_regle_janvier_a_mai_2025(self):
        l = self.ligne("VIR FABRICE JOHANNEL", "330", date(2025, 5, 6))
        self.lancer()
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.RAPPROCHEE)
        for m in range(1, 6):
            self.assertEqual(Echeance.objects.get(bail=self.garage, periode=date(2025, m, 1)).statut, Echeance.Statut.PAYE)
        self.assertEqual(l.versement.avance, D("5"))
        self.assertEqual(self.echeance(self.garage, 10).statut, Echeance.Statut.A_PAYER)
        self.lancer()  # deuxième passage : rien de plus
        self.assertEqual(Versement.objects.filter(date=date(2025, 5, 6)).count(), 1)

    def test_regle_juillet_et_aout_2025(self):
        l = self.ligne("VIR FABRICE JOHANNEL", "130", date(2025, 7, 10))
        self.lancer()
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.RAPPROCHEE)
        self.assertEqual([Echeance.objects.get(bail=self.garage, periode=date(2025, m, 1)).statut for m in (7, 8)],
                         [Echeance.Statut.PAYE] * 2)
        self.assertEqual(l.versement.avance, D("0"))
        self.assertFalse(Echeance.objects.filter(bail=self.garage, periode=date(2025, 6, 1)).exists())
