"""Dossier comptable en cours : après avoir ouvert un dossier, les pages de comptabilité hors dossier (contrôle du solde,
déclarations…) proposent de revenir à ce dossier au lieu de renvoyer à Mes dossiers."""
from .test_banque import Base


class DossierEnCoursTests(Base):
    def setUp(self):
        super().setUp()
        from . import dossiers

        self.d = next(d for d in dossiers.tous() if d["proprietaire"] == self.proprio)

    def test_sans_dossier_ouvert_rien_ne_change(self):
        r = self.client.get("/comptabilite/declarations/")
        self.assertContains(r, ">Ma comptabilité</a> › Déclarations")

    def test_controle_du_solde_revient_au_dossier(self):
        self.client.get(f"/comptabilite/dossier/{self.d['code']}/?annee=2026")
        page = self.client.get(f"/comptabilite/compte/{self.compte.pk}/2026/").content.decode()
        url = f"/comptabilite/dossier/{self.d['code']}/?annee=2026"
        self.assertIn(f'› <a href="{url}" title="Revenir au dossier sur lequel vous travaillez">{self.d["titre"]}</a> › Contrôle du solde', page)
        self.assertIn(f'<a href="{url}">← {self.d["titre"]}</a>', page)

    def test_onglet_du_dossier_et_filtre_dossier_retiennent_aussi(self):
        self.client.get(f"/comptabilite/dossier/{self.d['code']}/cloture/")
        self.assertContains(self.client.get("/comptabilite/declarations/"), f">{self.d['titre']}</a> › Déclarations")
        self.client.get("/comptabilite/")  # Mes dossiers : oublie le dossier
        self.assertContains(self.client.get("/comptabilite/declarations/"), ">Ma comptabilité</a> › Déclarations")
        self.client.get(f"/admin/patrimoine/piececomptable/?dossier={self.d['code']}")
        self.assertContains(self.client.get("/comptabilite/declarations/"), f">{self.d['titre']}</a> › Déclarations")

    def test_pas_de_doublon_dans_la_page_du_dossier(self):
        self.client.get(f"/comptabilite/dossier/{self.d['code']}/")
        page = self.client.get(f"/admin/patrimoine/piececomptable/?dossier={self.d['code']}").content.decode()
        fil = page[page.index('class="breadcrumbs"'):]
        fil = fil[:fil.index("</div>")]
        self.assertEqual(fil.count(self.d["titre"]), 1)

    def test_code_inconnu_ignore(self):
        self.client.get("/admin/patrimoine/piececomptable/?dossier=n-importe-quoi")
        self.assertNotIn("dossier_en_cours", self.client.session)
