"""« Ajouter un bail » : le champ Locataires ne propose que les locataires qui n'ont encore aucun bail (ni ceux des
autres biens, ni les anciens locataires). Les candidats retenus sans fiche locataire sont signalés avec un bouton qui la crée depuis la candidature.
La colocation reste possible (plusieurs locataires sur un même bail)."""
from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Bail, Bien, Candidature, Locataire, Lot, Proprietaire


class LocatairesNouveauBailTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot_a = Lot.objects.create(bien=bien, designation="Apt A")
        self.lot_b = Lot.objects.create(bien=bien, designation="Vaugneray")
        self.en_place = Locataire.objects.create(civilite="Mme", nom="BOUCHET", prenom="Charlotte")
        bail = Bail.objects.create(lot=self.lot_a, type=Bail.Type.NU, date_debut=date(2025, 3, 1), loyer_hc=600)
        bail.locataires.add(self.en_place)
        self.ancien = Locataire.objects.create(nom="PARTI", prenom="Paul")
        vieux = Bail.objects.create(lot=self.lot_b, type=Bail.Type.NU, date_debut=date(2020, 1, 1), date_fin=date(2024, 12, 31),
                                    loyer_hc=500, actif=False)
        vieux.locataires.add(self.ancien)
        self.nouveau = Locataire.objects.create(nom="NOUVEAU", prenom="Nina")
        self.admin = User.objects.create_superuser("admin", "a@a.fr", "x")
        self.client.force_login(self.admin)

    def recherche(self, terme=""):
        r = self.client.get("/admin/autocomplete/", {"term": terme, "app_label": "patrimoine", "model_name": "bail",
                                                     "field_name": "locataires"})
        return {x["text"] for x in r.json()["results"]}

    def test_recherche_exclut_locataires_en_place_et_anciens(self):
        noms = self.recherche()
        self.assertNotIn("Mme Charlotte BOUCHET", noms)
        self.assertIn(str(self.nouveau), noms)
        self.assertNotIn(str(self.ancien), noms)  # ancien locataire d'un autre bien (bail terminé) : plus proposé
        self.assertEqual(self.recherche("BOUCHET"), set())

    def test_liste_des_locataires_non_filtree(self):
        # la recherche ailleurs (liste des locataires) montre toujours tout le monde
        self.assertContains(self.client.get("/admin/patrimoine/locataire/", {"q": "BOUCHET"}), "BOUCHET")

    def test_colocation_deux_nouveaux_locataires_sur_un_bail(self):
        from .admin import BailForm

        autre = Locataire.objects.create(nom="COLOC", prenom="Carl")
        form = BailForm({"lot": self.lot_b.pk, "type": "nu", "destination": "habitation", "date_debut": "2026-12-01",
                         "loyer_hc": "500", "loyer_initial": "500", "charges": "0", "depot_garantie": "0", "jour_echeance": "1",
                         "mode_charges": "aucune", "irl_trimestre": "", "type_garantie": "",
                         "locataires": [self.nouveau.pk, autre.pk], "actif": "on"})
        self.assertTrue(form.is_valid(), form.errors)
        bail = form.save()
        # en modifiant ce bail, ses locataires restent choisis même s'ils ont un bail en cours
        form = BailForm(instance=bail)
        self.assertIn(self.nouveau, form.fields["locataires"].queryset)
        self.assertNotIn(self.en_place, form.fields["locataires"].queryset)
        self.assertNotIn(str(self.nouveau), self.recherche())

    def test_candidat_retenu_sans_fiche_signale_avec_bouton(self):
        c = Candidature.objects.create(lot=self.lot_b, jeton="j1", statut=Candidature.Statut.RETENUE, prenom="Léa", nom="Durand")
        Candidature.objects.create(lot=self.lot_b, jeton="j2", statut=Candidature.Statut.REFUSEE, prenom="Non", nom="Retenu")
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        self.assertIn("Candidat retenu pour Vaugneray : Léa Durand", page)
        self.assertIn(f'action="/candidatures/{c.pk}/creer-bail/"', page)
        self.assertNotIn("Non Retenu", page)
        # le bouton crée la fiche et rouvre le bail pré-rempli : plus de message, le locataire est proposé
        r = self.client.post(f"/candidatures/{c.pk}/creer-bail/")
        self.assertIn("/admin/patrimoine/bail/add/", r["Location"])
        self.assertNotIn("Candidat retenu pour", self.client.get("/admin/patrimoine/bail/add/").content.decode())
        self.assertIn("Léa Durand", " ".join(self.recherche("Durand")))
