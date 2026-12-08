"""Relevé de banque : « Choisir » s'ouvre dans une fenêtre (tuiles « C'est… », pièce, « Faire pareil »),
et choix groupé de plusieurs lignes « Rien trouvé ». Données fictives."""
from datetime import date

from .models import LigneReleve, PieceComptable, RegleRapprochement
from .test_banque import D, Base


class FenetreChoisirTests(Base):
    URL = "/loyers/releve-de-banque/"

    def page(self, onglet="aucune"):
        return self.client.get(f"{self.URL}?compte={self.compte.pk}&onglet={onglet}")

    def test_formulaire_dans_une_fenetre_et_non_dans_la_ligne(self):
        l = self.ligne("CB MAGASIN BRICOLAGE", "-54.90")
        html = self.page().content.decode()
        self.assertNotIn('<details class="bq-changer"', html)
        self.assertIn(f'data-fenetre="choix-{l.pk}-choisir"', html)
        self.assertIn(f'<dialog class="bq-fenetre bq-changer" id="choix-{l.pk}-choisir"', html)
        self.assertIn("Que représente cette ligne ?", html)
        self.assertIn('class="bq-tuiles"', html)
        self.assertIn(f'form="f-{l.pk}-choisir"', html)  # bouton « Enregistrer ce choix » en pied de fenêtre
        self.assertIn("Faire pareil la prochaine fois", html)
        self.assertIn('name="retenir" value="1">', html)  # toujours décoché par défaut

    def test_piece_jointe_dans_la_fenetre_et_trombone_sur_la_ligne(self):
        l = self.ligne("CB MAGASIN BRICOLAGE", "-54.90")
        html = self.page().content.decode()
        self.assertIn('class="bq-joindre bq-f-piece"', html)
        self.assertIn('data-cible="piece"', html)
        self.assertNotIn("📎 Joindre la pièce<input", html)  # plus de gros bouton dans la ligne
        self.assertEqual(l.statut, LigneReleve.Statut.A_TRAITER)

    def test_choisir_enregistre_toujours_comme_avant(self):
        l = self.ligne("F SAISIE ADMIN TIERS DETENTEUR", "-8.00")
        self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "choisir", "ligne": l.pk, "nature": "ignore",
                                                                 "retenir": "1", "motif": "F SAISIE ADMIN"})
        l.refresh_from_db()
        self.assertEqual((l.statut != LigneReleve.Statut.A_TRAITER, l.nature), (True, "ignore"))
        self.assertTrue(RegleRapprochement.objects.filter(compte=self.compte).exists())

    def test_erreur_rouvre_la_fenetre(self):
        l = self.ligne("CB MAGASIN BRICOLAGE", "-54.90")
        r = self.client.post(f"{self.URL}?compte={self.compte.pk}&onglet=aucune", {"action": "choisir", "ligne": l.pk, "nature": "depense"},
                             follow=True)
        self.assertContains(r, f'id="choix-{l.pk}-choisir" aria-labelledby="titre-{l.pk}-choisir" data-ouvrir>')


class ChoixGroupeTests(Base):
    URL = "/loyers/releve-de-banque/"

    def groupe(self, lignes, **champs):
        return self.client.post(f"{self.URL}?compte={self.compte.pk}&onglet=aucune",
                                {"action": "choisir_plusieurs", "lignes": [l.pk for l in lignes], **champs}, follow=True)

    def test_case_et_fenetre_groupee_sur_les_lignes_rien_trouve(self):
        l = self.ligne("CB MAGASIN BRICOLAGE", "-54.90")
        html = self.client.get(f"{self.URL}?compte={self.compte.pk}&onglet=aucune").content.decode()
        self.assertIn(f'class="js-groupe bq-coche" name="lignes" value="{l.pk}" form="form-groupe"', html)
        self.assertIn('id="choix-groupe"', html)
        self.assertIn('value="choisir_plusieurs"', html)

    def test_ignorer_plusieurs_lignes_d_un_coup(self):
        a, b = self.ligne("CB PERSO 1", "-12.00"), self.ligne("CB PERSO 2", "-30.50")
        autre = self.ligne("CB PERSO 3", "-5.00")
        r = self.groupe([a, b], nature="ignore")
        for l in (a, b):
            l.refresh_from_db()
            self.assertEqual(l.nature, "ignore")
        autre.refresh_from_db()
        self.assertEqual(autre.statut, LigneReleve.Statut.A_TRAITER)  # pas cochée : pas touchée
        self.assertIn("2 ligne(s) rapprochée(s) d'un coup : à ignorer (total -42,50 €).", [str(m) for m in r.context["messages"]])

    def test_depense_creee_pour_chaque_ligne_a_son_montant(self):
        a, b = self.ligne("FRAIS TENUE COMPTE", "-8.00", date(2026, 10, 3)), self.ligne("FRAIS TENUE COMPTE", "-8.40", date(2026, 11, 3))
        self.groupe([a, b], nature="depense", bien=self.bien.pk, rubrique="8", fournisseur="Banque fictive")
        pieces = PieceComptable.objects.order_by("date_paiement")
        self.assertEqual([(p.montant, p.date_paiement, p.ligne) for p in pieces],
                         [(D("8.00"), date(2026, 10, 3), "8"), (D("8.40"), date(2026, 11, 3), "8")])

    def test_ligne_refusee_reste_a_traiter_avec_son_erreur(self):
        sortie, entree = self.ligne("FRAIS", "-8.00"), self.ligne("REMISE", "20.00")
        r = self.groupe([sortie, entree], nature="depense", bien=self.bien.pk, rubrique="8")
        sortie.refresh_from_db(); entree.refresh_from_db()
        self.assertNotEqual(sortie.statut, LigneReleve.Statut.A_TRAITER)
        self.assertEqual(entree.statut, LigneReleve.Statut.A_TRAITER)
        self.assertTrue(any("non rapprochée" in str(m) for m in r.context["messages"]))

    def test_associe_pour_plusieurs_apports(self):
        a, b = self.ligne("VIR M MARTIN APPORT", "500.00"), self.ligne("VIR M MARTIN APPORT", "300.00")
        self.groupe([a, b], nature="tresorerie", associe="Martin Paul")
        self.assertEqual(LigneReleve.objects.filter(nature="tresorerie", associe="Martin Paul").count(), 2)

    def test_nature_hors_groupe_refusee(self):
        a = self.ligne("CB MAGASIN", "-10.00")
        r = self.groupe([a], nature="facture")
        a.refresh_from_db()
        self.assertEqual(a.statut, LigneReleve.Statut.A_TRAITER)
        self.assertIn("Choix groupé", [str(m) for m in r.context["messages"]][0])
