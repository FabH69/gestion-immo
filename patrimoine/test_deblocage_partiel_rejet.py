"""Relevé de banque : déblocage d'un prêt (en une ou plusieurs fois, frais retenus), échéance prélevée en partie faute de
provision et son complément, rejet du paiement d'une facture (elle redevient à payer). Données fictives."""
from datetime import date
from decimal import Decimal

from . import controles, echeances_pret, export_fec as ef, rapprochement
from .models import CompteBancaire, LigneReleve, PieceComptable, Pret
from .test_banque import Base
from .test_export_fec import ExportBase

D = Decimal


class DeblocageTests(Base):
    def setUp(self):
        super().setUp()
        self.pret = Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Crédit Mutuel", reference="00020028111",
                                        montant=D("100000"), taux=D("2"), duree_mois=240, date_premiere_echeance=date(2026, 3, 5))
        self.url = f"/loyers/releve-de-banque/?compte={self.compte.pk}"

    def test_versement_du_capital_reconnu(self):
        p = self.proposer(self.ligne("VIR DEBLOCAGE PRET 200281 11", "100000", date(2026, 2, 1)))
        self.assertEqual((p.nature, p.pret, p.certitude, p.frais), ("deblocage", self.pret, rapprochement.SURE, 0))
        # sans libellé : reconnu au montant du capital, à vérifier
        p = self.proposer(self.ligne("VIR CREDIT MUTUEL", "100000", date(2026, 2, 2)))
        self.assertEqual((p.nature, p.certitude), ("deblocage", rapprochement.VERIFIER))

    def test_frais_retenus_proposes_puis_defaits(self):
        l = self.ligne("DEBLOCAGE PRET 200281 11", "99150", date(2026, 2, 1))
        p = self.proposer(l)
        self.assertEqual(p.frais, D("850"))
        rapprochement.appliquer(l, p)
        l.refresh_from_db()
        self.assertEqual((l.nature, l.pret, l.piece.montant, l.piece.ligne, l.piece.date_paiement), ("deblocage", self.pret, D("850"), "17", l.date))
        self.assertEqual(echeances_pret.total_debloque(self.pret), D("100000"))
        piece = l.piece_id
        rapprochement.derapprocher(l)
        self.assertFalse(PieceComptable.objects.filter(pk=piece).exists())
        self.assertEqual(echeances_pret.total_debloque(self.pret), 0)

    def test_choix_manuel_en_plusieurs_fois(self):
        l1 = self.ligne("VIR BANQUE", "40000", date(2026, 1, 10))
        r = self.client.post(self.url, {"action": "choisir", "ligne": l1.pk, "nature": "deblocage", "pret": self.pret.pk, "frais_deblocage": ""})
        self.assertEqual(r.status_code, 302)
        l1.refresh_from_db()
        self.assertEqual((l1.nature, l1.pret, l1.piece), ("deblocage", self.pret, None))
        # le reste à débloquer est reconnu au montant, avec l'alerte s'il en reste encore
        l2 = self.ligne("VIR BANQUE", "60000", date(2026, 2, 10))
        ctx = rapprochement.Contexte(self.compte)
        p = rapprochement.proposer(l2, ctx)
        self.assertEqual((p.nature, p.pret), ("deblocage", self.pret))
        self.assertEqual(rapprochement.controles(l2, p, ctx), [])
        l3 = self.ligne("VIR BANQUE", "5000", date(2026, 2, 11))
        p = rapprochement.Proposition("deblocage", rapprochement.VERIFIER, pret=self.pret)
        self.assertIn("il restera 55 000,00 € du prêt à débloquer", rapprochement.controles(l3, p, ctx)[0])

    def test_choix_refuse_sur_une_sortie(self):
        l = self.ligne("PRLV", "-500", date(2026, 3, 5))
        self.client.post(self.url, {"action": "choisir", "ligne": l.pk, "nature": "deblocage", "pret": self.pret.pk})
        l.refresh_from_db()
        self.assertEqual(l.statut, LigneReleve.Statut.A_TRAITER)

    def test_choix_dans_la_fenetre(self):
        self.ligne("VIR BANQUE", "100000", date(2026, 2, 1))
        html = self.client.get(self.url + "&onglet=toutes").content.decode()
        self.assertIn('value="deblocage"', html)
        self.assertIn('name="frais_deblocage"', html)


