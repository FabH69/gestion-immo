"""Accueil, bloc « Trésorerie » : nouvelles lignes du relevé à saisir et solde à date de chaque compte, rangé à côté de
« Comptabilité à faire », actions rapides en pleine largeur sous les chiffres clés. Toutes les données sont fictives."""
import importlib
import re
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from . import accueil, tresorerie
from .models import CompteBancaire, ImportReleve, OperationPrevue, PreferencesAccueil
from .test_banque import Base

D = Decimal
migration = importlib.import_module("patrimoine.migrations.0117_accueil_tresorerie")


class BlocTresorerieTests(Base):
    def setUp(self):
        super().setUp()
        self.jour = timezone.localdate()
        ImportReleve.objects.create(compte=self.compte, fichier="releve.ofx", format="OFX", date_fin=self.jour - timedelta(days=1),
                                    solde_fin=D("1500"))
        self.placement = CompteBancaire.objects.create(proprietaire=self.proprio, nom="Compte à terme", placement=True,
                                                       solde_initial=D("20000"), date_solde_initial=self.jour - timedelta(days=20))

    def accueil(self):
        return self.client.get("/admin/").content.decode()

    def page(self):
        return self.client.get("/loyers/tresorerie/").content.decode()

    def test_lignes_a_saisir_et_soldes(self):
        self.ligne("VIR DURAND", "800", self.jour)
        fait = self.ligne("PRLV EDF", "-50", self.jour)
        fait.statut = "rapprochee"
        fait.save()
        self.ligne("CB BRICO", "-30", self.jour)
        r = tresorerie.pour_accueil(self.jour)
        self.assertEqual(r["a_saisir"], 2)
        self.assertEqual(r["premier_a_saisir"], self.compte)
        comptes = r["titulaires"][0]["comptes"]
        self.assertEqual([l["compte"] for l in comptes], [self.compte, self.placement])  # trésorerie après le courant
        self.assertEqual(comptes[0]["a_saisir"], 2)
        self.assertEqual(r["titulaires"][0]["total"], comptes[0]["solde"] + D("20000"))
        html = self.accueil()  # accueil : le bouton « Relevés », orange, sans la liste des comptes
        self.assertIn('class="treso-tuile orange"', html)
        self.assertIn('lignes <span class="tt-long">de relevé </span>à saisir', html)
        self.assertIn(f"{self.compte.nom} : 2", html)
        self.assertIn(f"?compte={self.compte.pk}&onglet=a_verifier", html)
        # pas de liste des comptes dans le bouton Trésorerie. En janvier, la carte « Comptabilité à faire » nomme les comptes
        # dont le solde du 31/12 reste à saisir : elle est retirée avant de vérifier (le test échouait le 1/1/2027)
        treso = re.sub(r'<button[^>]*data-ouvre-compta.*?</button>|<div id="compta-detail".*?(?=<script)', "", html, flags=re.S)
        self.assertNotIn("Compte à terme", treso)
        page = self.page()  # la liste est en haut de la page Prévision, les lignes à classer dans son bandeau « À faire »
        self.assertIn("Soldes des comptes", page)
        self.assertIn("Compte à terme", page)
        self.assertIn("<b>2 lignes</b> de relevé à classer", page)
        self.assertNotIn("nouvelles lignes de relevé à classer", page)
        self.assertNotIn("Total des comptes", page)

    def test_page_prevision_comptes_a_risque_en_premier(self):
        """Demande du 27/12/2026 : sur la Prévision, les comptes à découvert ou qui passent sous zéro viennent en premier,
        et leur titulaire aussi."""
        from unittest import mock

        from .templatetags.tableau_bord import bloc_tresorerie

        def l(nom, negatif=False, prevu=None):
            return {"compte": nom, "negatif": negatif, "prevu": prevu}

        donnees = {"titulaires": [{"nom": "A", "comptes": [l("a1"), l("a2")]},
                                  {"nom": "B", "comptes": [l("b1"), l("b2", prevu={"solde": -5}), l("b3", negatif=True)]}],
                   "a_saisir": 0, "premier_a_saisir": None, "total": 0}
        with mock.patch("patrimoine.tresorerie.pour_accueil", return_value=donnees):
            r = bloc_tresorerie({"droits": {"loyers": True}}, True)
        self.assertEqual([t["nom"] for t in r["titulaires"]], ["B", "A"])
        self.assertEqual([x["compte"] for x in r["titulaires"][0]["comptes"]], ["b2", "b3", "b1"])
        self.assertFalse(r["montrer_lignes"])

    def test_a_jour_sans_ligne(self):
        html = self.accueil()
        self.assertIn('class="treso-tuile vert"', html)
        self.assertIn("Relevés à jour", html)
        self.assertIn("0 ligne à saisir", html)
        self.assertIn('class="treso-tuile neutre"', html)
        self.assertIn("aucun passage sous zéro", html)

    def test_solde_negatif_et_passage_sous_zero(self):
        OperationPrevue.objects.create(compte=self.compte, libelle="Taxe foncière", montant=D("5000"),
                                       date=self.jour + timedelta(days=10))
        ligne = tresorerie.pour_accueil(self.jour)["titulaires"][0]["comptes"][0]
        self.assertIsNotNone(ligne["prevu"])
        html = self.accueil()
        self.assertIn('class="treso-tuile rouge"', html)
        self.assertIn("Vous avez 1 compte qui passe en négatif", html)
        self.assertNotIn("Passe sous zéro", html)
        self.assertIn("Passe sous zéro", self.page())

    def test_compte_deja_negatif(self):
        ImportReleve.objects.filter(compte=self.compte).update(solde_fin=D("-120"))
        r = tresorerie.resume_accueil(self.jour)
        self.assertEqual([(n["compte"], n["date"]) for n in r["negatifs"]], [(self.compte, None)])
        html = self.accueil()
        self.assertIn("Vous avez 1 compte qui passe en négatif", html)
        self.assertIn(f"{self.compte.nom} déjà", html)

    def test_releve_ancien_signale(self):
        ImportReleve.objects.filter(compte=self.compte).update(date_fin=self.jour - timedelta(days=12))
        ligne = tresorerie.pour_accueil(self.jour)["titulaires"][0]["comptes"]
        self.assertTrue(ligne[0]["retard"])
        self.assertFalse(ligne[1]["retard"])  # compte de trésorerie suivi à la main : pas d'alerte

    def test_infos_de_synchro_en_bulle(self):
        """La date du solde et la synchro passent dans une bulle « i » (survol ou toucher) ; restent visibles les
        lignes à classer, le relevé à importer et l'accord avec la banque échu."""
        import re
        from .models import SynchroBancaire

        maintenant = timezone.now()
        SynchroBancaire.objects.create(compte=self.compte, banque="Banque test", session_id="s", compte_uid="u",
                                       valide_jusqu=maintenant - timedelta(days=1),
                                       derniere_synchro=maintenant - timedelta(hours=3))
        ImportReleve.objects.filter(compte=self.compte).update(date_fin=self.jour - timedelta(days=12))
        self.ligne("CB BRICO", "-30", self.jour - timedelta(days=13))
        self.assertIn("1 synchro à refaire", self.accueil())
        html = self.page()
        bulle = re.search(rf'<span class="infobulle" id="treso-info-{self.compte.pk}"[^>]*>(.*?)</span>', html, re.S).group(1)
        self.assertIn("synchronisé il y a", bulle)
        self.assertIn("relevé à importer ou synchro à refaire", bulle)
        self.assertIn("pris fin le", bulle)
        self.assertIn(f'aria-describedby="treso-info-{self.compte.pk}"', html)
        hors_bulle = re.sub(r'<span class="infobulle" id="treso-info-[^>]*>.*?</span>', "", html, flags=re.S)
        self.assertNotIn("synchro il y a", hors_bulle)
        self.assertNotIn("suivi à la main", hors_bulle)  # compte de trésorerie : dans sa bulle aussi
        self.assertIn("1 à classer", hors_bulle)
        self.assertIn("Synchro à refaire", hors_bulle)
        self.assertTrue(tresorerie.pour_accueil(self.jour)["titulaires"][0]["comptes"][0]["synchro_expiree"])

    def test_masque_sans_droit_loyers(self):
        self.assertFalse(accueil._visible_pour("tresorerie", {"compta": "lecture"}))
        self.assertTrue(accueil._visible_pour("tresorerie", {"loyers": "lecture"}))

    def test_donnees_au_choix(self):
        u = User.objects.get(username="admin")
        reglages = accueil.reglages_d_origine()
        for b in reglages["blocs"]:
            if b["code"] == "tresorerie":
                b["donnees"] = ["lignes"]
        accueil.enregistrer(u, reglages)
        html = self.accueil()
        self.assertIn("Relevés à jour", html)
        self.assertNotIn("treso-tuile neutre", html)
        self.assertIn('class="treso-haut n2"', html)  # Relevés + Compta

    def test_toujours_en_haut(self):
        """Où que le bloc soit rangé, la trésorerie va sous le bandeau, avant « À faire »."""
        u = User.objects.get(username="admin")
        reglages = accueil.reglages_d_origine()
        reglages["blocs"].sort(key=lambda b: b["code"] == "tresorerie")  # rangée tout en bas
        accueil.enregistrer(u, reglages)
        dispo = accueil.disposition(u, {"loyers": "modification", "outils": "modification"})
        self.assertEqual(dispo["haut"], ["tresorerie"])
        ranges = [c for sec in dispo["sections"] for v in sec.values() for c in (v if isinstance(v, list) else [v])]
        self.assertNotIn("tresorerie", ranges)
        html = self.accueil()
        self.assertLess(html.index('class="treso-haut'), html.index('class="module a-faire'))
        reglages["blocs"][-1]["visible"] = False
        accueil.enregistrer(u, reglages)
        html = self.accueil()
        self.assertIn('class="treso-haut n1"', html)  # reste le bouton Compta
        self.assertNotIn("Relevés à jour", html)


