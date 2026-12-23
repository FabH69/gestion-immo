"""TVA des sociétés assujetties : comptes hors taxe, TVA collectée et déductible, déclarations CA3 / CA12, bilan, FEC."""
from datetime import date
from decimal import Decimal

from django.urls import reverse

from . import compta, export_fec as ef, plaquette as pq, rapprochement, tva
from .models import (Bail, CompteBancaire, DeclarationTVA, Echeance, Immobilisation, LigneReleve, PieceComptable, Proprietaire,
                     Versement)
from .test_plaquette import PlaquetteBase

D = Decimal


class TvaBase(PlaquetteBase):
    def setUp(self):
        super().setUp()
        self.sarl.type = Proprietaire.Type.SCI_IS
        self.sarl.tva_regime = "trimestriel"
        self.sarl.tva_numero = "FR12123456789"
        self.sarl.save()
        self.lot.taux_tva = "20"
        self.lot.save()
        self.compte = CompteBancaire.objects.create(proprietaire=self.sarl, nom="CM SCI", banque="Banque fictive")
        from . import dossiers

        self.dossier = dossiers.trouver(self.code)

    def loyers(self, ttc="1200"):
        """Loyer de 1 200 € TTC chaque mois de 2025, payé le 6 (décembre payé le 8 janvier 2026)."""
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=D(ttc))
        for m in range(1, 13):
            e = Echeance.objects.create(bail=bail, periode=date(2025, m, 1), loyer_hc=D(ttc), date_exigibilite=date(2025, m, 5))
            jour = date(2025, m, 6) if m < 12 else date(2026, 1, 8)
            Versement.objects.create(bail=bail, date=jour, montant=D(ttc)).repartir([(e, D(ttc))])
        return bail

    def facture_tva(self, rubrique, ttc, tva_, jour=date(2025, 6, 1)):
        return PieceComptable.objects.create(bien=self.bien, rubrique=rubrique, montant=D(ttc), montant_tva=D(tva_), date=jour,
                                             date_paiement=jour, fournisseur="Artisan")

    def ligne(self, libelle, montant, jour, nature=""):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle=libelle, montant=D(montant), nature=nature,
                                          statut=LigneReleve.Statut.RAPPROCHEE if nature else LigneReleve.Statut.A_TRAITER,
                                          empreinte=LigneReleve.calculer_empreinte(self.compte.pk, jour, D(montant), libelle,
                                                                                   LigneReleve.objects.count()))


class ComptesHorsTaxeTests(TvaBase):
    def test_facture_comptee_hors_taxe(self):
        self.facture_tva("entretien", "1200", "200")
        self.assertEqual(compta.detail_bien(self.bien, 2025, 12)["entretien"][6]["montant"], D(1000))
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["externes"], D(1000))

    def test_sans_tva_rien_ne_change(self):
        self.sarl.tva_regime = ""
        self.sarl.save()
        self.facture_tva("entretien", "1200", "200")
        self.assertEqual(compta.detail_bien(self.bien, 2025, 12)["entretien"][6]["montant"], D(1200))

    def test_avant_la_date_d_assujettissement(self):
        self.sarl.tva_depuis = date(2025, 7, 1)
        self.sarl.save()
        self.facture_tva("entretien", "1200", "200")  # juin : avant l'option
        self.facture_tva("entretien", "600", "100", date(2025, 9, 1))
        d = compta.detail_bien(self.bien, 2025, 12)["entretien"]
        self.assertEqual((d[6]["montant"], d[9]["montant"]), (D(1200), D(500)))

    def test_chiffre_d_affaires_hors_taxe(self):
        self.loyers()
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["ca"], D(12000))

    def test_immobilisation_hors_taxe(self):
        from . import amortissements

        p = self.facture_tva("immobilisation", "6000", "1000")
        immo, _ = amortissements.depuis_facture(p, categorie="agencements", duree=10)
        self.assertEqual(immo.valeur, D(5000))


