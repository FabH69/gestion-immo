"""Étanchéité des espaces : un compte d'un espace séparé ne voit jamais rien de l'espace principal, et inversement.

Les données de l'espace principal portent la marque FABIEN-SECRET, celles de l'espace séparé TESTEUR-SECRET : chaque page
parcourue est lue en entier pour vérifier que la marque de l'autre n'y est pas."""
import shutil
import tempfile
from datetime import date
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import connections
from django.test import TestCase, override_settings
from django.urls import get_resolver, reverse

from patrimoine.models import Bail, Bien, Candidature, Locataire, Lot, ParametresMail, PhotoLot, Proprietaire, Rappel

from . import aiguillage
from .models import Espace, LienInscription, Membre

MARQUE_FABIEN = "FABIEN-SECRET"
MARQUE_TESTEUR = "TESTEUR-SECRET"
_DOSSIER = None


def setUpModule():
    global _DOSSIER
    _DOSSIER = tempfile.mkdtemp(prefix="espaces-tests-")


def tearDownModule():
    shutil.rmtree(_DOSSIER, ignore_errors=True)


def _remplir(marque):
    """Quelques données marquées dans la base ouverte."""
    p = Proprietaire.objects.create(nom=f"SCI {marque}", type=Proprietaire.Type.SCI_IR)
    bien = Bien.objects.create(proprietaire=p, nom=f"Immeuble {marque}", adresse=f"1 rue {marque}", code_postal="69000", ville="Lyon")
    lot = Lot.objects.create(bien=bien, designation=f"Apt {marque}")
    loc = Locataire.objects.create(nom=f"DUPONT {marque}", prenom="Jean")
    Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=700).locataires.add(loc)
    Rappel.objects.create(titre=f"Rappel {marque}", date=date(2026, 12, 30))
    c = Candidature.objects.create(lot=lot, prenom="Léa", nom=f"Candidate {marque}", email="lea@example.com")
    return bien, lot, c


class _BasesDesTests(set):
    """La base principale (dans la transaction du test) et les fichiers d'espace créés pendant le test."""

    def __contains__(self, alias):
        return alias == "default" or str(alias).startswith(aiguillage.PREFIXE)


class EspacesBase(TestCase):
    databases = _BasesDesTests({"default"})

    @classmethod
    def _validate_databases(cls):
        return _BasesDesTests({"default"})

    def setUp(self):
        racine = Path(_DOSSIER) / self._testMethodName
        racine.mkdir(parents=True, exist_ok=True)
        reglages = override_settings(ESPACES_ROOT=Path(_DOSSIER) / "bases", PRIVE_ROOT=racine / "prive", MEDIA_ROOT=racine / "media")
        reglages.enable()
        self.addCleanup(reglages.disable)
        self.addCleanup(self._fermer_espaces)
        self.client.raise_request_exception = False
        # espace principal (Fabien)
        self.fabien = User.objects.create_superuser("fabien", "fabien@example.com", "mdp-fabien-2027")
        self.bien_f, self.lot_f, self.cand_f = _remplir(MARQUE_FABIEN)
        ParametresMail.objects.create(adresse="fabien@example.com", mot_de_passe="x", nom_expediteur=f"Fabien {MARQUE_FABIEN}")
        # espace séparé (testeur)
        self.testeur = User.objects.create_user("marie@example.com", "marie@example.com", "mdp-testeur-2027", first_name="Marie")
        self.espace = aiguillage.creer_espace(self.testeur, "Espace de Marie")
        self.alias = self.espace.alias
        with aiguillage.ouvrir(self.alias):
            self.bien_t, self.lot_t, self.cand_t = _remplir(MARQUE_TESTEUR)

    def _fermer_espaces(self):
        for nom in [n for n in connections.settings if n.startswith(aiguillage.PREFIXE)]:
            connections[nom].close()
            del connections[nom]
            del connections.settings[nom]
            aiguillage._a_jour.discard(nom)
        for f in (Path(_DOSSIER) / "bases").glob("espace-*.sqlite3*"):
            f.unlink()


