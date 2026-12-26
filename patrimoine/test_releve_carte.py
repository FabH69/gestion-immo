"""Relevé de banque, présentation « carte du compte » (2026-12-26) : bandeau du compte (solde et sa date côte à côte,
dernière synchro dans une bulle, avancement), compteurs à la place des onglets, lignes groupées par jour, « Tout est
rapproché », et plus de bandeau « solde de départ » quand le solde est connu. Données fictives."""
from datetime import date

from .models import ExerciceBancaire, LigneReleve
from .test_banque import D, Base


class ReleveCarteTests(Base):
    URL = "/loyers/releve-de-banque/"

    def page(self, suite=""):
        return self.client.get(f"{self.URL}?compte={self.compte.pk}{suite}").content.decode()

    def test_pas_de_bandeau_solde_de_depart_quand_le_solde_est_connu(self):
        """Compte synchronisé sans solde de départ, mais solde au 1/1 connu : le bandeau disait à tort « pas encore de relevé »."""
        self.ligne("PRLV EDF", "-50")
        ExerciceBancaire.objects.create(compte=self.compte, annee=2026, solde_initial=D("1000"))
        html = self.page()
        self.assertNotIn("n'a pas encore de relevé", html)
        self.assertIn("950,00\xa0€</a> <small>au 08/11/2026</small>", html)  # solde et sa date côte à côte

    def test_bandeau_solde_de_depart_si_rien_n_est_connu(self):
        self.assertIn("n'a pas encore de relevé", self.page())

    def test_bulle_derniere_maj_et_avancement(self):
        self.ligne("PRLV EDF", "-50")
        ExerciceBancaire.objects.create(compte=self.compte, annee=2026, solde_initial=D("1000"))
        html = self.page()
        self.assertIn('class="rl-bulle" id="rl-bulle-maj" role="tooltip"', html)
        self.assertIn("Aucun relevé importé ni synchronisé", html)
        self.assertIn('class="rl-anneau" style="--p:0"', html)
        self.assertIn("<b>0/1</b><small>rapprochées</small>", html)
        self.assertIn("<span>Tous les biens de SCI Lilas</span>", html)  # biens en puces

    def test_compteurs_a_la_place_des_onglets(self):
        self.ligne("CB MAGASIN BRICOLAGE", "-54.90")
        html = self.page()
        self.assertNotIn('class="bq-onglet', html)
        self.assertIn('class="rl-tuiles"', html)
        self.assertIn("<b>1</b><small>Non reconnues</small>", html)
        self.assertIn("<b>0</b><small>Sûres, à valider</small>", html)
        self.assertIn("&onglet=toutes", html)
        self.assertIn("Toutes (1)", html)

    def test_lignes_groupees_par_jour_avec_icone(self):
        self.ligne("CB MAGASIN BRICOLAGE", "-54.90", date(2026, 11, 8))
        self.ligne("CB AUTRE MAGASIN", "-12.00", date(2026, 11, 8))
        self.ligne("CB TROISIEME MAGASIN", "-3.00", date(2026, 11, 9))
        html = self.page("&onglet=toutes")
        self.assertEqual(html.count('<tr class="rl-jour">'), 2)  # un titre par jour, pas par ligne
        self.assertIn("dimanche 8 novembre", html)
        self.assertIn('<span class="rl-ico-ligne" aria-hidden="true">❔</span>', html)

    def test_tout_est_rapproche(self):
        l = self.ligne("F SAISIE ADMIN", "-8.00")
        LigneReleve.objects.filter(pk=l.pk).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="ignore")
        html = self.page()
        self.assertIn("Tout est rapproché", html)
        self.assertIn("Voir les 1 ligne", html)
        self.assertIn('class="rl-anneau complet"', html)
        self.assertNotIn("Aucune ligne ici.", html)

    def test_ajout_a_la_main_dans_une_fenetre(self):
        html = self.page()
        self.assertIn('<dialog class="bq-fenetre" id="ajout-mouvement"', html)
        self.assertIn('data-fenetre="ajout-mouvement"', html)
        self.assertNotIn('class="bq-carte bq-ajout"', html)
        self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "ajouter", "date": "2026-11-10", "libelle": "Intérêts",
                                                                 "sens": "entree", "montant": "4,20"})
        self.assertTrue(LigneReleve.objects.filter(compte=self.compte, libelle="Intérêts", montant=D("4.20")).exists())
