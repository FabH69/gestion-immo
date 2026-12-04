"""Dépôt de garantie rendu avec une retenue : rendu + retenue = dépôt détenu, le dépôt est soldé ; la retenue paie les
loyers impayés (recette loyer) ou devient un produit / une recette pour les dégradations (758, ligne 3 de la 2072)."""
from datetime import date
from decimal import Decimal as D

from . import annexe2072, rapprochement, retenue_depot, soldes
from .models import Bien, Echeance, MouvementDepot, PieceComptable, Versement
from .test_banque import Base


class RetenueDepotTests(Base):
    def setUp(self):
        super().setUp()
        self.bail.depot_garantie = D("800")
        self.bail.save()
        MouvementDepot.objects.create(bail=self.bail, date=date(2026, 1, 1), montant=D("800"))
        self.url = f"/baux/{self.bail.pk}/depot/restituer/"

    def restituer(self, **donnees):
        return self.client.post(self.url, {"date": "2026-11-20", "mode": "virement", **donnees})

    def test_degradations_location_nue_recette_ligne_3(self):
        r = self.restituer(montant="650", retenue="150", pour="degradations", motif="peinture du séjour")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.bail.depot_detenu, D("0"))  # dépôt soldé
        retenue = MouvementDepot.objects.get(type="retenue")
        rendu = MouvementDepot.objects.get(type="restitution")
        self.assertEqual((retenue.montant, retenue.motif_retenue, retenue.restitution), (D("150"), "degradations", rendu))
        piece = retenue.piece
        self.assertEqual((piece.bien, piece.ligne, piece.montant, piece.date_paiement), (self.bien, "3", D("150"), date(2026, 11, 20)))
        self.assertEqual(annexe2072.colonne(self.bien, 2026)["valeurs"]["3"], D("150"))  # recette diverse de la 2072
        self.assertFalse(Versement.objects.filter(mode="depot").exists())  # pas un loyer

    def test_degradations_lmnp_produit_758(self):
        self.proprio.type = self.proprio.Type.NOM_PROPRE
        self.proprio.save()
        self.bien.regime_fiscal = Bien.RegimeFiscal.LMNP
        self.bien.save()
        self.assertEqual(self.bien.comptabilite, "lmnp")
        self.restituer(montant="700", retenue="100", pour="degradations", motif="lampe cassée")
        piece = MouvementDepot.objects.get(type="retenue").piece
        self.assertEqual((piece.rubrique, piece.montant), ("retenue_depot", D("100")))
        self.assertIn("retenue_depot", PieceComptable.PRODUITS)

    def test_impayes_paient_les_loyers(self):
        oct_, nov = self.echeance(self.bail, 10), self.echeance(self.bail, 11)
        self.assertEqual(retenue_depot.impayes(self.bail), D("1680"))
        r = self.restituer(montant="0", retenue="900", pour="impayes")
        self.assertEqual(r.status_code, 200)  # 900 € de retenue mais rendu 0 : 800 € détenus seulement
        self.restituer(montant="0", retenue="800", pour="impayes")
        self.assertEqual(self.bail.depot_detenu, D("0"))
        v = Versement.objects.get(mode="depot")
        self.assertEqual(v.montant, D("800"))
        oct_.refresh_from_db()
        nov.refresh_from_db()
        self.assertEqual((oct_.montant_paye, nov.montant_paye), (D("800"), D("0")))  # le plus ancien d'abord
        self.assertEqual(MouvementDepot.objects.get(type="retenue").versement, v)
        self.assertFalse(PieceComptable.objects.exists())

    def test_impayes_plafonnes_et_les_deux(self):
        oct_ = self.echeance(self.bail, 10)
        Versement.objects.create(bail=self.bail, date=date(2026, 10, 5), montant=D("1580")).repartir(
            Versement.repartition_proposee(self.bail, D("1580")))
        self.assertEqual(retenue_depot.impayes(self.bail), D("100"))
        r = self.restituer(montant="500", retenue="300", pour="impayes")
        self.assertContains(r, "dépasse les loyers et charges impayés")
        self.restituer(montant="500", retenue="300", pour="les_deux", motif="trous dans les murs")
        impayes, degats = (MouvementDepot.objects.get(type="retenue", motif_retenue=x) for x in ("impayes", "degradations"))
        self.assertEqual((impayes.montant, degats.montant, degats.piece.montant), (D("100"), D("200"), D("200")))
        self.assertEqual(retenue_depot.impayes(self.bail), D("0"))
        self.assertEqual(self.bail.depot_detenu, D("0"))
        oct_.refresh_from_db()

    def test_motif_obligatoire_pour_degradations(self):
        r = self.restituer(montant="650", retenue="150", pour="degradations", motif="")
        self.assertContains(r, "Indiquez le motif")
        self.assertEqual(MouvementDepot.objects.count(), 1)

    def test_supprimer_la_retenue_defait_son_effet(self):
        self.restituer(montant="0", retenue="800", pour="les_deux", motif="ménage")
        self.assertTrue(Versement.objects.filter(mode="depot").exists())
        MouvementDepot.objects.filter(type="retenue").delete()
        self.assertFalse(Versement.objects.filter(mode="depot").exists())
        self.assertFalse(PieceComptable.objects.exists())
        self.assertEqual(self.echeance(self.bail, 10).montant_paye, D("0"))
        self.assertEqual(self.echeance(self.bail, 10).statut, Echeance.Statut.A_PAYER)

    def test_releve_rendu_avec_retenue_et_derapprocher(self):
        l = self.ligne("VIR INST RBT CAUTION DURAND APT", "-650.00")
        p = self.proposer(l)
        alertes = rapprochement.controles(l, p, rapprochement.Contexte(self.compte))
        self.assertTrue(any("il restera 150" in a and "Retenue sur caution" in a for a in alertes), alertes)
        r = self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                             {"action": "choisir", "ligne": l.pk, "nature": "depot", "bail": self.bail.pk, "retenue": "150",
                              "retenue_pour": "degradations", "retenue_motif": "peinture"}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.bail.depot_detenu, D("0"))
        retenue = MouvementDepot.objects.get(type="retenue")
        self.assertEqual((retenue.montant, retenue.piece.ligne), (D("150.00"), "3"))
        l.refresh_from_db()
        self.assertIn("dégradations", l.note)
        rapprochement.derapprocher(l)
        self.assertEqual(MouvementDepot.objects.count(), 1)  # restitution et retenue défaites, l'encaissement reste
        self.assertFalse(PieceComptable.objects.exists())

    def test_releve_retenue_trop_forte_refusee(self):
        l = self.ligne("VIR INST RBT CAUTION DURAND APT", "-650.00")
        self.client.post(f"/loyers/releve-de-banque/?compte={self.compte.pk}",
                         {"action": "choisir", "ligne": l.pk, "nature": "depot", "bail": self.bail.pk, "retenue": "200",
                          "retenue_pour": "degradations", "retenue_motif": "peinture"})
        self.assertEqual(MouvementDepot.objects.count(), 1)

    def test_retenue_hors_solde_bancaire_et_hors_mode_de_saisie(self):
        self.restituer(montant="0", retenue="800", pour="les_deux", motif="ménage")
        libelles = dict(soldes.mouvements_saisis(self.compte, 2026))
        self.assertNotIn("Factures payées", libelles)  # le produit n'est pas un mouvement d'argent
        self.assertNotIn("Loyers reçus (hors agence)", libelles)
        r = self.client.get(self.url)
        self.assertNotContains(r, 'value="depot"')
