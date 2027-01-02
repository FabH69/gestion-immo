"""Configuration du logement → modèle d'état des lieux ; menu « État des lieux » du bail ; boutons photo (téléphone / PC)."""
from datetime import date

from django.contrib.auth.models import User
from django.db.models.fields.files import FieldFile
from django.test import TestCase

from . import edl as logique
from . import modele_edl
from .models import Bail, Bien, EtatDesLieux, Locataire, Lot, Proprietaire


class ModeleEtatDesLieuxTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Config", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(nom="Maison M", proprietaire=proprio, adresse="2 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="Maison", type=Lot.Type.MAISON, nb_pieces=4)
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=900)
        self.bail.locataires.add(Locataire.objects.create(nom="MARTIN", prenom="Paul"))

    def test_configuration_genere_les_pieces_dans_l_ordre(self):
        self.lot.configuration = {"entree": 1, "sejour": 1, "cuisine": 1, "chambre": 3, "salle_bain": 1, "salle_eau": 1, "wc": 2,
                                  "garage": 1, "cave": 1, "inconnu": 4, "jardin": "x"}
        self.lot.pieces = "Véranda\nCave"
        self.assertEqual(self.lot.liste_pieces(), [
            "Entrée", "Séjour", "Cuisine", "Chambre 1", "Chambre 2", "Chambre 3", "Salle de bains", "Salle d'eau",
            "WC 1", "WC 2", "Garage", "Cave", "Véranda"])  # « Cave » saisie à la main n'est pas doublée

    def test_sans_configuration_la_liste_manuelle_puis_standard_restent(self):
        self.lot.pieces = "Pièce de vie\nMezzanine"
        self.assertEqual(self.lot.liste_pieces(), ["Pièce de vie", "Mezzanine"])
        self.lot.pieces = ""
        self.assertEqual(self.lot.liste_pieces()[:3], ["Entrée", "Séjour", "Cuisine"])

    def test_elements_propres_a_chaque_piece(self):
        self.assertIn("Hotte", modele_edl.elements_pour("Cuisine"))
        self.assertIn("Chasse d'eau", modele_edl.elements_pour("WC 2"))
        self.assertIn("Baignoire", modele_edl.elements_pour("Salle de bains"))
        self.assertIn("Porte de garage", modele_edl.elements_pour("Garage"))
        self.assertIn("Porte et serrure", modele_edl.elements_pour("Cave n° 12"))
        self.assertIn("Placard / penderie", modele_edl.elements_pour("Chambre 1"))
        self.assertIn("Chauffage / radiateur", modele_edl.elements_pour("Véranda"))  # pièce inconnue : liste habituelle

    def test_etat_des_lieux_reprend_le_modele(self):
        self.lot.configuration = {"cuisine": 1, "wc": 1, "cave": 1}
        self.lot.save()
        self.client.post(f"/baux/{self.bail.pk}/etat-des-lieux/entree/", {"signataire_bailleur": "SCI Config"})
        edl = EtatDesLieux.objects.get()
        pieces = dict(logique.pieces(edl))
        self.assertEqual(list(pieces), ["Cuisine", "WC", "Cave"])
        self.assertIn("Hotte", [e.nom for e in pieces["Cuisine"]])
        self.assertIn("Cuvette et abattant", [e.nom for e in pieces["WC"]])
        # une pièce ajoutée pendant la saisie reçoit aussi ses éléments propres
        self.client.post(f"/etats-des-lieux/{edl.pk}/saisie/?etape=0", {"action": "ajouter_piece", "nouvelle_piece": "Garage"})
        self.assertIn("Porte de garage", [e.nom for e in dict(logique.pieces(edl))["Garage"]])

    def test_fiche_vierge_pdf_par_piece(self):
        self.lot.configuration = {"cuisine": 1, "garage": 1}
        self.lot.save()
        r = self.client.get(f"/baux/{self.bail.pk}/etat-des-lieux-entree.pdf")
        self.assertEqual(r.status_code, 200)

    def test_fiche_du_logement_enregistre_la_configuration(self):
        url = f"/admin/patrimoine/lot/{self.lot.pk}/change/"
        page = self.client.get(url).content.decode()
        self.assertIn("Pièces et état des lieux", page)
        self.assertIn('name="config_chambre"', page)
        form = self.client.get(url).context["adminform"].form
        donnees = {k: v for k, v in form.initial.items() if v is not None and not isinstance(v, (list, dict, FieldFile))}
        donnees.update({f"config_{c}": "" for c in modele_edl.CODES})
        donnees.update({"bien": self.bien.pk, "designation": "Maison", "type": "maison", "exploitation": "longue",
                        "config_chambre": "2", "config_wc": "1", "config_garage": "1",
                        "baux-TOTAL_FORMS": "0", "baux-INITIAL_FORMS": "0", "photos-TOTAL_FORMS": "0", "photos-INITIAL_FORMS": "0",
                        "changements_exploitation-TOTAL_FORMS": "0", "changements_exploitation-INITIAL_FORMS": "0"})
        for cle in list(donnees):
            if donnees[cle] is True:
                donnees[cle] = "on"
            elif donnees[cle] is False:
                del donnees[cle]
        r = self.client.post(url, donnees)
        self.assertEqual(r.status_code, 302, r.context and r.context["adminform"].form.errors)
        self.lot.refresh_from_db()
        self.assertEqual({k: v for k, v in self.lot.configuration.items() if k != "equipements"}, {"chambre": 2, "wc": 1, "garage": 1})
        page = self.client.get(url).content.decode()
        self.assertIn('name="config_chambre" value="2"', page)
        self.assertIn("Porte de garage", page)  # aperçu du modèle

    def test_menu_etat_des_lieux_mene_a_la_saisie_avec_photos(self):
        from .fiches import _documents_bail
        edl, _ = _documents_bail(self.bail)
        self.assertEqual(edl[0], ("Faire l'état des lieux d'entrée (pièce par pièce, photos)", f"/baux/{self.bail.pk}/etat-des-lieux/entree/", False))
        self.assertEqual(edl[1][1], f"/baux/{self.bail.pk}/etat-des-lieux/sortie/")
        self.assertNotIn("/admin/patrimoine/etatdeslieux/add/", " ".join(u for _, u, _ in edl))
        EtatDesLieux.objects.create(bail=self.bail, type="entree", date=date(2026, 11, 28))
        edl, _ = _documents_bail(self.bail)
        self.assertEqual(edl[0][0], "Reprendre l'état des lieux d'entrée du 28/11/2026")

    def test_menu_etat_des_lieux_une_fois_signe(self):
        from django.utils import timezone
        from .fiches import _documents_bail
        EtatDesLieux.objects.create(bail=self.bail, type="entree", date=date(2026, 12, 22), signe_le=timezone.now())
        edl, _ = _documents_bail(self.bail)
        libelles = [l for l, _, _ in edl]
        self.assertEqual(libelles[0], "✓ État des lieux d'entrée du 22/12/2026")
        self.assertNotIn("Faire l'état des lieux d'entrée (pièce par pièce, photos)", libelles)
        self.assertNotIn("Fiche d'état des lieux d'entrée (PDF)", libelles)
        self.assertIn("Faire l'état des lieux de sortie (pièce par pièce, photos)", libelles)
        self.assertIn("Fiche d'état des lieux de sortie (PDF)", libelles)
        page = self.client.get(f"/baux/{self.bail.pk}/etat-des-lieux/entree/").content.decode()
        self.assertIn("a déjà été signé le", page)

    def test_boutons_prendre_une_photo_et_importer(self):
        self.client.post(f"/baux/{self.bail.pk}/etat-des-lieux/entree/", {"signataire_bailleur": "SCI Config"})
        edl = EtatDesLieux.objects.get()
        page = self.client.get(f"/etats-des-lieux/{edl.pk}/saisie/?etape=1").content.decode()
        self.assertIn("Prendre une photo", page)
        self.assertIn("Importer des photos", page)
        element = edl.elements.order_by("ordre").first()
        champs = page.count(f'name="photos-{element.pk}"')
        self.assertEqual(champs, 2)  # appareil photo (capture) + import (galerie ou fichiers, plusieurs à la fois)
        self.assertIn(f'accept="image/*" multiple data-element="{element.pk}"', page)


class EquipementsParPieceTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Équip", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(nom="Apt", proprietaire=proprio, adresse="3 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=self.bien, designation="T3", configuration={"cuisine": 1, "sejour": 1, "chambre": 2, "salle_bain": 1})

    def test_sans_reglage_les_equipements_courants(self):
        modele = dict(modele_edl.modele(self.lot))
        self.assertEqual(modele["Cuisine"][-3:], ["Plaques de cuisson", "Hotte", "Four"])
        self.assertEqual(modele["Séjour"][-1], "Radiateur")
        self.assertEqual(modele["Chambre 2"][-2:], ["Placard / penderie", "Radiateur"])
        self.assertIn("Sèche-serviettes", modele["Salle de bains"])
        self.assertIn("Sol", modele["Cuisine"])  # les éléments classiques restent

    def test_equipements_coches_et_plaques_detaillees(self):
        self.lot.configuration["equipements"] = modele_edl.nettoyer_equipements({
            "cuisine": {"plaques": True, "plaques_type": "gaz", "feux": "4", "hotte": True, "four": False, "lave_vaisselle": True},
            "chambre": {"placard": True, "radiateur": False}, "sejour": {"radiateur": True},
            "salle_bain": {"miroir": True, "seche_serviette": True}, "inconnu": {"x": True}})
        modele = dict(modele_edl.modele(self.lot))
        self.assertIn("Plaques de cuisson (gaz, 4 feux)", modele["Cuisine"])
        self.assertIn("Lave-vaisselle", modele["Cuisine"])
        self.assertNotIn("Four", modele["Cuisine"])
        self.assertIn("Placard / penderie", modele["Chambre 1"])
        self.assertNotIn("Radiateur", modele["Chambre 1"])
        self.assertNotIn("Chauffage / radiateur", modele["Chambre 1"])
        self.assertEqual(modele["Salle de bains"][-2:], ["Miroir", "Sèche-serviettes"])
        self.assertNotIn("inconnu", self.lot.configuration["equipements"])

    def test_fiche_du_logement_enregistre_les_equipements(self):
        url = f"/admin/patrimoine/lot/{self.lot.pk}/change/"
        reponse = self.client.get(url)
        page = reponse.content.decode()
        self.assertIn("Équipements par pièce", page)
        self.assertIn('name="eq__cuisine__hotte" id="id_eq__cuisine__hotte" checked', page)  # coché par défaut
        form = reponse.context["adminform"].form
        donnees = {k: v for k, v in form.initial.items() if v not in (None, False, "") and not isinstance(v, (list, dict)) and not k.startswith("eq__")}
        donnees = {k: ("on" if v is True else v) for k, v in donnees.items()}
        donnees.update({"bien": self.bien.pk, "designation": "T3", "type": "appartement", "exploitation": "longue",
                        "config_cuisine": "1", "config_chambre": "1",
                        "eq__cuisine__plaques": "on", "eq__cuisine__plaques_type": "induction", "eq__cuisine__feux": "3", "eq__cuisine__four": "on",
                        "eq__chambre__radiateur": "on",
                        "baux-TOTAL_FORMS": "0", "baux-INITIAL_FORMS": "0", "photos-TOTAL_FORMS": "0", "photos-INITIAL_FORMS": "0",
                        "changements_exploitation-TOTAL_FORMS": "0", "changements_exploitation-INITIAL_FORMS": "0"})
        r = self.client.post(url, donnees)
        self.assertEqual(r.status_code, 302, r.context and r.context["adminform"].form.errors)
        self.lot.refresh_from_db()
        self.assertEqual(self.lot.configuration["cuisine"], 1)
        self.assertEqual(self.lot.configuration["equipements"]["cuisine"]["plaques_type"], "induction")
        modele = dict(modele_edl.modele(self.lot))
        self.assertEqual(modele["Cuisine"][-2:], ["Plaques de cuisson (induction, 3 feux)", "Four"])
        self.assertEqual(modele["Chambre"][-1], "Radiateur")
        self.assertNotIn("Placard / penderie", modele["Chambre"])
        self.assertIn("Plaques de cuisson (induction, 3 feux)", self.client.get(url).content.decode())

    def test_etat_des_lieux_et_pdf_reprennent_les_equipements(self):
        self.lot.configuration["equipements"] = {"cuisine": {"plaques": True, "plaques_type": "electrique", "feux": 2}}
        self.lot.save()
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=700)
        bail.locataires.add(Locataire.objects.create(nom="ROUX", prenom="Ana"))
        self.client.post(f"/baux/{bail.pk}/etat-des-lieux/entree/", {"signataire_bailleur": "SCI"})
        edl = EtatDesLieux.objects.get()
        self.assertIn("Plaques de cuisson (électriques, 2 feux)", [e.nom for e in dict(logique.pieces(edl))["Cuisine"]])
        self.assertEqual(self.client.get(f"/baux/{bail.pk}/etat-des-lieux-entree.pdf").status_code, 200)


