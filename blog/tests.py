import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from .models import Article


def article(**kw):
    valeurs = {"titre": "Remplir la 2072", "chapeau": "Un exemple avec deux associés.", "contenu": "## Étape 1\n\nTexte **gras**.\n\n| a | b |\n|---|---|\n| 1 | 2 |",
               "publie": True, "theme": "sci"}
    valeurs.update(kw)
    return Article.objects.create(**valeurs)


class SitePublicTests(TestCase):
    def test_accueil_public_sans_compte(self):
        article()
        article(titre="Brouillon caché", publie=False)
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Vos locations, gérées tranquillement.")
        self.assertContains(r, "Remplir la 2072")
        self.assertNotContains(r, "Brouillon caché")
        self.assertContains(r, 'href="/admin/login/"')

    def test_accueil_sans_article(self):
        self.assertContains(self.client.get("/"), "Les premiers articles arrivent bientôt.")

    def test_appli_reste_privee(self):
        r = self.client.get("/admin/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login/", r["Location"])

    def test_connecte_voit_mon_espace(self):
        u = User.objects.create_superuser("fab", "f@example.com", "x")
        self.client.force_login(u)
        self.assertContains(self.client.get("/"), "Mon espace")

    def test_article_markdown_et_slug(self):
        a = article()
        self.assertEqual(a.slug, "remplir-la-2072")
        self.assertEqual(article().slug, "remplir-la-2072-2")
        r = self.client.get("/blog/remplir-la-2072/")
        self.assertContains(r, "<h2", count=2)  # intertitre de l'article + « À lire aussi »
        self.assertContains(r, "<strong>gras</strong>", html=True)
        self.assertContains(r, "<table>")
        self.assertContains(r, '"@type":"Article"')

    def test_brouillon_et_date_future_invisibles(self):
        article(titre="Brouillon", publie=False)
        article(titre="Demain", date_publication=timezone.localdate() + datetime.timedelta(days=1))
        self.assertEqual(self.client.get("/blog/brouillon/").status_code, 404)
        self.assertEqual(self.client.get("/blog/demain/").status_code, 404)
        self.assertNotContains(self.client.get("/blog/"), "Demain")
        self.client.force_login(User.objects.create_superuser("fab", "f@example.com", "x"))
        r = self.client.get("/blog/brouillon/")
        self.assertContains(r, "Brouillon : seul un administrateur")
        self.assertContains(r, 'name="robots" content="noindex"')

    def test_filtre_theme(self):
        article(titre="Sur la SCI")
        article(titre="Sur les loyers", theme="loyers")
        r = self.client.get("/blog/?theme=loyers")
        self.assertContains(r, "Sur les loyers")
        self.assertNotContains(r, "Sur la SCI")

    def test_sitemap_et_robots(self):
        article()
        article(titre="Brouillon", publie=False)
        r = self.client.get("/sitemap.xml")
        self.assertContains(r, "<loc>http://testserver/blog/remplir-la-2072/</loc>")
        self.assertNotContains(r, "brouillon")
        r = self.client.get("/robots.txt")
        self.assertContains(r, "Disallow: /admin/")
        self.assertContains(r, "Sitemap: http://testserver/sitemap.xml")

    def test_admin_articles(self):
        self.client.force_login(User.objects.create_superuser("fab", "f@example.com", "x"))
        self.assertEqual(self.client.get("/admin/blog/article/add/").status_code, 200)
        self.assertContains(self.client.get("/admin/"), "Articles du blog")
