"""Parcours compta, lot 1 : un seul mot (« à classer »), une seule année (relevé compris), badge honnête des cartes de
Mes dossiers, « Retenir » coché d'office et page des règles apprises. Données fictives."""
from datetime import date
from decimal import Decimal

from django.test import TestCase

from . import rapprochement
from .models import Pret, PieceComptable, RegleRapprochement
from .test_banque import Base

D = Decimal


class BadgeDossierTests(Base):
    def setUp(self):
        super().setUp()
        self.bien.regime_fiscal = "sci_ir"
        self.bien.comptabilite = "foncier"
        self.bien.save()

    def accueil(self, annee):
        return self.client.get(f"/comptabilite/?annee={annee}").content.decode()

    def test_a_jour_quand_rien_ne_reste(self):
        page = self.accueil(2026)
        self.assertIn("À jour", page)
        self.assertNotIn("à traiter</a>", page)

    def test_lignes_de_releve_et_factures_comptent(self):
        self.ligne("PRLV INCONNU", "-12.00")
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 4, 1), libelle="Importée", montant=D("10"))
        page = self.accueil(2026)
        self.assertIn("2 points à traiter", page)
        self.assertIn("1 facture à classer", page)
        self.assertIn("1 ligne de relevé à classer", page)
        self.assertNotIn("pill-d ok\">À jour", page)

    def test_sortie_sans_justificatif_compte(self):
        l = self.ligne("CB BRICO", "-30.00")
        piece = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 8), libelle="Brico", montant=D("30"), ligne="9")
        l.piece, l.statut, l.nature = piece, l.Statut.RAPPROCHEE, "depense"
        l.save()
        self.assertIn("1 sortie sans justificatif", self.accueil(2026))

    def test_annee_terminee_attestation_manquante_bloquante(self):
        Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Banque", reference="P1", montant=D("100000"),
                            taux=D("1.5"), duree_mois=240, date_premiere_echeance=date(2020, 1, 5))
        page = self.accueil(2025)
        self.assertIn("pill-d ko", page)
        self.assertIn("attestation", page)
        self.assertIn("?next=/comptabilite/", page)
        self.assertNotIn("attestation manquante", self.accueil(2026))  # année en cours : pas encore d'attestation


class VocabulaireTests(Base):
    def test_a_classer_partout(self):
        self.bien.regime_fiscal = "sci_ir"
        self.bien.save()
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 4, 1), libelle="Importée", montant=D("10"))
        page = self.client.get("/comptabilite/?annee=2026").content.decode()
        self.assertIn("Factures importées, à classer", page)
        self.assertNotIn("pas encore saisie", page)


class RetenirTests(Base):
    def test_motif_sans_chiffres(self):
        self.assertEqual(rapprochement.motif_propose("PRLV SEPA EDF 12/11 REF 4587"), "PRLV SEPA EDF")
        self.assertEqual(rapprochement.motif_propose("123 456"), "")
        self.assertLessEqual(len(rapprochement.motif_propose("VIREMENT EN VOTRE FAVEUR DE MONSIEUR DUPONTEL JEAN")), 30)

    def test_retenir_coche_et_regle_creee(self):
        l = self.ligne("PRLV SEPA SYNDIC COPRO 0423", "-300.00")
        r = self.client.get(f"/loyers/releve-de-banque/?compte={self.compte.pk}&onglet=aucune&an=toutes")
        html = r.content.decode()
        self.assertIn('name="retenir" value="1" checked', html)
        self.assertIn('value="PRLV SEPA SYNDIC COPRO"', html)
        self.assertIn("Règles apprises sur ce compte (0)", html)
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depense", "bien": self.bien.pk, "rubrique": "13",
                          "retenir": "1", "motif": "PRLV SEPA SYNDIC COPRO"})
        regle = RegleRapprochement.objects.get()
        self.assertEqual(regle.motif, "PRLV SEPA SYNDIC COPRO")
        suivante = self.ligne("PRLV SEPA SYNDIC COPRO 0524", "-300.00", jour=date(2026, 12, 2))
        self.assertEqual(self.proposer(suivante).certitude, rapprochement.SURE)

    def test_page_des_regles(self):
        RegleRapprochement.objects.create(compte=self.compte, motif="EDF", action=RegleRapprochement.Action.DEPENSE, bien=self.bien)
        self.ligne("PRLV EDF 12", "-40.00")
        r = self.client.get(f"/admin/patrimoine/reglerapprochement/?compte__id__exact={self.compte.pk}")
        self.assertContains(r, "Règles apprises sur le relevé")
        self.assertContains(r, "Les Lilas")


