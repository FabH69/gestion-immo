"""IRL récupéré tout seul sur l'API de l'Insee : table des indices, préremplissage du bail et de « Réviser le loyer »."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from . import irl
from .models import Bail, Bien, IndiceIRL, Lot, Proprietaire, RevisionLoyer

# extrait réel de la réponse de l'Insee (25/12/2026), raccourci
SDMX = b"""<?xml version='1.0' encoding='UTF-8'?><message:StructureSpecificData
 xmlns:message="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"><message:DataSet>
<Series IDBANK="001515333" FREQ="T" TITLE_FR="Indice de r\xc3\xa9f\xc3\xa9rence des loyers (IRL)" LAST_UPDATE="2026-10-15" DECIMALS="2">
<Obs TIME_PERIOD="2026-Q3" OBS_VALUE="148.06" OBS_STATUS="A" OBS_QUAL="DEF" OBS_TYPE="A" DATE_JO="2026-10-16"/>
<Obs TIME_PERIOD="2026-Q2" OBS_VALUE="148.37" OBS_STATUS="A" OBS_QUAL="DEF" OBS_TYPE="A" DATE_JO="2026-07-12"/>
<Obs TIME_PERIOD="2026-Q1" OBS_VALUE="146.6" OBS_STATUS="A" OBS_QUAL="DEF" OBS_TYPE="A" DATE_JO="2026-04-16"/>
<Obs TIME_PERIOD="2025-Q3" OBS_VALUE="145.77" OBS_STATUS="A" OBS_QUAL="DEF" OBS_TYPE="A" DATE_JO="2025-10-16"/>
<Obs TIME_PERIOD="2003-Q2" OBS_VALUE="106.61" OBS_STATUS="A" OBS_QUAL="DEF" OBS_TYPE="A"/>
</Series></message:DataSet></message:StructureSpecificData>"""


class LectureInseeTests(TestCase):
    def test_lire_sdmx(self):
        indices = irl.lire_sdmx(SDMX)
        self.assertEqual(indices[0], (2026, "T3", Decimal("148.06"), date(2026, 10, 16)))
        self.assertEqual(indices[2], (2026, "T1", Decimal("146.60"), date(2026, 4, 16)))
        self.assertEqual(indices[-1], (2003, "T2", Decimal("106.61"), None))  # pas de date inventée

    def test_recuperer_puis_rien_de_nouveau(self):
        with mock.patch.object(irl, "telecharger", return_value=SDMX):
            self.assertIn("5 nouvel(s) indice(s)", irl.recuperer())
            self.assertEqual(irl.recuperer(), "à jour, dernier IRL T3 2026 : 148.06")
        t3 = IndiceIRL.objects.get(annee=2026, trimestre="T3")
        self.assertEqual((t3.valeur, t3.date_parution, t3.source), (Decimal("148.06"), date(2026, 10, 16), "insee"))
        self.assertEqual(t3.variation_annuelle, Decimal("1.57"))  # 148,06 / 145,77

    def test_saisie_a_la_main_remplacee_par_l_insee(self):
        IndiceIRL.objects.create(annee=2026, trimestre="T3", valeur=Decimal("148.00"), source="manuel")
        with mock.patch.object(irl, "telecharger", return_value=SDMX):
            irl.recuperer()
        t3 = IndiceIRL.objects.get(annee=2026, trimestre="T3")
        self.assertEqual((t3.valeur, t3.source), (Decimal("148.06"), "insee"))

    def test_commande_dans_la_tache_quotidienne(self):
        from .tache_quotidienne import ETAPES

        self.assertIn("recuperer_irl", [c for c, _ in ETAPES])

    def test_insee_injoignable_ne_casse_rien(self):
        with override_settings(IRL_INSEE_AUTO=True), mock.patch.object(irl, "telecharger", side_effect=OSError("refusé")):
            irl._dernier_essai.clear()
            self.assertFalse(irl.essayer_de_recuperer())
            self.assertFalse(irl.essayer_de_recuperer())  # 2e essai dans l'heure : pas de nouvel appel
        self.assertFalse(IndiceIRL.objects.exists())

    def test_dernier_publie_et_libelle_attendu(self):
        irl.enregistrer(irl.lire_sdmx(SDMX))
        self.assertEqual(irl.dernier_publie(date(2026, 12, 25)).libelle, "T3 2026")
        self.assertEqual(irl.dernier_publie(date(2026, 10, 15)).libelle, "T2 2026")  # T3 paru au JO le 16/10
        self.assertEqual(irl.libelle_attendu("T4", date(2027, 2, 1)), "T4 2026")
        self.assertEqual(irl.libelle_attendu("T4", date(2027, 1, 10)), "T4 2025")


class PreremplissageTests(TestCase):
    def setUp(self):
        irl.enregistrer(irl.lire_sdmx(SDMX))
        proprio = Proprietaire.objects.create(nom="SCI", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(proprietaire=proprio, nom="Immeuble", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.lot = Lot.objects.create(bien=bien, designation="Apt A")
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))

    def test_nouveau_bail_prerempli(self):
        page = self.client.get("/admin/patrimoine/bail/add/").content.decode()
        self.assertIn('name="irl_valeur" value="148.06"', page)
        self.assertIn('value="IRL T3 2026 : 148.06"', page)
        self.assertIn('<option value="T3" selected>', page)

    def test_bail_existant_pas_touche(self):
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=600,
                                   irl_trimestre="T2", irl_valeur=Decimal("145.17"))
        page = self.client.get(f"/admin/patrimoine/bail/{bail.pk}/change/").content.decode()
        self.assertIn('name="irl_valeur" value="145.17"', page)

    def test_date_de_parution_reprise_de_la_table(self):
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 11, 1), loyer_hc=600,
                                   irl_trimestre="T3", irl_valeur=Decimal("148.06"))
        self.assertEqual(bail.irl_date_parution, date(2026, 10, 16))

    def test_page_revision_preremplie(self):
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 11, 1), loyer_hc=600,
                                   irl_trimestre="T3", irl_valeur=Decimal("145.77"))
        with mock.patch("patrimoine.views.loyers.timezone.localdate", return_value=date(2026, 10, 20)):
            page = self.client.get(self._url(bail)).content.decode()
        self.assertIn('name="nouvel_irl" value="148,06"', page)
        self.assertIn('name="trimestre" value="T3 2026"', page)
        self.assertIn("paru au Journal officiel le 16/10/2026", page)
        self.assertIn("+1,57 % sur un an", page)
        self.assertIn('name="ancien_irl" value="145,77"', page)  # celui du bail, pas celui de la table

    def test_indice_pas_encore_publie(self):
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2026, 2, 1), loyer_hc=600,
                                   irl_trimestre="T4", irl_valeur=Decimal("145.47"))
        with mock.patch("patrimoine.views.loyers.timezone.localdate", return_value=date(2027, 1, 20)):
            page = self.client.get(self._url(bail)).content.decode()
        self.assertIn("IRL T4 2026 pas encore récupéré", page)
        self.assertIn('name="nouvel_irl" value=""', page)

    def test_appliquer_garde_la_date_de_parution(self):
        bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 11, 1), loyer_hc=600,
                                   irl_trimestre="T3", irl_valeur=Decimal("145.77"))
        r = RevisionLoyer.objects.create(bail=bail, date_effet=date(2026, 11, 1), ancien_loyer=600, ancien_irl=Decimal("145.77"),
                                         nouvel_irl=Decimal("148.06"), trimestre="T3 2026", nouveau_loyer=Decimal("609.43"))
        r.appliquer()
        bail.refresh_from_db()
        self.assertEqual((bail.loyer_hc, bail.irl_date_parution), (Decimal("609.43"), date(2026, 10, 16)))

    def test_liste_et_bouton_insee(self):
        page = self.client.get("/admin/patrimoine/indiceirl/").content.decode()
        self.assertIn("Mettre à jour depuis l'Insee", page)
        with mock.patch.object(irl, "telecharger", side_effect=OSError("refusé")):
            reponse = self.client.post("/admin/patrimoine/indiceirl/insee/", follow=True)
        self.assertContains(reponse, "L&#x27;Insee ne répond pas")

    def _url(self, bail):
        from django.urls import reverse

        return reverse("revision_loyer", args=[bail.pk])