class EcheancePartielleTests(Base):
    def setUp(self):
        super().setUp()
        self.pret = Pret.objects.create(proprietaire=self.proprio, bien=self.bien, banque="Crédit Mutuel", reference="P77",
                                        montant=D("100000"), taux=D("2"), duree_mois=240, date_premiere_echeance=date(2025, 1, 5))
        e = next(x for x in self.pret.echeancier() if x["date"] == date(2026, 11, 5))
        self.du = (e["mensualite"] + e["assurance"]).quantize(D("0.01"))

    def valider(self, ligne):
        ctx = rapprochement.Contexte(self.compte)
        p = rapprochement.proposer(ligne, ctx)
        alertes = rapprochement.controles(ligne, p, ctx)
        rapprochement.appliquer(ligne, p)
        ligne.refresh_from_db()
        return p, alertes

    def test_prelevement_partiel_puis_complement(self):
        p, alertes = self.valider(self.ligne("ECH PRET CAP+IN", "-200", date(2026, 11, 5)))
        self.assertEqual(p.nature, "pret")
        self.assertIn("prélevée en partie", p.titre)
        self.assertIn("prélèvement partiel", alertes[0])
        reste = self.du - 200
        l1 = LigneReleve.objects.get(montant=D("-200"))
        self.assertEqual(l1.echeance_pret, date(2026, 11, 5))
        self.assertIn("reste", l1.note)
        self.assertEqual([e.reste for e in echeances_pret.partielles(self.pret)], [reste])
        self.assertEqual(len(controles.echeances_prelevees_en_partie()), 1)
        # complément prélevé 12 jours plus tard, sans libellé de prêt : reconnu au reste à prélever
        p, alertes = self.valider(self.ligne("PRLV SEPA CM", str(-reste), date(2026, 11, 17)))
        self.assertEqual((p.nature, p.echeance), ("pret", date(2026, 11, 5)))
        self.assertIn("Complément", p.titre)
        self.assertEqual(alertes, [])
        self.assertEqual(echeances_pret.partielles(self.pret), [])
        self.assertEqual(controles.echeances_prelevees_en_partie(), [])

    def test_echeance_entiere_inchangee(self):
        p, alertes = self.valider(self.ligne("ECH PRET CAP+IN", str(-self.du), date(2026, 11, 5)))
        self.assertNotIn("partie", p.titre)
        self.assertEqual(alertes, [])
        self.assertEqual(LigneReleve.objects.get().echeance_pret, date(2026, 11, 5))

    def test_derapprocher_efface_l_echeance(self):
        self.valider(self.ligne("ECH PRET CAP+IN", "-200", date(2026, 11, 5)))
        l = LigneReleve.objects.get()
        rapprochement.derapprocher(l)
        self.assertIsNone(l.echeance_pret)
        self.assertEqual(echeances_pret.partielles(self.pret), [])