class DeclarationsTests(TvaBase):
    def test_trimestres_collectee_deductible_et_due(self):
        self.loyers()
        self.facture_tva("entretien", "1200", "200")
        decl = tva.declarations_de(self.sarl, 2025)
        self.assertEqual([d["libelle"] for d in decl][:2], ["1er trimestre 2025", "2e trimestre 2025"])
        t1, t2, _, t4 = decl
        self.assertEqual((t1["base_imposable"], t1["brute"], t1["due"]), (D(3000), D(600), D(600)))
        self.assertEqual(t1["par_taux"][0]["ligne"], "08")
        self.assertEqual((t2["abs"], t2["due"]), (D(200), D(400)))
        self.assertEqual(t4["brute"], D(400))  # décembre payé en janvier : TVA exigible en 2026

    def test_credit_reporte_puis_rembourse(self):
        self.loyers()
        self.facture_tva("immobilisation", "12000", "2000", date(2025, 8, 1))
        t1, t2, t3, t4 = tva.declarations_de(self.sarl, 2025)
        self.assertEqual((t3["immos"], t3["credit"], t3["a_reporter"]), (D(2000), D(1400), D(1400)))
        self.assertEqual((t4["credit_reporte"], t4["credit"]), (D(1400), D(1000)))
        DeclarationTVA.objects.create(proprietaire=self.sarl, debut=date(2025, 7, 1), fin=date(2025, 9, 30), remboursement=D(800))
        t4 = tva.declarations_de(self.sarl, 2025)[3]
        self.assertEqual((t4["credit_reporte"], t4["credit"]), (D(600), D(200)))
        # le crédit de fin d'année passe sur la 1re déclaration de 2026
        self.assertEqual(tva.declarations_de(self.sarl, 2026)[0]["credit_reporte"], D(200))

    def test_loyers_exoneres_en_e2(self):
        self.lot.taux_tva = ""
        self.lot.save()
        self.loyers()
        t1 = tva.declarations_de(self.sarl, 2025)[0]
        self.assertEqual((t1["exonere"], t1["brute"]), (D(3600), D(0)))
        self.assertEqual(pq.calculer(self.dossier, 2025)["t"]["ca"], D(14400))  # pas de TVA : TTC = HT

    def test_ca12_annuelle_avec_acomptes(self):
        self.sarl.tva_regime = "simplifie"
        self.sarl.save()
        self.loyers()
        DeclarationTVA.objects.create(proprietaire=self.sarl, debut=date(2025, 1, 1), fin=date(2025, 12, 31), acomptes=D(1500))
        (a,) = tva.declarations_de(self.sarl, 2025)
        self.assertEqual((a["brute"], a["due"], a["solde_a_payer"]), (D(2200), D(2200), D(700)))


