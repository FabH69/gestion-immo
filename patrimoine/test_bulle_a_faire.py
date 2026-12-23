"""Accueil, « À faire » : détail au survol de chaque ligne (« i » à toucher sur téléphone). Entrées et sorties : toutes les
tâches en attente du changement de locataire ; rappel créé par les notes d'un état des lieux : le contenu des notes ;
loyers impayés : chaque loyer et le total dû ; révisions, assurances : le bien et la date. Toutes les données sont fictives."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bail, Bien, ChangementLocataire, Echeance, Locataire, Lot, Proprietaire, Rappel, Tache
from .rappels import a_faire
from .templatetags.tableau_bord import BULLE_MAX_LIGNES, a_faire_groupes


class BulleAFaireTests(TestCase):
    def setUp(self):
        self.jour = date.today()
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="Apt 2")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2023, 5, 10), loyer_hc=Decimal("600"))
        self.bail.locataires.add(Locataire.objects.create(nom="DUPONT", prenom="Jean"))

    def groupe(self, categorie, avec_taches=True):
        return next(g for g in a_faire_groupes(a_faire(self.jour, avec_taches=avec_taches), self.jour) if g["categorie"] == categorie)

    def test_entree_sortie_liste_les_taches_en_attente(self):
        c = ChangementLocataire.objects.create(lot=self.lot, date_depart=self.jour + timedelta(days=5))
        sans_date = Tache.objects.create(changement=c, phase=Tache.Phase.ARRIVEE, libelle="Choisir le nouveau locataire", ordre=99)
        attendues = list(Tache.objects.filter(changement=c, faite=False))
        bulle = self.groupe("Entrée et sortie")["bulle"]
        self.assertIsNotNone(bulle)
        bloc = bulle["blocs"][0]
        self.assertIn("Apt 2", bloc["titre"])
        self.assertIn(f"{len(attendues)} tâche", bloc["titre"])
        textes = [l["texte"] for b in bulle["blocs"] for l in b["lignes"]]
        self.assertEqual(len(textes) + bulle["plus"], len(attendues))
        if len(attendues) <= BULLE_MAX_LIGNES:
            self.assertIn("Choisir le nouveau locataire", textes)  # même sans date : elle est en attente
            ligne = next(l for l in bloc["lignes"] if l["texte"] == "Choisir le nouveau locataire")
            self.assertIn("sans date", ligne["sous"])

    def test_bulle_limitee_et_tache_faite_absente(self):
        c = ChangementLocataire.objects.create(lot=self.lot, date_depart=self.jour + timedelta(days=5))
        for n in range(BULLE_MAX_LIGNES + 3):
            Tache.objects.create(changement=c, phase=Tache.Phase.DEPART, libelle=f"Tâche {n}", echeance=self.jour + timedelta(days=2))
        Tache.objects.create(changement=c, phase=Tache.Phase.DEPART, libelle="Déjà faite", faite=True, echeance=self.jour)
        bulle = self.groupe("Entrée et sortie")["bulle"]
        lignes = [l for b in bulle["blocs"] for l in b["lignes"]]
        self.assertEqual(len(lignes), BULLE_MAX_LIGNES)
        self.assertEqual(len(lignes) + bulle["plus"], Tache.objects.filter(changement=c, faite=False).count())
        self.assertNotIn("Déjà faite", [l["texte"] for l in lignes])

    def test_notes_d_etat_des_lieux(self):
        from .edl import TITRE_NOTES

        Rappel.objects.create(titre=f"{TITRE_NOTES} – Apt 2", date=self.jour, categorie=Rappel.Categorie.TRAVAUX, bien=self.bien,
                              notes="Reboucher les trous du salon\nChanger le joint de la douche")
        g = next(g for g in a_faire_groupes(a_faire(self.jour), self.jour) if g["titre"].startswith(TITRE_NOTES))
        self.assertIn("Changer le joint de la douche", g["bulle"]["notes"])
        # rappel sans notes : rien de plus à montrer, pas de bulle
        Rappel.objects.create(titre="Appeler le syndic", date=self.jour, categorie=Rappel.Categorie.AUTRE)
        g = next(g for g in a_faire_groupes(a_faire(self.jour), self.jour) if g["titre"] == "Appeler le syndic")
        self.assertIsNone(g["bulle"])

    def test_loyers_impayes_et_total(self):
        for mois, montant in ((1, "600"), (2, "450.50")):
            periode = (self.jour.replace(day=1) - timedelta(days=31 * mois)).replace(day=1)
            Echeance.objects.create(bail=self.bail, periode=periode, date_exigibilite=periode, loyer_hc=Decimal(montant),
                                    charges=Decimal(0))
        bulle = self.groupe("Loyer", avec_taches=False)["bulle"]
        self.assertEqual(bulle["entete"], "Total restant dû : 1 050,50 €")
        lignes = bulle["blocs"][0]["lignes"]
        self.assertEqual(len(lignes), 2)
        self.assertTrue(all(l["retard"] for l in lignes))
        self.assertIn("exigible le", lignes[0]["sous"])

    def test_accueil_affiche_le_i_et_la_bulle(self):
        Rappel.objects.create(titre="Visite artisan", date=self.jour, categorie=Rappel.Categorie.TRAVAUX, notes="Code portail 1234")
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        html = self.client.get("/admin/").content.decode()
        self.assertIn('class="infobulle bulle-a-faire"', html)
        self.assertIn("Code portail 1234", html)
        self.assertIn('aria-describedby="faire-bulle-', html)
        self.assertIn("data-zone-bulle", html)
