"""Bilan d'ouverture saisi d'un coup depuis un fichier JSON (commande reprendre_bilan_ouverture), immobilisations
achetées avant le bilan et mises en service après, dotation de la 1re année prise du tableau du comptable.
Données : fichier deploiement/reprise/h-invest-bilan-31-12-2024.json sur une SARL fictive."""
import io
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase

from . import amortissements, bilan_ouverture, dossiers, plaquette
from .management.commands.reprendre_bilan_ouverture import reprendre
from .models import Bien, CompteBancaire, Immobilisation, LigneBilanOuverture, Lot, Proprietaire

D = Decimal
FICHIER = Path(settings.BASE_DIR) / "deploiement" / "reprise" / "h-invest-bilan-31-12-2024.json"


class PremiereDotationTests(TestCase):
    def setUp(self):
        sarl = Proprietaire.objects.create(nom="SARL Test", type=Proprietaire.Type.SARL_FAMILLE)
        self.bien = Bien.objects.create(proprietaire=sarl, nom="Local", comptabilite="societe")

    def test_premiere_annee_du_comptable_puis_lineaire(self):
        i = Immobilisation.objects.create(bien=self.bien, designation="Mobilier", categorie="mobilier", valeur=D("12839.66"),
                                          duree=7, mise_en_service=date(2025, 3, 1), premiere_dotation=D("1490.79"))
        p = amortissements.plan(i)
        self.assertEqual(p[0]["dotation"], D("1490.79"))
        self.assertEqual(p[1]["dotation"], D("1834.24"))
        self.assertEqual(p[-1]["cumul"], D("12839.66"))

    def test_sans_premiere_dotation_prorata_360(self):
        i = Immobilisation.objects.create(bien=self.bien, designation="Mobilier", categorie="mobilier", valeur=D(7200),
                                          duree=6, mise_en_service=date(2025, 7, 1))
        self.assertEqual(amortissements.dotation(i, 2025), D("600.00"))


class RepriseJsonTests(TestCase):
    def setUp(self):
        self.sarl = Proprietaire.objects.create(nom="SARL H INVEST", type=Proprietaire.Type.SARL_FAMILLE)
        self.bien = Bien.objects.create(proprietaire=self.sarl, nom="Le local", comptabilite="societe",
                                        date_acquisition=date(2024, 6, 14))
        Lot.objects.create(bien=self.bien, designation="Local")
        self.code = f"societe-{self.sarl.pk}"
        self.donnees = json.loads(FICHIER.read_text(encoding="utf-8"))

    def lancer(self, enregistrer=True):
        out = []
        b = reprendre(self.donnees, enregistrer=enregistrer, sortie=out.append)
        return b, "\n".join(out)

    def test_simulation_n_ecrit_rien(self):
        b, texte = self.lancer(enregistrer=False)
        self.assertIn("Simulation", texte)
        self.assertEqual(b["ecart"], 0)
        self.assertFalse(Immobilisation.objects.exists())
        self.assertFalse(LigneBilanOuverture.objects.exists())

    def test_bilan_equilibre_et_egal_a_la_plaquette(self):
        b, texte = self.lancer()
        self.assertEqual(Immobilisation.objects.count(), 20)
        self.assertEqual(LigneBilanOuverture.objects.filter(dossier=self.code, annee=2025).count(), 13)
        self.assertEqual(b["immo_net"], D("316613.44"))
        self.assertEqual(b["immo_amort"], 0)
        self.assertEqual(b["actif"], D("325904.33"))
        self.assertEqual(b["ecart"], 0)
        self.assertIn("✓ identique", texte)
        # achetées en 2024 : à l'actif au 31/12/2024 alors qu'en service le 01/06/2025
        self.assertEqual(len(b["pas_en_service"]), 20)
        self.assertEqual(Immobilisation.objects.get(valeur=D("11672.93")).date_achat, date(2024, 12, 1))

    def test_dotations_2025_egales_a_dougs(self):
        self.lancer()
        d = dossiers.trouver(self.code)
        _, total = amortissements.registre(d, 2025)
        self.assertEqual(total["dotation"], D("11297.30"))

    def test_relancer_ne_double_rien(self):
        self.lancer()
        self.lancer()
        self.assertEqual(Immobilisation.objects.count(), 20)
        self.assertEqual(LigneBilanOuverture.objects.filter(dossier=self.code, annee=2025).count(), 13)

    def test_fiches_globales_remplacees_par_le_detail(self):
        for des, cat, v, du in (("Terrain", "terrain", "40600.00", 0), ("Construction", "gros_oeuvre", "178324.68", 30),
                                ("Aménagement", "agencements", "84849.10", 14), ("Mobilier", "mobilier", "12839.66", 7)):
            Immobilisation.objects.create(bien=self.bien, designation=des, categorie=cat, valeur=D(v), duree=du,
                                          mise_en_service=date(2025, 3, 1), annee_reprise=2026, amortissements_anterieurs=D(0))
        _, texte = self.lancer()
        self.assertEqual(Immobilisation.objects.count(), 20)
        self.assertFalse(Immobilisation.objects.filter(valeur__in=[D("178324.68"), D("84849.10"), D("12839.66")]).exists())
        terrain = Immobilisation.objects.get(valeur=D("40600.00"))
        self.assertEqual((terrain.designation, terrain.mise_en_service), ("Terrain", date(2025, 6, 1)))
        self.assertIsNone(terrain.annee_reprise)
        self.assertEqual(texte.count("remplacée par le détail"), 3)
        self.assertNotIn("⚠", texte)

    def test_par_compte_et_annees_suivantes(self):
        self.lancer()
        d = dossiers.trouver(self.code)
        reg, _ = amortissements.registre(d, 2025)
        par_cat = {}
        for l in reg:
            par_cat[l["immo"].categorie] = par_cat.get(l["immo"].categorie, D(0)) + l["dotation"]
        self.assertEqual(par_cat["mobilier"], D("1490.79"))
        # deux composants de même valeur (agencements 10 ans, installations 15 ans) gardent chacun leur fiche
        self.assertEqual(Immobilisation.objects.filter(valeur=D("26748.70")).count(), 2)
        f1016 = Immobilisation.objects.get(designation="Travaux – facture n° 1016")
        self.assertEqual(amortissements.dotation(f1016, 2026), D("2948.92"))
        self.assertEqual(amortissements.plan(f1016)[-1]["cumul"], D("29489.15"))

    def test_banque_rattachee_par_mot_du_nom(self):
        c1 = CompteBancaire.objects.create(proprietaire=self.sarl, nom="Compte courant H INVEST", banque="Caisse d'Épargne")
        c2 = CompteBancaire.objects.create(proprietaire=self.sarl, nom="Compte excédent professionnel", banque="Caisse d'Épargne")
        c1.biens.add(self.bien)
        c2.biens.add(self.bien)
        self.lancer()
        self.assertEqual(LigneBilanOuverture.objects.get(compte_fec="512001").compte_bancaire, c1)
        self.assertEqual(LigneBilanOuverture.objects.get(compte_fec="512002").compte_bancaire, c2)

    def test_plaquette_n_1_reprend_le_bilan_arrete(self):
        self.lancer()
        d = dossiers.trouver(self.code)
        b = plaquette.bilan(d, 2024)
        self.assertEqual(b["source"], "arrete")
        self.assertEqual(b["immo"]["net"], D("316613.44"))
        self.assertEqual(b["total_actif"], D("325904.33"))

    def test_commande(self):
        out = io.StringIO()
        call_command("reprendre_bilan_ouverture", str(FICHIER), stdout=out)
        self.assertIn("Simulation", out.getvalue())
        call_command("reprendre_bilan_ouverture", str(FICHIER), "--enregistrer", stdout=out)
        self.assertIn("Enregistré", out.getvalue())
        self.assertEqual(Immobilisation.objects.count(), 20)