class BilanEtFecTests(TvaBase):
    def donnees(self):
        self.loyers()
        self.facture_tva("entretien", "1200", "200")
        for jour, m in ((date(2025, 4, 20), "-600"), (date(2025, 7, 20), "-400"), (date(2025, 10, 20), "-600")):
            self.ligne("PRLV SEPA DGFIP TVA", m, jour, nature="tva")

    def test_tva_a_payer_au_bilan(self):
        self.donnees()
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertIn({"libelle": tva.LIBELLE_DETTE, "montant": D(400)}, b["postes"]["dettes"])  # 2 200 − 200 − 1 600 payés
        self.assertEqual(b["ecart"], 0)

    def test_credit_de_tva_a_l_actif_et_reprise_l_annee_suivante(self):
        self.facture_tva("immobilisation", "12000", "2000", date(2025, 8, 1))
        b = pq.calculer(self.dossier, 2025)["bilan"]
        self.assertIn({"libelle": tva.LIBELLE_CREDIT, "montant": D(2000)}, b["postes"]["autre_actif"])
        self.ligne("DGFIP REMBOURSEMENT CREDIT TVA", "2000", date(2026, 3, 10), nature="tva")
        b26 = pq.calculer(self.dossier, 2026)["bilan"]
        self.assertFalse([x for x in b26["postes"]["autre_actif"] if tva.est_ligne_tva(x["libelle"])])

    def test_fec_comptes_de_tva(self):
        self.donnees()
        x = ef.exporter(self.dossier, 2025)
        self.assertTrue(x.ok, x.controles)
        self.assertEqual(x.ecart_bilan, 0)
        s = x.soldes
        self.assertEqual(s["615200"], D(1000))
        self.assertEqual(s["706000"], D(-12000))
        self.assertEqual(s["445510"], D(-400))  # TVA à décaisser au 31/12
        self.assertEqual(s["445660"], D(0))  # soldée par les déclarations
        self.assertEqual(s["445710"], D(0))
        libelles = [e.libelle for e in x.ecritures]
        self.assertIn("Déclaration de TVA – 2e trimestre 2025", libelles)

    def test_fec_sans_tva_inchange(self):
        self.sarl.tva_regime = ""
        self.sarl.save()
        self.loyers()
        x = ef.exporter(self.dossier, 2025)
        self.assertTrue(x.ok, x.controles)
        self.assertFalse([c for c in x.soldes if c.startswith("445")])


class ReleveEtPageTests(TvaBase):
    def test_releve_propose_paiement_de_tva(self):
        l = self.ligne("PRLV SEPA DGFIP TVA 3310CA3", "-600", date(2025, 4, 20))
        p = rapprochement.proposer(l, rapprochement.Contexte(CompteBancaire.objects.get(pk=self.compte.pk)))
        self.assertEqual(p.nature, "tva")

    def test_releve_choix_tva_enregistre(self):
        l = self.ligne("PRLV SEPA DGFIP", "-600", date(2025, 4, 20))
        r = self.client.post(reverse("releve_banque") + f"?compte={self.compte.pk}",
                             {"ligne": l.pk, "action": "choisir", "nature": "tva"})
        self.assertIn(r.status_code, (200, 302))
        l.refresh_from_db()
        self.assertEqual((l.nature, l.statut), ("tva", LigneReleve.Statut.RAPPROCHEE))

    def test_page_tva_et_suivi(self):
        self.loyers()
        self.facture_tva("immobilisation", "12000", "2000", date(2025, 8, 1))
        url = reverse("tva_dossier", args=[self.code]) + "?annee=2025"
        r = self.client.get(url + "&periode=2025-07-01")
        self.assertContains(r, "3310-CA3-SD")
        self.assertContains(r, "Crédit de TVA (ligne 23 − ligne 16)")
        r = self.client.post(url, {"periode": "2025-07-01", "deposee_le": "2025-10-15", "remboursement": "800,00", "acomptes": "0"})
        self.assertEqual(r.status_code, 302)
        d = DeclarationTVA.objects.get(proprietaire=self.sarl, debut=date(2025, 7, 1))
        self.assertEqual((d.deposee_le, d.remboursement), (date(2025, 10, 15), D(800)))
        self.assertContains(self.client.get(reverse("dossier_compta", args=[self.code])), reverse("tva_dossier", args=[self.code]))

    def test_page_societe_sans_tva(self):
        self.sarl.tva_regime = ""
        self.sarl.save()
        r = self.client.get(reverse("tva_dossier", args=[self.code]) + "?annee=2025")
        self.assertContains(r, "n'est pas soumise à la TVA")

    def test_fiches_proprietaire_et_lot(self):
        self.assertContains(self.client.get(reverse("admin:patrimoine_proprietaire_change", args=[self.sarl.pk])), "Régime de TVA")
        self.assertContains(self.client.get(reverse("admin:patrimoine_lot_change", args=[self.lot.pk])), "TVA sur les loyers")