class ATraiterTests(Base):
    URL = "/comptabilite/a-traiter/"

    def test_page_range_par_effort(self):
        f = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 28), fournisseur="EDF", montant=D("86.40"), ligne="6")
        jumelee = self.ligne("PRLV SEPA EDF FACT 1045", "-86.40", date(2026, 11, 12))
        sure = self.ligne("VIR SEPA M DURAND JEAN", "840")
        inconnue = self.ligne("CB TRUC MACHIN", "-17.00")
        PieceComptable.objects.create(bien=self.bien, date=date(2026, 4, 1), libelle="Importée", montant=D("10"))
        r = self.client.get(self.URL)
        self.assertEqual([l.pk for l in r.context["jumelees"]], [jumelee.pk])
        self.assertEqual([l.pk for l in r.context["sures"]], [sure.pk])
        self.assertEqual([l.pk for l in r.context["aucune"]], [inconnue.pk])
        self.assertEqual(r.context["nb_factures"], 1)
        self.assertContains(r, "Facture et paiement trouvés ensemble")
        self.assertContains(r, f"#ligne-{inconnue.pk}")
        # Relier : la facture est payée à la date du relevé
        self.client.post(self.URL, {"action": "valider", "ligne": jumelee.pk})
        f.refresh_from_db()
        self.assertEqual(f.date_paiement, date(2026, 11, 12))
        # Valider les sûres
        self.client.post(self.URL, {"action": "valider_sures", "lignes": [sure.pk]})
        sure.refresh_from_db()
        self.assertEqual(sure.statut, sure.Statut.RAPPROCHEE)

    def test_menu_et_pastille(self):
        self.ligne("CB TRUC", "-17.00")
        page = self.client.get("/comptabilite/").content.decode()
        self.assertIn('href="/comptabilite/a-traiter/"', page)
        self.assertIn("lignes de relevé et factures à classer", page)

    def test_filtre_par_dossier(self):
        self.bien.regime_fiscal = "sci_ir"
        self.bien.save()
        self.ligne("CB TRUC", "-17.00")
        from . import dossiers

        code = dossiers.tous()[0]["code"]
        r = self.client.get(f"{self.URL}?dossier={code}")
        self.assertEqual(len(r.context["aucune"]), 1)
        self.assertEqual(r.context["dossier"]["code"], code)

    def test_pas_de_facture(self):
        l = self.ligne("CB BRICO", "-30.00")
        piece = PieceComptable.objects.create(bien=self.bien, date=date(2026, 11, 8), libelle="Brico", montant=D("30"), ligne="9")
        l.piece, l.statut, l.nature = piece, l.Statut.RAPPROCHEE, "depense"
        l.save()
        self.assertEqual(len(self.client.get(self.URL).context["justificatifs"]), 1)
        self.client.post(self.URL, {"action": "pas_de_facture", "ligne": l.pk})
        self.assertEqual(len(self.client.get(self.URL).context["justificatifs"]), 0)


class ValidationAutoTests(Base):
    def test_sures_validees_toutes_seules_puis_annulees(self):
        sure = self.ligne("VIR SEPA M DURAND JEAN", "840")
        douteuse = self.ligne("CB TRUC MACHIN", "-17.00")
        self.assertEqual(rapprochement.valider_sures(self.compte, auto=True), 1)
        sure.refresh_from_db()
        douteuse.refresh_from_db()
        self.assertIsNotNone(sure.validee_auto)
        self.assertEqual(douteuse.statut, douteuse.Statut.A_TRAITER)
        r = self.client.get("/comptabilite/a-traiter/")
        self.assertContains(r, "validée toute seule")
        self.client.post("/comptabilite/a-traiter/", {"action": "annuler", "ligne": sure.pk})
        sure.refresh_from_db()
        self.assertEqual((sure.statut, sure.validee_auto), (sure.Statut.A_TRAITER, None))

    def test_synchro_valide_seulement_si_option(self):
        from unittest import mock

        from .releves import Ligne, Releve
        from .views import synchro_banque

        synchro = mock.MagicMock(connecte=True, compte=self.compte, banque="Banque fictive")
        lu = Releve("API", [Ligne(date(2026, 11, 8), "VIR SEPA M DURAND JEAN", D("840"))])
        with mock.patch.object(synchro_banque.enable_banking, "recuperer", return_value=lu):
            synchro_banque.synchroniser(None, synchro)
        self.assertEqual(self.compte.lignes.get().statut, "a_traiter")
        self.compte.lignes.all().delete()
        self.compte.validation_auto = True
        self.compte.save()
        with mock.patch.object(synchro_banque.enable_banking, "recuperer", return_value=lu):
            imp = synchro_banque.synchroniser(None, synchro)
        ligne = self.compte.lignes.get()
        self.assertEqual(ligne.statut, ligne.Statut.RAPPROCHEE)
        self.assertIsNotNone(ligne.validee_auto)
        self.assertEqual(imp.validees_auto, 1)
        self.assertIn("1 sûre(s) validée(s)", synchro.dernier_message)