class DonneesSepareesTests(EspacesBase):
    def test_les_donnees_sont_dans_deux_fichiers(self):
        self.assertTrue(Bien.objects.filter(nom__contains=MARQUE_FABIEN).exists())
        self.assertFalse(Bien.objects.filter(nom__contains=MARQUE_TESTEUR).exists())
        with aiguillage.ouvrir(self.alias):
            self.assertEqual(list(Bien.objects.values_list("nom", flat=True)), [f"Immeuble {MARQUE_TESTEUR}"])
        self.assertTrue(aiguillage.fichier(self.espace.pk).exists())

    def test_titulaire_sans_droit_sur_le_site(self):
        self.testeur.refresh_from_db()
        self.assertFalse(self.testeur.is_superuser)
        self.assertTrue(self.testeur.is_staff)
        self.assertEqual(Membre.objects.get(utilisateur=self.testeur).espace, self.espace)


def _adresses_sans_parametre():
    """Toutes les pages nommées de l'appli qui n'ont pas besoin de paramètre, plus les listes de l'administration."""
    from django.contrib import admin

    adresses = set()
    resolveur = get_resolver()
    for nom in list(resolveur.reverse_dict):
        if not isinstance(nom, str):
            continue
        try:
            adresses.add(reverse(nom))
        except Exception:  # noqa: BLE001 — page qui demande un paramètre
            pass
    for modele in admin.site._registry:
        if modele._meta.app_label in ("patrimoine", "simulateurs"):
            adresses.add(reverse(f"admin:{modele._meta.app_label}_{modele._meta.model_name}_changelist"))
    a_eviter = ("/admin/logout/", "/logout", "/sw.js", "/reglages/sauvegardes/", "/admin/password_reset")
    return sorted(a for a in adresses if not a.startswith(a_eviter))


class PagesTests(EspacesBase):
    def test_aucune_page_ne_montre_les_donnees_de_l_autre(self):
        adresses = _adresses_sans_parametre()
        self.assertGreater(len(adresses), 100)
        for qui, marque_autre, marque_soi in ((self.testeur, MARQUE_FABIEN, MARQUE_TESTEUR), (self.fabien, MARQUE_TESTEUR, MARQUE_FABIEN)):
            self.client.force_login(qui)
            vu_soi = 0
            for adresse in adresses:
                r = self.client.get(adresse)
                contenu = r.content.decode("utf-8", "replace") if not getattr(r, "streaming", False) else ""
                self.assertNotIn(marque_autre, contenu, f"{qui.username} voit une donnée de l'autre espace sur {adresse}")
                vu_soi += marque_soi in contenu
            self.assertGreater(vu_soi, 5, f"{qui.username} ne voit pas ses propres données")
            self.client.logout()

    def test_fiche_de_l_autre_espace_introuvable(self):
        self.client.force_login(self.testeur)
        # même numéro de fiche dans les deux fichiers : c'est toujours celle de son espace qui s'ouvre
        r = self.client.get(reverse("admin:patrimoine_bien_change", args=[self.bien_f.pk]))
        self.assertNotIn(MARQUE_FABIEN, r.content.decode())
        r = self.client.get(reverse("admin:patrimoine_bien_change", args=[self.bien_f.pk + 1000]), follow=True)
        self.assertNotIn(MARQUE_FABIEN, r.content.decode())

    def test_ecrans_du_site_fermes(self):
        self.client.force_login(self.testeur)
        for adresse in ["/reglages/sauvegardes/", "/admin/auth/user/", f"/admin/auth/user/{self.fabien.pk}/change/",
                        "/reglages/inscriptions/", "/admin/espaces/espace/", "/admin/blog/article/"]:
            self.assertIn(self.client.get(adresse).status_code, (302, 403, 404), adresse)
        accueil = self.client.get("/admin/").content.decode()
        self.assertNotIn(reverse("sauvegardes"), accueil)
        self.assertNotIn("Mode test", accueil)
        self.assertNotIn("fabien@example.com", accueil)

    def test_titulaire_regle_ses_mails_et_sa_banque(self):
        self.client.force_login(self.testeur)
        self.assertEqual(self.client.get(reverse("connexion_bancaire")).status_code, 200)
        self.assertEqual(self.client.get("/admin/patrimoine/parametresmail/add/").status_code, 200)
        self.assertEqual(self.client.get(reverse("envois_automatiques")).status_code, 200)

    def test_cookie_mode_test_ignore(self):
        self.client.force_login(self.testeur)
        self.client.cookies["base"] = "essai"
        r = self.client.get(reverse("admin:patrimoine_bien_changelist"))
        self.assertContains(r, MARQUE_TESTEUR)

    def test_compte_cree_par_fabien_reste_dans_son_espace(self):
        conjoint = User.objects.create_user("conjoint", "c@example.com", "mdp-conjoint-2027", is_staff=True, is_superuser=True)
        self.client.force_login(conjoint)
        r = self.client.get(reverse("admin:patrimoine_bien_changelist"))
        self.assertContains(r, MARQUE_FABIEN)
        self.assertNotContains(r, MARQUE_TESTEUR)