class EntreeRepriseDeLaSortieTests(TestCase):
    """Entrée du locataire suivant préparée à partir de la sortie signée du précédent."""

    def setUp(self):
        import tempfile

        self.dossier = tempfile.mkdtemp()
        reglage = self.settings(PRIVE_ROOT=self.dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI Suite", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(nom="Imm", proprietaire=proprio, adresse="4 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="T2", configuration={"sejour": 1, "cuisine": 1})
        self.ancien = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2023, 1, 1), loyer_hc=600, actif=False)
        self.ancien.locataires.add(Locataire.objects.create(nom="ANCIEN", prenom="Jo"))
        self.nouveau = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 12, 1), loyer_hc=650)
        self.nouveau.locataires.add(Locataire.objects.create(nom="NOUVEAU", prenom="Lu"))

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dossier, ignore_errors=True)

    def _sortie_signee(self):
        import io

        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.utils import timezone
        from PIL import Image
        from .models import ElementEDL
        sortie = EtatDesLieux.objects.create(bail=self.ancien, type="sortie", date=date(2026, 11, 20), compteur_electricite="12345", nb_cles="3 clés")
        sol = ElementEDL.objects.create(edl=sortie, piece="Séjour", ordre=1, nom="Sol", etat="u", commentaire="Rayure près de la fenêtre")
        ElementEDL.objects.create(edl=sortie, piece="Séjour", ordre=2, nom="Placard ajouté", etat="b")
        tampon = io.BytesIO()
        Image.new("RGB", (400, 300), (120, 90, 60)).save(tampon, "JPEG")
        logique.enregistrer_photo(sol, SimpleUploadedFile("p.jpg", tampon.getvalue(), content_type="image/jpeg"))
        sortie.signe_le = timezone.now()
        sortie.save()
        return sortie

    def test_choix_propose_seulement_s_il_y_a_une_sortie_signee(self):
        url = f"/baux/{self.nouveau.pk}/etat-des-lieux/entree/"
        self.assertNotIn('name="depart"', self.client.get(url).content.decode())
        self._sortie_signee()
        page = self.client.get(url).content.decode()
        self.assertIn("Partir de l'état des lieux de sortie du 20/11/2026", page)
        self.assertIn("ANCIEN", page)
        self.assertIn('value="modele"', page)

    def test_reprise_de_la_sortie_et_photo_supprimable(self):
        sortie = self._sortie_signee()
        self.client.post(f"/baux/{self.nouveau.pk}/etat-des-lieux/entree/", {"signataire_bailleur": "SCI", "depart": "sortie"})
        entree = EtatDesLieux.objects.get(bail=self.nouveau, type="entree")
        self.assertEqual(entree.repris_de, sortie)
        self.assertEqual((entree.compteur_electricite, entree.nb_cles), ("12345", "3 clés"))
        elements = list(entree.elements.order_by("ordre"))
        self.assertEqual([(e.nom, e.etat, e.commentaire) for e in elements], [("Sol", "u", "Rayure près de la fenêtre"), ("Placard ajouté", "b", "")])
        photo = elements[0].photos.get()
        self.assertEqual(photo.reprise_du, date(2026, 11, 20))
        self.assertNotEqual(photo.image.name, sortie.photos.get().image.name)  # une copie : la sortie signée ne bouge pas
        page = self.client.get(f"/etats-des-lieux/{entree.pk}/saisie/?etape=1").content.decode()
        self.assertIn("sortie du 20/11/2026", page)
        self.assertIn(f'value="photo_supprimer:{photo.pk}"', page)
        self.client.post(f"/etats-des-lieux/{entree.pk}/saisie/?etape=1", {"action": f"photo_supprimer:{photo.pk}"})
        self.assertFalse(elements[0].photos.exists())
        self.assertEqual(sortie.photos.count(), 1)
        self.assertTrue(sortie.photos.get().image.storage.exists(sortie.photos.get().image.name))  # le fichier de la sortie reste

    def test_partir_du_modele(self):
        self._sortie_signee()
        self.client.post(f"/baux/{self.nouveau.pk}/etat-des-lieux/entree/", {"signataire_bailleur": "SCI", "depart": "modele"})
        entree = EtatDesLieux.objects.get(bail=self.nouveau, type="entree")
        self.assertIsNone(entree.repris_de)
        self.assertEqual(list(dict(logique.pieces(entree))), ["Séjour", "Cuisine"])
        self.assertFalse(entree.elements.exclude(etat="").exists())

    def test_sortie_non_signee_ou_du_meme_bail_ignoree(self):
        from .models import ElementEDL
        brouillon = EtatDesLieux.objects.create(bail=self.ancien, type="sortie", date=date(2026, 11, 20))
        ElementEDL.objects.create(edl=brouillon, piece="Séjour", nom="Sol", etat="u")
        self.assertIsNone(EtatDesLieux(bail=self.nouveau, type="entree").sortie_precedente())
        self.assertIsNone(EtatDesLieux(bail=self.ancien, type="entree").sortie_precedente())
