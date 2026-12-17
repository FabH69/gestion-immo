import datetime
import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from django.core.management import call_command

from .importation import DOSSIER, lire
from .models import Article
from .seo import questions_frequentes


def article(**kw):
    valeurs = {"titre": "Remplir la 2072", "chapeau": "Un exemple avec deux associés.", "contenu": "## Étape 1\n\nTexte **gras**.\n\n| a | b |\n|---|---|\n| 1 | 2 |",
               "publie": True, "theme": "sci"}
    valeurs.update(kw)
    return Article.objects.create(**valeurs)


class SitePublicTests(TestCase):
    def setUp(self):
        Article.objects.all().delete()  # la migration 0003 a importé les vrais articles : on part d'un blog vide

    def test_accueil_public_sans_compte(self):
        article()
        article(titre="Brouillon caché", publie=False)
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Vos locations, gérées <em>tranquillement.</em>")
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
        self.assertContains(r, "<h2 id=")  # intertitre de l'article
        self.assertContains(r, "<strong>gras</strong>", html=True)
        self.assertContains(r, "<table>")
        self.assertContains(r, '"@type": "Article"')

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


FAQ = """Intro.

## Comment ça marche ?

Texte.

## Questions fréquentes

### Faut-il une 2044 ?

Pas toujours : voir la [case 4BA](/blog/x/).

### Quelle date limite ?

Le **5 mai**.

## Sources

- un lien
"""


class ReferencementTests(TestCase):
    def setUp(self):
        Article.objects.all().delete()

    def test_titre_et_description_seo(self):
        a = article(titre="Un titre long pour la page", titre_seo="Titre court pour Google",
                    meta_description="Description pour Google.")
        r = self.client.get(a.get_absolute_url())
        self.assertContains(r, "<title>Titre court pour Google | Kozilou</title>", html=True)
        self.assertContains(r, '<meta name="description" content="Description pour Google.">', html=True)
        self.assertContains(r, '<meta property="og:image" content="http://testserver/static/blog/partage.png">', html=True)
        self.assertContains(r, "<h1>Un titre long pour la page</h1>", html=True)
        # sans champs SEO : titre et résumé repris
        b = article(titre="Remplir la 2044")
        r = self.client.get(b.get_absolute_url())
        self.assertContains(r, "<title>Remplir la 2044 | Kozilou</title>", html=True)
        self.assertContains(r, '<meta name="description" content="Un exemple avec deux associés.">', html=True)

    def test_faq_pour_google(self):
        self.assertEqual(questions_frequentes(FAQ), [("Faut-il une 2044 ?", "Pas toujours : voir la case 4BA."),
                                                     ("Quelle date limite ?", "Le 5 mai.")])
        self.assertEqual(questions_frequentes("## Autre\n\n### Question ?\n\nRéponse."), [])
        r = self.client.get(article(contenu=FAQ).get_absolute_url())
        self.assertContains(r, '"@type": "FAQPage"')
        self.assertContains(r, '"name": "Quelle date limite ?"')
        self.assertContains(r, "Découvrir Kozilou")

    def test_import_des_fichiers(self):
        call_command("importer_articles", stdout=open("/dev/null", "w"))
        fichiers = sorted(DOSSIER.glob("*.md"))
        self.assertEqual(Article.objects.filter(publie=True).count(), len(fichiers))
        slug, valeurs = lire(fichiers[0])
        a = Article.objects.get(slug=slug)
        self.assertEqual(a.titre, valeurs["titre"])
        self.assertTrue(a.titre_seo and a.meta_description)
        # une retouche dans l'administration n'est pas écrasée sans --forcer
        a.titre = "Retouché"
        a.save()
        call_command("importer_articles", stdout=open("/dev/null", "w"))
        self.assertEqual(Article.objects.get(slug=slug).titre, "Retouché")
        call_command("importer_articles", "--forcer", stdout=open("/dev/null", "w"))
        self.assertEqual(Article.objects.get(slug=slug).titre, valeurs["titre"])

    def test_articles_fournis_complets(self):
        """Chaque fichier : en-tête complet, titre Google < 61 caractères, liens internes vers des articles existants."""
        slugs = {p.stem for p in DOSSIER.glob("*.md")}
        themes = dict(Article.THEMES)
        for chemin in DOSSIER.glob("*.md"):
            slug, v = lire(chemin)
            with self.subTest(slug):
                self.assertLessEqual(len(v["titre_seo"]), 60)
                self.assertLessEqual(len(v["meta_description"]), 170)
                self.assertLessEqual(len(v["chapeau"]), 300)
                self.assertIn(v["theme"], themes)
                self.assertTrue(questions_frequentes(v["contenu"]))
                self.assertIn("## Sources", v["contenu"])
                for lien in re.findall(r"\]\(/blog/([^/)]+)/\)", v["contenu"]):
                    self.assertIn(lien, slugs)