class FichiersTests(EspacesBase):
    def _photo(self, lot):
        from io import BytesIO

        from PIL import Image

        tampon = BytesIO()
        Image.new("RGB", (4, 4), "red").save(tampon, "JPEG")
        return PhotoLot.objects.create(lot=lot, image=ContentFile(tampon.getvalue(), name="photo.jpg"))

    def test_photo_d_un_espace_rangee_a_part_et_servie_au_seul_membre(self):
        photo_f = self._photo(self.lot_f)
        with aiguillage.ouvrir(self.alias):
            photo_t = self._photo(self.lot_t)
            url_t = photo_t.image.url
            chemin_t = Path(photo_t.image.path)
        self.assertTrue(url_t.startswith(f"/prive/espaces/{self.espace.pk}/media/"))
        self.assertIn(f"espaces/{self.espace.pk}/media", str(chemin_t))
        self.assertTrue(photo_f.image.url.startswith("/media/"))
        self.client.force_login(self.testeur)
        self.assertEqual(self.client.get(url_t).status_code, 200)
        # les fichiers de l'espace principal ne s'ouvrent pas depuis l'espace séparé
        self.assertEqual(self.client.get("/prive/factures/x.pdf").status_code, 404)
        self.client.force_login(self.fabien)
        self.assertEqual(self.client.get(url_t).status_code, 404)

    def test_piece_privee_d_un_espace(self):
        from patrimoine.models import stockage_prive

        with aiguillage.ouvrir(self.alias):
            nom = stockage_prive().save("factures/facture.pdf", ContentFile(b"%PDF-1.4 TESTEUR"))
            url = stockage_prive().url(nom)
        self.assertTrue(url.startswith(f"/prive/espaces/{self.espace.pk}/prive/factures/"))
        self.assertFalse((Path(stockage_prive().location) / nom).exists())  # pas dans les pièces de l'espace principal
        self.client.force_login(self.testeur)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), b"%PDF-1.4 TESTEUR")
        self.client.force_login(self.fabien)
        self.assertEqual(self.client.get(url).status_code, 404)


class LiensPublicsTests(EspacesBase):
    def test_candidature_d_un_espace_par_son_lien(self):
        from django.test import RequestFactory

        from patrimoine import mails

        with aiguillage.ouvrir(self.alias):
            lien = mails.lien_candidature(self.cand_t, RequestFactory().get("/"))
        self.assertIn(f"/e/{self.espace.pk}/candidature/{self.cand_t.jeton}/", lien)
        r = self.client.get(f"/e/{self.espace.pk}/candidature/{self.cand_t.jeton}/")
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, MARQUE_FABIEN)
        # sans le préfixe, ou avec celui d'un autre espace : introuvable
        self.assertEqual(self.client.get(f"/candidature/{self.cand_t.jeton}/").status_code, 404)
        self.assertEqual(self.client.get(f"/e/{self.espace.pk}/candidature/{self.cand_f.jeton}/").status_code, 404)
        # le lien de l'espace principal ne change pas
        self.assertEqual(self.client.get(f"/candidature/{self.cand_f.jeton}/").status_code, 200)

    def test_prefixe_refuse_ailleurs(self):
        self.client.force_login(self.fabien)
        self.assertEqual(self.client.get(f"/e/{self.espace.pk}/admin/patrimoine/bien/").status_code, 404)
        self.assertEqual(self.client.get("/e/999/candidature/x/").status_code, 404)

    def test_agenda_de_l_espace(self):
        from patrimoine.models import AbonnementAgenda

        a = AbonnementAgenda.objects.using("default").create(utilisateur=self.testeur, jeton=AbonnementAgenda.nouveau_jeton(),
                                                             types="")
        with aiguillage.ouvrir(self.alias):
            Rappel.objects.filter(titre__contains=MARQUE_TESTEUR).update(dans_agenda=True)
        Rappel.objects.update(dans_agenda=True)
        r = self.client.get(reverse("agenda_flux", args=[a.jeton]))
        self.assertContains(r, MARQUE_TESTEUR)
        self.assertNotContains(r, MARQUE_FABIEN)


