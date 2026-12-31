"""Relevé de banque : tri des lignes par date (récentes ou anciennes d'abord) ou par montant (croissant ou
décroissant), demandé par Fabien le 2026-12-31. Données fictives."""
from datetime import date

from .test_banque import Base


class ReleveTriTests(Base):
    URL = "/loyers/releve-de-banque/"

    def setUp(self):
        super().setUp()
        self.ligne("CB AAA", "-54.90", date(2026, 11, 8))
        self.ligne("CB BBB", "-12.00", date(2026, 11, 9))
        self.ligne("VIR CCC", "300.00", date(2026, 11, 7))

    def ordre(self, tri=""):
        html = self.client.get(f"{self.URL}?compte={self.compte.pk}&onglet=toutes&an=toutes{tri}").content.decode()
        return sorted(("AAA", "BBB", "CCC"), key=lambda m: html.index(f"<b>CB {m}</b>" if m != "CCC" else "<b>VIR CCC</b>")), html

    def test_par_defaut_date_recentes_d_abord(self):
        ordre, html = self.ordre()
        self.assertEqual(ordre, ["BBB", "AAA", "CCC"])
        self.assertIn('<option value="" selected>Date : récentes d&#x27;abord</option>', html)
        self.assertEqual(html.count('<tr class="rl-jour">'), 3)

    def test_date_anciennes_d_abord(self):
        ordre, html = self.ordre("&tri=date_asc")
        self.assertEqual(ordre, ["CCC", "AAA", "BBB"])
        self.assertEqual(html.count('<tr class="rl-jour">'), 3)

    def test_montant_croissant_et_decroissant(self):
        ordre, html = self.ordre("&tri=montant_asc")
        self.assertEqual(ordre, ["AAA", "BBB", "CCC"])
        self.assertNotIn('<tr class="rl-jour">', html)  # plus de bandeau par jour : la date est sur chaque ligne
        self.assertIn("rl-ligne rl-sans-jour", html)
        ordre, _ = self.ordre("&tri=montant_desc")
        self.assertEqual(ordre, ["CCC", "BBB", "AAA"])

    def test_tri_garde_dans_les_compteurs_et_tri_inconnu_ignore(self):
        _, html = self.ordre("&tri=montant_asc")
        self.assertIn("&onglet=aucune&an=toutes&tri=montant_asc", html)
        ordre, _ = self.ordre("&tri=nimporte")
        self.assertEqual(ordre, ["BBB", "AAA", "CCC"])