class OrdreAccueilTests(Base):
    def test_ordre_d_origine(self):
        blocs = accueil.reglages_d_origine()["blocs"]
        self.assertEqual([b["code"] for b in blocs][:5], ["chiffres", "actions", "a_faire", "compta", "tresorerie"])
        self.assertEqual([b["place"] for b in blocs][:5], ["largeur", "largeur", "gauche", "gauche", "droite"])

    def test_reglages_enregistres_ranges(self):
        anciens = [{"code": "chiffres", "visible": True, "place": "largeur"}, {"code": "compta", "visible": True, "place": "gauche"},
                   {"code": "a_faire", "visible": True, "place": "gauche"}, {"code": "actions", "visible": True, "place": "droite",
                                                                             "donnees": ["encaisser"], "libelles": {"encaisser": "Encaisser"}},
                   {"code": "notes", "visible": False, "place": "droite"}]
        blocs = migration.ranger(anciens)
        self.assertEqual([b["code"] for b in blocs], ["chiffres", "actions", "compta", "tresorerie", "a_faire", "notes"])
        actions = blocs[1]
        self.assertEqual((actions["place"], actions["donnees"], actions["libelles"]), ("largeur", ["encaisser"], {"encaisser": "Encaisser"}))
        self.assertFalse(blocs[-1]["visible"])  # choix gardés
        self.assertEqual(migration.ranger(blocs), blocs)  # rien ne bouge la 2e fois


class BandeauEnPremierTelephoneTests(Base):
    def test_boutons_sous_le_bandeau_aussi_sur_telephone(self):
        """Demande du 27/12/2026 : sur téléphone, le bandeau bleu passe avant Relevés / Trésorerie / Compta et le détail compta."""
        from pathlib import Path
        css = (Path(__file__).parent / "static/patrimoine/theme.css").read_text()
        self.assertNotRegex(css, r"accueil > \.treso-haut \{ order:")
        self.assertNotRegex(css, r"accueil > \.compta-detail \{ order:")
        html = self.client.get("/admin/").content.decode()
        self.assertLess(html.index('class="bandeau-accueil'), html.index('class="treso-haut'))