class NotificationsTests(EspacesBase):
    def test_candidature_notifiee_aux_seuls_comptes_de_l_espace(self):
        from unittest import mock

        from patrimoine import notifications
        from patrimoine.models import ReglagesNotifications

        for u in (self.fabien, self.testeur):
            ReglagesNotifications.objects.using("default").create(utilisateur=u, actif=True, types="candidatures")
        with mock.patch.object(notifications, "envoyer") as envoyer:
            with aiguillage.ouvrir(self.alias):
                notifications.candidature_recue(self.cand_t)
        self.assertEqual([c.args[0] for c in envoyer.call_args_list], [self.testeur])
        with mock.patch.object(notifications, "envoyer") as envoyer:
            notifications.candidature_recue(self.cand_f)
        self.assertEqual([c.args[0] for c in envoyer.call_args_list], [self.fabien])

    def test_resume_du_jour_calcule_dans_l_espace_de_chacun(self):
        from unittest import mock

        from patrimoine import notifications

        vus = {}

        def resume(user, aujourdhui=None):
            vus[user.username] = list(Bien.objects.values_list("nom", flat=True))
            return []

        from patrimoine.models import AppareilNotification, ReglagesNotifications

        for u in (self.fabien, self.testeur):
            ReglagesNotifications.objects.using("default").create(utilisateur=u, actif=True, heure=0)
            AppareilNotification.objects.using("default").create(utilisateur=u, endpoint=f"https://push.example/{u.pk}",
                                                                 p256dh="x", auth="y")
        with mock.patch.object(notifications, "resume", side_effect=resume):
            notifications.envoyer_resumes()
        self.assertEqual(vus["marie@example.com"], [f"Immeuble {MARQUE_TESTEUR}"])
        self.assertEqual(vus["fabien"], [f"Immeuble {MARQUE_FABIEN}"])


