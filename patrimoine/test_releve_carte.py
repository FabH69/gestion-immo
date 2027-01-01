"""Relevé de banque, présentation « carte du compte » (2026-12-26) : bandeau du compte (solde et sa date côte à côte,
dernière synchro dans une bulle, avancement), compteurs à la place des onglets, lignes groupées par jour, « Tout est
rapproché », et plus de bandeau « solde de départ » quand le solde est connu. Données fictives."""
from datetime import date

from .models import Bien, ExerciceBancaire, LigneReleve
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
        self.assertNotIn("rl-anneau", html)  # l'anneau faisait doublon avec le compteur « Déjà rapprochées » (2027-01-01)
        self.assertIn("<b>0<i>/1</i></b><small>Déjà rapprochées</small>", html)
        self.assertIn('class="rl-biens2"', html)  # biens en pastille au bout de la recherche
        self.assertIn("🏠 Tous les biens", html)
        self.assertIn("Tous les biens de SCI Lilas", html)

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
        self.assertNotIn("Aucune ligne ici.", html)

    def test_ajout_a_la_main_dans_une_fenetre(self):
        html = self.page()
        self.assertIn('<dialog class="bq-fenetre" id="ajout-mouvement"', html)
        self.assertIn('data-fenetre="ajout-mouvement"', html)
        self.assertNotIn('class="bq-carte bq-ajout"', html)
        self.client.post(f"{self.URL}?compte={self.compte.pk}", {"action": "ajouter", "date": "2026-11-10", "libelle": "Intérêts",
                                                                 "sens": "entree", "montant": "4,20"})
        self.assertTrue(LigneReleve.objects.filter(compte=self.compte, libelle="Intérêts", montant=D("4.20")).exists())


class ReleveCompactTests(Base):
    """Janvier 2027 : compteurs dans le bandeau bleu, biens en pastille, une ligne par mouvement avec le détail en bulle."""
    URL = "/loyers/releve-de-banque/"

    def page(self, suite=""):
        return self.client.get(f"{self.URL}?compte={self.compte.pk}{suite}").content.decode()

    def test_compteurs_dans_le_bandeau(self):
        self.ligne("CB MAGASIN", "-5.00")
        html = self.page()
        debut, fin = html.index('<section class="rl-hero rl-hero2">'), html.index("</section>", html.index('<section class="rl-hero'))
        self.assertIn('<nav class="rl-tuiles"', html[debut:fin])
        self.assertIn("&onglet=faites", html[debut:fin])  # les compteurs restent des onglets

    def test_biens_du_compte_en_pastille(self):
        self.compte.biens.set([self.bien])
        self.assertIn("🏠 Les Lilas<span class=\"rl-bulle-biens\"", self.page())
        autre = Bien.objects.create(proprietaire=self.proprio, nom="Pontcharra", adresse="2 rue", code_postal="38000", ville="Grenoble")
        self.compte.biens.add(autre)
        html = self.page()
        self.assertIn("🏠 2 biens", html)
        self.assertIn("<span>Pontcharra</span>", html)

    def test_ligne_rapprochee_detail_en_bulle(self):
        l = self.ligne("VIR SEPA Booking.com BV", "65.20")
        LigneReleve.objects.filter(pk=l.pk).update(statut=LigneReleve.Statut.RAPPROCHEE, nature="lcd", note="Booking 5740768755",
                                                   detail="BOOKING.COM BV REF 5740768755")
        html = self.page("&onglet=faites")
        self.assertIn('class="bq-table bq-releve rl-lignes rl-compact"', html)
        bulle = html[html.index('<span class="rl-info" role="tooltip">'):]
        bulle = bulle[:bulle.index('<div class="boutons">')]
        self.assertIn("BOOKING.COM BV REF 5740768755", bulle)
        self.assertIn("Versement de plateforme (courte durée)", bulle)
        self.assertIn("Booking 5740768755", bulle)
        self.assertIn("Dérapprocher", html)

    def test_a_verifier_titre_visible_explication_en_bulle(self):
        self.ligne("VIR DURAND", "800.00")  # loyer de 840 € : montant différent, à vérifier
        html = self.page("&onglet=toutes")
        self.assertIn('<span class="rl-titre">', html)
        titre = html[html.index('<span class="rl-titre">'):]
        self.assertNotIn("rl-info", titre[:titre.index("</b></span>")])  # le titre n'est pas dans la bulle
        self.assertIn('<span class="rl-info" role="tooltip">', titre)