class RejetFactureTests(Base):
    def setUp(self):
        super().setUp()
        self.facture = PieceComptable.objects.create(bien=self.bien, date=date(2026, 10, 20), fournisseur="EDF", libelle="Électricité",
                                                     montant=D("120"), ligne="6")
        self.paiement = self.ligne("PRLV SEPA EDF", "-120", date(2026, 11, 2))
        p = self.proposer(self.paiement)
        self.assertEqual(p.nature, "facture")
        rapprochement.appliquer(self.paiement, p)

    def test_rejet_remet_la_facture_a_payer_puis_nouveau_paiement(self):
        rejet = self.ligne("REJET PRLV SEPA EDF", "120", date(2026, 11, 6))
        p = self.proposer(rejet)
        self.assertEqual((p.nature, p.piece), ("rejet", self.facture))
        rapprochement.appliquer(rejet, p)
        self.facture.refresh_from_db()
        self.assertIsNone(self.facture.date_paiement)
        # la facture est de nouveau proposée au paiement suivant
        nouveau = self.ligne("PRLV SEPA EDF", "-120", date(2026, 11, 20))
        p = self.proposer(nouveau)
        self.assertEqual((p.nature, p.piece), ("facture", self.facture))
        rapprochement.appliquer(nouveau, p)
        self.facture.refresh_from_db()
        self.assertEqual(self.facture.date_paiement, date(2026, 11, 20))
        # défaire le rejet ne touche pas au nouveau paiement
        rejet.refresh_from_db()
        rapprochement.derapprocher(rejet)
        self.facture.refresh_from_db()
        self.assertEqual(self.facture.date_paiement, date(2026, 11, 20))

    def test_derapprocher_le_rejet_remet_le_paiement(self):
        rejet = self.ligne("RETOUR PRLV EDF", "120", date(2026, 11, 6))
        rapprochement.appliquer(rejet, self.proposer(rejet))
        rapprochement.derapprocher(rejet)
        self.facture.refresh_from_db()
        self.assertEqual(self.facture.date_paiement, date(2026, 11, 2))

    def test_choix_manuel(self):
        rejet = self.ligne("VIR RECU", "120", date(2026, 11, 6))
        self.assertNotEqual(self.proposer(rejet).nature, "rejet")  # pas de mot de rejet : pas proposé tout seul
        url = f"/loyers/releve-de-banque/?compte={self.compte.pk}"
        self.assertIn('name="piece_rejet"', self.client.get(url + "&onglet=toutes").content.decode())
        self.client.post(url, {"action": "choisir", "ligne": rejet.pk, "nature": "rejet", "piece_rejet": self.facture.pk})
        rejet.refresh_from_db()
        self.assertEqual((rejet.nature, rejet.piece), ("rejet", self.facture))
        self.facture.refresh_from_db()
        self.assertIsNone(self.facture.date_paiement)


class FecPartielDeblocageTests(ExportBase):
    """Société : échéance de décembre prélevée en partie, complément en janvier ; déblocage daté par le relevé."""

    def setUp(self):
        super().setUp()
        self.donnees()
        self.pret = Pret.objects.get()
        self.compte = CompteBancaire.objects.create(proprietaire=self.sarl, nom="Compte SARL", banque="Banque", mode=CompteBancaire.Mode.RELEVE)

    def ligne(self, libelle, montant, jour, **kw):
        return LigneReleve.objects.create(compte=self.compte, date=jour, libelle=libelle, montant=D(montant), statut=LigneReleve.Statut.RAPPROCHEE,
                                          empreinte=f"{libelle}{jour}{montant}", **kw)

    def test_reste_du_a_la_banque_au_31_12_puis_solde(self):
        self.ligne("ECH PRET P1", "-200", date(2025, 12, 5), nature="pret", pret=self.pret, echeance_pret=date(2025, 12, 5))
        self.ligne("ECH PRET P1", "-360", date(2026, 1, 9), nature="pret", pret=self.pret, echeance_pret=date(2025, 12, 5))
        x = ef.exporter(self.dossier, 2025)
        self.assertEqual(x.total_debit, x.total_credit)
        self.assertEqual(x.soldes["164800"], D("-360"))
        self.assertEqual(x.soldes["661100"], D(2880))  # intérêts du tableau, inchangés
        self.assertTrue(any("prélevée qu'en partie" in a for a in x.alertes))
        self.assertEqual(x.ecart_bilan, 0)  # le bilan de la plaquette note aussi le reste dû à la banque
        x26 = ef.exporter(self.dossier, 2026)
        self.assertEqual(x26.total_debit, x26.total_credit)
        self.assertEqual(x26.soldes.get("164800", D(0)), 0)

    def test_deblocage_date_par_le_releve(self):
        pret = Pret.objects.create(proprietaire=self.sarl, bien=self.bien, banque="Banque", reference="P2", montant=D(20000), taux=D("3"),
                                   duree_mois=120, date_premiere_echeance=date(2026, 2, 5))
        self.ligne("DEBLOCAGE P2", "12000", date(2025, 11, 3), nature="deblocage", pret=pret)
        self.ligne("DEBLOCAGE P2", "8000", date(2025, 12, 3), nature="deblocage", pret=pret)
        x = ef.exporter(self.dossier, 2025)
        debs = [e for e in x.ecritures if e.libelle.startswith(f"Déblocage {pret}")]
        self.assertEqual([e.jour for e in debs], [date(2025, 11, 3), date(2025, 12, 3)])
        self.assertEqual(sum((e.debit for e in debs), D(0)), D(20000))
        self.assertFalse(any("date estimée" in a for a in x.alertes))
