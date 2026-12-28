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
