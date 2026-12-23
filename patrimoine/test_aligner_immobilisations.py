"""Registre LMNP aligné sur l'écran du cabinet (commande aligner_immobilisations) et dotations imposées par année.
Données : fichier deploiement/reprise/lmnp-immos-cabinet-2026.json sur deux biens fictifs « Chazay » et « Chasselay »,
avec les fiches regroupées d'une reprise de FEC (travaux et mobilier de Chazay en une fiche chacun)."""
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import TestCase

from . import amortissements
from .admin.immobilisations import lire_dotations, texte_dotations
from .management.commands.aligner_immobilisations import aligner
from .models import Bien, Immobilisation, Proprietaire

D = Decimal
FICHIER = Path(settings.BASE_DIR) / "deploiement" / "reprise" / "lmnp-immos-cabinet-2026.json"


class DotationsImposeesTests(TestCase):
    def setUp(self):
        p = Proprietaire.objects.create(nom="Martin", type=Proprietaire.Type.NOM_PROPRE)
        self.bien = Bien.objects.create(proprietaire=p, nom="Chasselay", adresse="24 place", code_postal="69380",
                                        ville="Chasselay", comptabilite="lmnp")

    def test_annee_imposee_et_dernier_exercice_rattrape(self):
        i = Immobilisation.objects.create(bien=self.bien, designation="Bâtiment", categorie="gros_oeuvre", valeur=D(89464),
                                          duree=25, mise_en_service=date(2024, 4, 1), dotations_comptable={"2026": "3568.68"})
        p = {l["annee"]: l["dotation"] for l in amortissements.plan(i)}
        self.assertEqual(p[2025], D("3578.56"))
        self.assertEqual(p[2026], D("3568.68"))
        self.assertEqual(p[2027], D("3578.56"))
        self.assertEqual(p[2049], D("904.52"))  # 894,64 + les 9,88 € non pris en 2026
        self.assertEqual(sum(p.values()), D(89464))

    def test_saisie_dans_la_fiche(self):
        self.assertEqual(lire_dotations("2026 : 3 568,68 €\n\n2027=10"), {"2026": "3568.68", "2027": "10.00"})
        self.assertEqual(texte_dotations({"2026": "3568.68"}), "2026 : 3568,68")
        with self.assertRaises(ValueError):
            lire_dotations("deux mille : 12")


class AlignerCabinetTests(TestCase):
    def setUp(self):
        p = Proprietaire.objects.create(nom="Hunault", type=Proprietaire.Type.NOM_PROPRE)
        self.chazay = Bien.objects.create(proprietaire=p, nom="Chazay", adresse="7 place du Marché", code_postal="69380",
                                          ville="Chazay-d'Azergues", comptabilite="lmnp")
        self.chasselay = Bien.objects.create(proprietaire=p, nom="Chasselay", adresse="24 place du Vieux Marché",
                                             code_postal="69380", ville="Chasselay", comptabilite="lmnp")
        fec = dict(origine="fec", annee_reprise=2026)
        for bien, des, cat, val, duree, mes, ant in [
            (self.chazay, "Travaux", "agencements", "23874.98", 10, date(2024, 1, 20), "4645.30"),
            (self.chazay, "Mobilier", "mobilier", "2469.97", 7, date(2024, 2, 25), "648.78"),
            (self.chazay, "Constructions", "gros_oeuvre", "74400", 25, date(2024, 2, 25), "5505.60"),
            (self.chasselay, "Bâtiment", "gros_oeuvre", "89464", 25, date(2024, 4, 1), "6262.48"),
        ]:
            Immobilisation.objects.create(bien=bien, designation=des, categorie=cat, valeur=D(val), duree=duree,
                                          mise_en_service=mes, amortissements_anterieurs=D(ant), **fec)
        self.donnees = json.loads(FICHIER.read_text(encoding="utf-8"))

    def lancer(self, enregistrer=True):
        out = []
        r = aligner(self.donnees, enregistrer=enregistrer, sortie=out.append)
        return r, "\n".join(out)

    def test_simulation_n_ecrit_rien(self):
        r, texte = self.lancer(enregistrer=False)
        self.assertIn("Simulation", texte)
        self.assertEqual(r[2026], (D("10545.60"), D("10545.60")))
        self.assertEqual(Immobilisation.objects.count(), 4)
        self.assertFalse(Immobilisation.objects.exclude(dotations_comptable={}).exists())

    def test_aucun_ecart_au_31_12_2026(self):
        r, texte = self.lancer()
        self.assertIn("✓ identique au cabinet", texte)
        self.assertIn("cumul au 31/12/2026 : 29 934,77 €", texte)
        self.assertEqual(Immobilisation.objects.count(), 15)
        self.assertFalse(Immobilisation.objects.filter(valeur__in=[D("23874.98"), D("2469.97")]).exists())
        # les fiches existantes sont mises à jour (pas de doublon), les autres créées sur le bon bien
        self.assertEqual(Immobilisation.objects.filter(valeur=D(74400)).get().origine, "fec")
        so_tech = Immobilisation.objects.get(valeur=D("43.98"))
        self.assertEqual((so_tech.bien, so_tech.duree), (self.chazay, 10))
        self.assertEqual(Immobilisation.objects.get(valeur=D(22366)).bien, self.chasselay)
        situations = [amortissements.situation(i, 2026) for i in Immobilisation.objects.all()]
        self.assertEqual(sum(s["anterieurs"] for s in situations), D("19389.17"))
        self.assertEqual(sum(s["dotation"] for s in situations), D("10545.60"))
        self.assertEqual(sum(s["vnc"] for s in situations), D("217672.44"))  # 247 607,21 − 29 934,77
        # relancer ne change rien
        r, _ = self.lancer()
        self.assertEqual(Immobilisation.objects.count(), 15)


class FicheAdminTests(TestCase):
    def test_fiche_affiche_et_enregistre_les_dotations(self):
        from django.contrib.auth.models import User

        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        p = Proprietaire.objects.create(nom="Martin", type=Proprietaire.Type.NOM_PROPRE)
        bien = Bien.objects.create(proprietaire=p, nom="Chazay", adresse="7 place", code_postal="69380", ville="Chazay",
                                   comptabilite="lmnp")
        i = Immobilisation.objects.create(bien=bien, designation="So tech", categorie="mobilier", valeur=D("43.98"), duree=10,
                                          mise_en_service=date(2024, 2, 25), dotations_comptable={"2026": "4.44"})
        url = f"/admin/patrimoine/immobilisation/{i.pk}/change/"
        r = self.client.get(url)
        self.assertContains(r, "2026 : 4,44")
        donnees = {"designation": "So tech", "bien": bien.pk, "categorie": "mobilier", "origine": "saisie", "valeur": "43.98",
                   "mise_en_service": "2024-02-25", "duree": "10", "amortissements_anterieurs": "0",
                   "dotations_texte": "2026 : 4,39", "notes": ""}
        r = self.client.post(url, donnees)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["adminform"].form.errors)
        i.refresh_from_db()
        self.assertEqual(i.dotations_comptable, {"2026": "4.39"})
        self.assertEqual(amortissements.dotation(i, 2026), D("4.39"))