class Bilan2025Tests(RepriseJsonTests):
    """2026 part du bilan Dougs au 31/12/2025 : le registre de l'appli donne les immobilisations, le fichier le reste."""

    def test_bilan_31_12_2025_equilibre_comme_dougs(self):
        self.lancer()
        donnees = json.loads((Path(settings.BASE_DIR) / "deploiement/reprise/h-invest-bilan-31-12-2025.json").read_text("utf-8"))
        out = []
        b = reprendre(donnees, enregistrer=True, sortie=out.append)
        texte = "\n".join(out)
        self.assertNotIn("absente du fichier", texte)
        self.assertEqual((b["actif"], b["passif"], b["ecart"]), (D("315852.95"), D("315852.95"), 0))
        bilan = plaquette.calculer(dossiers.trouver(self.code), 2025)["bilan"]
        self.assertEqual((bilan["source"], bilan["resultat"]), ("arrete", D("-16793.83")))


class ComparerPlaquetteTests(RepriseJsonTests):
    REF = Path(settings.BASE_DIR) / "deploiement" / "reprise" / "h-invest-plaquette-2025-dougs.json"

    def test_ecarts_listes_poste_par_poste(self):
        from .management.commands.comparer_plaquette import comparer

        self.lancer()
        out = []
        ecarts = comparer(json.loads(self.REF.read_text(encoding="utf-8")), sortie=out.append)
        texte = "\n".join(out)
        self.assertIn("COMPTE DE RÉSULTAT", texte)
        self.assertIn("BILAN AU 31/12/2025", texte)
        postes = {e[1] for e in ecarts}
        self.assertNotIn("immo_brut", postes)  # registre repris : 316 613,44 des deux côtés
        self.assertNotIn("dotations", postes)  # 11 297,30 des deux côtés
        self.assertIn("ca", postes)  # aucune recette saisie dans ce test

    def test_mois_de_courte_duree_manquants(self):
        from .management.commands.comparer_plaquette import detail_ca
        from .models import EncaissementLCD

        lot = self.bien.lots.get()
        lot.exploitation = "courte"
        lot.save()
        for m in (6, 7, 8, 10):  # mis en service en juin : janvier-mai normal ; septembre, novembre et décembre manquent
            EncaissementLCD.objects.create(lot=lot, mois=date(2025, m, 1), ca=D(1000))
        texte = "\n".join(detail_ca(dossiers.trouver(self.code), 2025))
        self.assertIn("4 000,00", texte)
        self.assertIn("mois sans encaissement ni réservation : sept., nov., déc.", texte)

    def test_commande(self):
        out = io.StringIO()
        call_command("comparer_plaquette", str(self.REF), stdout=out)
        self.assertIn("écart", out.getvalue())
