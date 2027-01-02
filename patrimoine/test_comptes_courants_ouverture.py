"""Comptes courants d'associés : soldes d'ouverture repris du bilan du comptable (lignes « associés » du bilan
d'ouverture), synthèse ouverture / apports / remboursements / solde par associé. Données fictives."""
from datetime import date
from decimal import Decimal as D

from . import rapprochement
from .models import Associe, LigneBilanOuverture, LigneReleve
from .test_banque import Base


class OuvertureComptesCourantsTests(Base):
    def setUp(self):
        super().setUp()
        type(self.proprio).objects.filter(pk=self.proprio.pk).update(type="sci_is")  # comptes courants : sociétés à l'IS
        self.proprio.refresh_from_db()
        Associe.objects.get_or_create(proprietaire=self.proprio, nom="Martin Paul")
        Associe.objects.get_or_create(proprietaire=self.proprio, nom="Durand Anne")
        code = f"societe-{self.proprio.pk}"
        for annee, paul, anne in ((2025, "1000.00", "50.00"), (2026, "1300.00", "50.00")):
            LigneBilanOuverture.objects.create(dossier=code, annee=annee, rubrique="associes", montant=D(paul),
                                               libelle="455001 Compte courant d'associé (Paul)")
            LigneBilanOuverture.objects.create(dossier=code, annee=annee, rubrique="associes", montant=D(anne),
                                               libelle="455002 Compte courant d'associé (Durand Anne)")
        for jour, montant in ((date(2024, 6, 1), "999"), (date(2025, 3, 1), "300"), (date(2026, 2, 1), "-100")):
            l = self.ligne(f"VIR {jour}", montant, jour=jour)
            LigneReleve.objects.filter(pk=l.pk).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="tresorerie", associe="Martin Paul")
        self.url = f"/loyers/comptes-courants/{self.proprio.pk}/"

    def test_associe_reconnu_par_le_prenom(self):
        self.assertEqual(rapprochement.associe_de_la_ligne("455001 CCA (Paul)", ["Martin Paul", "Durand Anne"]), "Martin Paul")
        self.assertEqual(rapprochement.associe_de_la_ligne("455009 CCA (Inconnu)", ["Martin Paul"]), "Inconnu")

    def test_annee_part_du_bilan_d_ouverture(self):
        cc = {c["associe"]: c for c in rapprochement.detail_comptes_courants(self.proprio, None, 2026)}
        self.assertEqual(cc["Martin Paul"]["report"], D("1300.00"))
        self.assertEqual(cc["Martin Paul"]["solde"], D("1200.00"))
        self.assertEqual(cc["Martin Paul"]["remboursements"], D("100"))
        self.assertEqual(cc["Durand Anne"]["report"], D("50.00"))  # sans mouvement : affiché quand même

    def test_annee_precedente_partie_de_son_ouverture(self):
        cc = {c["associe"]: c for c in rapprochement.detail_comptes_courants(self.proprio, None, 2025)}
        # 2024 est déjà dans le solde du comptable au 31/12/2024 : pas ajouté
        self.assertEqual(cc["Martin Paul"]["report"], D("1000.00"))
        self.assertEqual(cc["Martin Paul"]["solde"], D("1300.00"))

    def test_annee_close_finit_sur_le_solde_du_comptable(self):
        # Durand Anne : 50 au 31/12/2024, aucun mouvement 2025 → 50 ; le comptable dit 80 au 31/12/2025
        LigneBilanOuverture.objects.filter(annee=2026, libelle__contains="Durand").update(montant=D("80.00"))
        cc = {c["associe"]: c for c in rapprochement.detail_comptes_courants(self.proprio, None, 2025)}
        anne = cc["Durand Anne"]
        self.assertEqual((anne["report"], anne["solde"], anne["apports"]), (D("50.00"), D("80.00"), D("30.00")))
        self.assertEqual(anne["mouvements"][-1]["type"], "ajustement")
        self.assertNotIn("ajustement", [m["type"] for m in cc["Martin Paul"]["mouvements"]])  # déjà juste : pas de ligne
        # 2026 repart du solde du comptable
        self.assertEqual({c["associe"]: c["report"] for c in rapprochement.detail_comptes_courants(self.proprio, None, 2026)}["Durand Anne"], D("80.00"))
        r = self.client.get(self.url + "?an=2025")
        self.assertContains(r, "Ajustement sur le bilan du comptable au 31/12/2025")

    def test_ouverture_plus_mouvements_egale_solde(self):
        LigneBilanOuverture.objects.filter(annee=2026, libelle__contains="Durand").update(montant=D("10.00"))
        for an in (None, 2024, 2025, 2026):
            for c in rapprochement.detail_comptes_courants(self.proprio, None, an):
                self.assertEqual(c["report"] + c["apports"] - c["remboursements"], c["solde"], (an, c["associe"]))

    def test_toutes_annees_depuis_la_derniere_ouverture(self):
        cc = {c["associe"]: c["solde"] for c in rapprochement.comptes_courants(self.proprio)}
        self.assertEqual(cc, {"Martin Paul": D("1200.00"), "Durand Anne": D("50.00")})

    def test_ecran_synthese(self):
        r = self.client.get(self.url + "?an=2026")
        self.assertContains(r, "Ouverture au 31/12/2025")
        self.assertContains(r, "Synthèse 2026")
        self.assertContains(r, "Solde d'ouverture (bilan du comptable)")
        r = self.client.get(self.url + "?an=2025")
        self.assertNotContains(r, "Comptable au 31/12/2025")  # pas de comparaison avec le comptable
        self.assertContains(r, "Solde au 31/12/2025")

    def test_detail_repliable_par_associe(self):
        r = self.client.get(self.url + "?an=2026")
        html = r.content.decode()
        self.assertEqual(html.count('<details class="bq-carte cc-associe"'), 2)
        self.assertNotIn('class="bq-carte cc-associe" id="cc-1" open', html)  # plusieurs associés : repliés
        self.assertContains(r, "Tout déplier")
        self.assertContains(r, 'href="#cc-1" class="cc-ouvrir"')  # la synthèse déplie le détail de l'associé
        self.assertContains(r, "solde <b>")  # résumé visible replié
        r = self.client.get(self.url + "?an=2026&associe=Martin%20Paul")  # un seul associé choisi : déplié
        self.assertContains(r, 'class="bq-carte cc-associe" id="cc-1" open')


class SciIrSansComptesCourantsTests(Base):
    """SCI à l'IR : pas de comptes courants d'associés suivis (écran, carte du relevé, parcours de clôture)."""

    def setUp(self):
        super().setUp()
        type(self.proprio).objects.filter(pk=self.proprio.pk).update(type="sci_ir")
        self.proprio.refresh_from_db()
        l = self.ligne("VIR APPORT", "500", jour=date(2026, 3, 1))
        LigneReleve.objects.filter(pk=l.pk).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="tresorerie", associe="Martin Paul")

    def test_ecran_absent(self):
        self.assertFalse(self.proprio.tient_comptes_courants)
        r = self.client.get(f"/loyers/comptes-courants/{self.proprio.pk}/")
        self.assertEqual(r.status_code, 404)

    def test_societe_is_garde_l_ecran(self):
        type(self.proprio).objects.filter(pk=self.proprio.pk).update(type="sci_is")
        r = self.client.get(f"/loyers/comptes-courants/{self.proprio.pk}/")
        self.assertEqual(r.status_code, 200)