class TachesDeNuitTests(EspacesBase):
    def test_chaque_espace_a_sa_tache(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import call_command

        from patrimoine import loyers_auto

        vus = []

        def generer():
            vus.append(sorted(Bien.objects.values_list("nom", flat=True)))
            return 0

        with mock.patch.object(loyers_auto, "generer_si_besoin", side_effect=generer), \
                mock.patch("patrimoine.tache_quotidienne.lancer", return_value=["ok"]):
            call_command("taches_de_nuit", "--sans-sauvegarde", stdout=StringIO(), stderr=StringIO())
        self.assertEqual(vus, [[f"Immeuble {MARQUE_FABIEN}"], [f"Immeuble {MARQUE_TESTEUR}"]])


class InscriptionTests(EspacesBase):
    def test_lien_puis_compte_puis_espace_vide(self):
        self.client.force_login(self.fabien)
        r = self.client.post(reverse("lien_inscription"), {"note": "Paul"}, follow=True)
        self.assertContains(r, "Lien créé")
        lien = LienInscription.objects.get(note="Paul")
        self.client.logout()
        adresse = f"/inscription/{lien.jeton}/"
        self.assertContains(self.client.get(adresse), "Créer mon compte")
        r = self.client.post(adresse, {"prenom": "Paul", "nom": "Martin", "email": "Paul@Example.com",
                                       "password1": "Un-mot-de-passe-2027", "password2": "Un-mot-de-passe-2027"}, follow=True)
        self.assertEqual(r.status_code, 200)
        paul = User.objects.get(username="paul@example.com")
        espace = Membre.objects.get(utilisateur=paul).espace
        self.assertNotEqual(espace, self.espace)
        r = self.client.get(reverse("admin:patrimoine_bien_changelist"))
        self.assertNotContains(r, MARQUE_FABIEN)
        self.assertNotContains(r, MARQUE_TESTEUR)
        with aiguillage.ouvrir(espace.alias):
            self.assertFalse(Bien.objects.exists())
        # le lien ne sert qu'une fois
        self.client.logout()
        self.assertEqual(self.client.get(adresse).status_code, 410)

    def test_page_des_liens_reservee_au_site(self):
        self.client.force_login(self.testeur)
        self.assertIn(self.client.get(reverse("lien_inscription")).status_code, (403, 404))
        self.assertEqual(self.client.get("/inscription/inconnu/").status_code, 404)

    def test_adresse_deja_prise(self):
        lien = LienInscription.objects.create(cree_par=self.fabien)
        r = self.client.post(f"/inscription/{lien.jeton}/", {"prenom": "F", "nom": "H", "email": "fabien@example.com",
                                                              "password1": "Un-mot-de-passe-2027", "password2": "Un-mot-de-passe-2027"})
        self.assertContains(r, "Un compte existe déjà")
        self.assertEqual(Espace.objects.count(), 1)


class SauvegardeTests(EspacesBase):
    def test_sauvegarde_copie_chaque_espace(self):
        import sqlite3

        from patrimoine import sauvegarde

        dossier = Path(_DOSSIER) / self._testMethodName / "copie"
        dossier.mkdir(parents=True)
        copies = sauvegarde._copier_espaces(dossier)
        self.assertEqual([c.name for c in copies], [f"espace-{self.espace.pk}.sqlite3"])
        noms = sqlite3.connect(copies[0]).execute("select nom from patrimoine_bien").fetchall()
        self.assertEqual(noms, [(f"Immeuble {MARQUE_TESTEUR}",)])


class ModeleViergeTests(EspacesBase):
    def test_chaque_nouvel_espace_a_les_fichiers_de_ses_modeles(self):
        """Les modèles Word créés par les migrations sont recopiés avec le modèle vierge (2e espace compris)."""
        from patrimoine.models import ModeleDocument

        with override_settings(CHARGER_MODELES=True):  # hors tests, les migrations créent les modèles Word
            aiguillage.preparer_modele()
        aliases = []
        for nom in ("paul", "lea"):
            compte = User.objects.create_user(f"{nom}@example.com", f"{nom}@example.com", "mdp-compte-2027")
            aliases.append(aiguillage.creer_espace(compte, nom).alias)
        aiguillage.preparer_modele()  # les tests suivants retrouvent un modèle sans modèles Word
        for alias in aliases:
            with aiguillage.ouvrir(alias):
                modeles = list(ModeleDocument.objects.exclude(fichier=""))
                self.assertTrue(modeles, alias)
                for m in modeles:
                    self.assertTrue(m.fichier.storage.exists(m.fichier.name), f"{alias} : {m.fichier.name}")

    def test_commande_migrer_espaces(self):
        from io import StringIO

        from django.core.management import call_command

        sortie = StringIO()
        call_command("migrer_espaces", stdout=sortie, stderr=sortie)
        self.assertIn("1 espace(s) à jour", sortie.getvalue())
        self.assertNotIn("non préparé", sortie.getvalue())
        self.assertTrue(aiguillage._modele_vierge().exists())


@override_settings(SAUVEGARDE_AUTO=False, LOYERS_AUTO=False)
class AvantMigrationTests(TestCase):
    """Mise à jour du serveur : le nouveau code tourne avant ses migrations (sauvegarde d'avant mise à jour, service
    redémarré, tâche de nuit). Sans les tables des espaces, tout doit marcher comme avant, dans l'espace principal."""

    def setUp(self):
        from django.db import connection

        with connection.cursor() as c:  # annulé à la fin du test (transaction)
            for table in ("espaces_lieninscription", "espaces_membre", "espaces_espace"):
                c.execute(f'DROP TABLE "{table}"')
        aiguillage._tables_pretes = False
        self.addCleanup(setattr, aiguillage, "_tables_pretes", False)
        self.fabien = User.objects.create_superuser("fabien", "fabien@example.com", "mdp-fabien-2027")
        _remplir(MARQUE_FABIEN)

    def test_sauvegarde_d_avant_mise_a_jour(self):
        from patrimoine import sauvegarde

        dossier = Path(tempfile.mkdtemp(prefix="espaces-maj-"))
        self.addCleanup(shutil.rmtree, dossier, True)
        self.assertEqual(sauvegarde._copier_espaces(dossier), [])
        self.assertFalse(aiguillage.tables_pretes())

    def test_pages_et_taches_de_nuit(self):
        self.client.force_login(self.fabien)
        for page in ("/admin/", "/admin/patrimoine/bien/", "/a-faire/", "/e/1/candidature/x/"):
            r = self.client.get(page)
            self.assertIn(r.status_code, (200, 404) if page.startswith("/e/") else (200,), page)
        self.assertContains(self.client.get("/admin/patrimoine/bien/"), MARQUE_FABIEN)
        self.assertEqual(list(aiguillage.utilisateurs_de_l_espace()), [self.fabien])
        # tâche de nuit (sa sauvegarde complète est rejouée sur une copie du serveur, pas ici : bloquée dans un test)
        self.assertEqual(aiguillage.tous_les_alias(), [])
        from patrimoine import notifications

        notifications.envoyer_resumes()
