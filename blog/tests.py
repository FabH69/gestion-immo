import datetime
import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from django.core.management import call_command

from .importation import DOSSIER, lire
from .models import Article, DemandeGuide, MessageContact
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
        self.assertContains(r, "Du bail à la déclaration, <em>tout est au même endroit.</em>")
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

    def test_admin_liste_filtres_theme_en_boutons(self):
        self.client.force_login(User.objects.create_superuser("fab", "f@example.com", "x"))
        demain = timezone.localdate() + datetime.timedelta(days=1)
        article(titre="Article SCI")
        article(titre="Article baux", theme="baux", date_publication=demain)
        article(titre="Brouillon fiscal", theme="fiscalite", publie=False)
        r = self.client.get("/admin/blog/article/")
        html = r.content.decode()
        barre = html.split('class="barre-liste', 1)[1].split("</div>\n</div>", 1)[0]
        for libelle in ("Investir", "Fiscalité", "Baux", "Courte durée", "Actualité"):
            self.assertIn(f'class="chip">{libelle}</a>', barre)  # un bouton par thème, pas une liste déroulante
        self.assertNotIn("<select", barre)
        self.assertContains(r, f"Programmé le {demain:%d/%m}")
        self.assertContains(r, "Aperçu du brouillon")
        r = self.client.get("/admin/blog/article/?theme__exact=baux")
        self.assertContains(r, "Article baux")
        self.assertNotContains(r, "Article SCI")
        self.assertContains(r, 'class="chip actif">Baux</a>')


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
        brouillons = [f for f in fichiers if "\nbrouillon: oui\n" in f.read_text(encoding="utf-8")]
        self.assertEqual(Article.objects.filter(publie=True).count(), len(fichiers) - len(brouillons))
        for f in brouillons:
            self.assertFalse(Article.objects.get(slug=f.stem).publie)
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
                    # publication échelonnée : on ne renvoie à un article à venir que s'il sera déjà en ligne (sinon page 404)
                    cible = lire(DOSSIER / f"{lien}.md")[1]
                    if cible["date_publication"] > timezone.localdate():
                        self.assertLessEqual(cible["date_publication"], v["date_publication"], f"{slug} → {lien}")
                    if not v.get("brouillon"):
                        self.assertFalse(cible.get("brouillon"), f"{slug} renvoie au brouillon {lien}")


class ParcoursInvestirTests(TestCase):
    """Les 3 articles du parcours « Investir » (débutant) : importés par la migration, liés entre eux, avec FAQ."""
    SLUGS = ["avant-d-investir-objectifs-et-profil", "questions-avant-visite-investissement-locatif",
             "acheter-en-copropriete-pv-ag-reglement"]

    def test_articles_en_ligne_et_theme(self):
        for slug in self.SLUGS:
            a = Article.objects.get(slug=slug)
            self.assertEqual(a.theme, "investir")
            self.assertTrue(a.publie and a.titre_seo and a.meta_description and a.mot_cle)
            self.assertLessEqual(len(a.titre_seo), 70)
            self.assertLessEqual(len(a.meta_description), 170)
            r = self.client.get(a.get_absolute_url())
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, '"@type": "FAQPage"')
            self.assertGreaterEqual(len(questions_frequentes(a.contenu)), 3)
        r = self.client.get("/blog/?theme=investir")
        for slug in self.SLUGS:
            self.assertContains(r, f"/blog/{slug}/")

    def test_liens_internes_valides(self):
        slugs = {p.stem for p in DOSSIER.glob("*.md")}
        for slug in self.SLUGS:
            contenu = Article.objects.get(slug=slug).contenu
            for cible in re.findall(r"\]\((/blog/[^)]+)\)", contenu):
                self.assertIn(cible.strip("/").split("/")[-1], slugs, f"{slug} : lien cassé {cible}")
            for cible in re.findall(r"\]\((/simulateurs/[^)]+)\)", contenu):
                self.assertNotEqual(self.client.get(cible).status_code, 404, f"{slug} : lien cassé {cible}")


class PublicationEchelonneeTests(TestCase):
    """Les articles datés dans le futur ou marqués « brouillon: oui » sont importés mais restent invisibles du public."""

    def test_articles_a_venir_invisibles(self):
        aujourd_hui = timezone.localdate()
        plan = self.client.get("/sitemap.xml").content.decode()
        for chemin in DOSSIER.glob("*.md"):
            slug, v = lire(chemin)
            a = Article.objects.get(slug=slug)
            self.assertEqual(a.publie, not v.get("brouillon"), slug)
            if v.get("brouillon") or v["date_publication"] > aujourd_hui:
                with self.subTest(slug):
                    self.assertEqual(self.client.get(a.get_absolute_url()).status_code, 404)
                    self.assertNotIn(f"/blog/{slug}/", plan)
                    self.assertNotContains(self.client.get("/blog/"), f"/blog/{slug}/")


class GuideInvestisseurTests(TestCase):
    """Le petit guide de l'investisseur débutant : PDF offert contre un e-mail."""
    URL = "/guide-investisseur-debutant/"

    def test_page_publique_et_formulaire(self):
        r = self.client.get(self.URL)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "par où commencer")
        self.assertContains(r, 'name="email"')
        self.assertNotContains(r, 'name="accepte_nouvelles" checked')  # consentement jamais coché d'avance

    def test_pdf_inaccessible_sans_email(self):
        self.assertRedirects(self.client.get(self.URL + "telecharger/"), self.URL)
        self.assertRedirects(self.client.get(self.URL + "merci/"), self.URL)

    def test_email_invalide(self):
        r = self.client.post(self.URL, {"email": "pas-un-mail"})
        self.assertContains(r, "ne semble pas valide")
        self.assertFalse(DemandeGuide.objects.exists())

    def test_parcours_complet(self):
        r = self.client.post(self.URL, {"prenom": "Léa", "email": "Lea@Exemple.fr"})
        self.assertRedirects(r, self.URL + "merci/")
        d = DemandeGuide.objects.get()
        self.assertEqual((d.email, d.prenom, d.accepte_nouvelles), ("lea@exemple.fr", "Léa", False))
        self.assertContains(self.client.get(self.URL + "merci/"), "Merci Léa")
        pdf = self.client.get(self.URL + "telecharger/")
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertIn("attachment", pdf["Content-Disposition"])
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        # même e-mail redemandé : pas de doublon, l'accord donné une fois n'est jamais retiré
        self.client.post(self.URL, {"email": "lea@exemple.fr", "accepte_nouvelles": "on"})
        self.client.post(self.URL, {"email": "lea@exemple.fr"})
        d = DemandeGuide.objects.get()
        self.assertEqual((d.nombre, d.accepte_nouvelles, d.prenom), (3, True, "Léa"))

    def test_robot_ignore(self):
        self.client.post(self.URL, {"email": "robot@exemple.fr", "site_web": "http://spam"})
        self.assertFalse(DemandeGuide.objects.exists())
        self.assertRedirects(self.client.get(self.URL + "telecharger/"), self.URL)

    def test_liens_vers_le_guide(self):
        self.assertContains(self.client.get("/"), self.URL)
        self.assertContains(self.client.get("/blog/avant-d-investir-objectifs-et-profil/"), self.URL)
        self.assertContains(self.client.get("/sitemap.xml"), "/guide-investisseur-debutant/</loc>")
        self.assertContains(self.client.get("/robots.txt"), "Disallow: /guide-investisseur-debutant/telecharger/")

    def test_export_csv_admin(self):
        self.client.post(self.URL, {"prenom": "Léa", "email": "lea@exemple.fr", "accepte_nouvelles": "on"})
        self.client.force_login(User.objects.create_superuser("fab", "f@example.com", "x"))
        self.assertContains(self.client.get("/admin/blog/demandeguide/"), "lea@exemple.fr")
        r = self.client.post("/admin/blog/demandeguide/", {"action": "exporter_csv",
                                                             "_selected_action": [DemandeGuide.objects.get().pk]})
        self.assertIn("lea@exemple.fr;Léa;oui", r.content.decode("utf-8-sig"))


class PagesLegalesTests(TestCase):
    def test_pages_publiques_et_liens(self):
        for url, texte in (("/mentions-legales/", "Directeur de la publication"), ("/confidentialite/", "Vos droits")):
            r = self.client.get(url)
            self.assertContains(r, texte)
            self.assertContains(r, "OVH SAS")
            self.assertContains(r, "contact@kozilou.fr")
            self.assertContains(r, "à compléter")  # identité de l'éditeur pas encore choisie
            self.assertNotContains(r, "Visible seulement par les administrateurs")
        accueil = self.client.get("/")
        self.assertContains(accueil, 'href="/mentions-legales/"')
        self.assertContains(accueil, 'href="/confidentialite/"')
        self.assertContains(self.client.get("/guide-investisseur-debutant/"), 'href="/confidentialite/"')
        self.assertContains(self.client.get("/sitemap.xml"), "/confidentialite/</loc>")

    def test_page_a_propos(self):
        r = self.client.get("/a-propos/")
        self.assertContains(r, "L'histoire de Kozilou")
        self.assertContains(r, "2072 sous Excel")
        self.assertContains(r, '"@type": "AboutPage"')
        self.assertContains(self.client.get("/"), 'href="/a-propos/"')
        self.assertContains(self.client.get("/sitemap.xml"), "/a-propos/</loc>")

    def test_bandeau_admin_si_editeur_vide(self):
        self.client.force_login(User.objects.create_superuser("fab", "f@example.com", "x"))
        self.assertContains(self.client.get("/mentions-legales/"), "Visible seulement par les administrateurs")

    def test_editeur_renseigne(self):
        editeur = {"nom": "Kozilou SAS", "statut": "SAS", "immatriculation": "RCS Lyon 123", "adresse": "1 rue A, Lyon",
                   "telephone": "", "directeur_publication": "", "email": "contact@kozilou.fr"}
        with self.settings(SITE_EDITEUR=editeur):
            r = self.client.get("/mentions-legales/")
            self.assertContains(r, "Kozilou SAS")
            self.assertNotContains(r, "à compléter")

    def test_purge_apres_3_ans(self):
        self.client.post("/guide-investisseur-debutant/", {"email": "ancien@exemple.fr"})
        DemandeGuide.objects.update(derniere_demande=timezone.now() - datetime.timedelta(days=4 * 365))
        self.client.post("/guide-investisseur-debutant/", {"email": "nouveau@exemple.fr"})
        self.assertEqual(list(DemandeGuide.objects.values_list("email", flat=True)), ["nouveau@exemple.fr"])


class ContactTests(TestCase):
    """Page publique Contact : le message est enregistré et envoyé à contact@kozilou.fr, réponse au visiteur."""
    URL = "/contact/"

    def setUp(self):
        from patrimoine.models import ParametresMail
        ParametresMail.objects.update_or_create(pk=1, defaults={"adresse": "fab@gmail.com", "mot_de_passe": "x"})

    def envoyer(self, **donnees):
        base = {"categorie": "renseignements", "nom": "Léa Martin", "email": "lea@exemple.fr", "message": "Bonjour, une question sur la 2072."}
        base.update(donnees)
        with self.settings(ENVOI_MAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            return self.client.post(self.URL, base)

    def test_page_et_liens(self):
        r = self.client.get(self.URL)
        self.assertContains(r, 'name="message"')
        self.assertContains(r, "contact@kozilou.fr")
        accueil = self.client.get("/")
        self.assertContains(accueil, 'href="/contact/"', count=2)  # en haut et en bas
        self.assertContains(self.client.get("/sitemap.xml"), "/contact/</loc>")
        self.assertContains(self.client.get("/robots.txt"), "Disallow: /contact/merci/")
        self.assertContains(self.client.get("/confidentialite/"), "formulaire de contact")

    def test_message_envoye(self):
        from django.core import mail
        r = self.envoyer()
        self.assertRedirects(r, self.URL + "merci/")
        m = MessageContact.objects.get()
        self.assertEqual((m.nom, m.email, m.mail_envoye), ("Léa Martin", "lea@exemple.fr", True))
        self.assertEqual(len(mail.outbox), 1)
        envoi = mail.outbox[0]
        self.assertEqual(envoi.to, ["contact@kozilou.fr"])
        self.assertEqual(envoi.reply_to, ["lea@exemple.fr"])
        self.assertEqual(envoi.subject, "Contact Kozilou : Renseignements, Léa Martin")
        self.assertTrue(envoi.from_email.startswith("Contact Kozilou <"))
        self.assertIn("Demande : Je souhaite des renseignements sur Kozilou", envoi.body)
        self.assertEqual(m.categorie, "renseignements")
        self.assertIn("une question sur la 2072", envoi.body)
        self.assertContains(self.client.get(self.URL + "merci/"), "Merci Léa")

    def test_champs_obligatoires(self):
        r = self.envoyer(categorie="", nom="", email="pas-un-mail", message="")
        self.assertContains(r, "Choisissez l&#x27;objet de votre demande")
        self.assertContains(r, "Indiquez votre nom")
        self.assertContains(r, "ne semble pas valide")
        self.assertContains(r, "Écrivez votre message")
        self.assertFalse(MessageContact.objects.exists())

    def test_robot_et_abus_ignores(self):
        self.envoyer(site_web="http://spam")
        self.assertFalse(MessageContact.objects.exists())
        for _ in range(8):
            self.envoyer()
        self.assertEqual(MessageContact.objects.count(), 5)

    def test_objet_selon_categorie(self):
        from django.core import mail
        self.envoyer(categorie="probleme", nom="Paul")
        self.assertEqual(mail.outbox[-1].subject, "Contact Kozilou : Problème sur le site, Paul")
        self.envoyer(categorie="inconnue")
        self.assertEqual(len(mail.outbox), 1)  # choix hors liste refusé

    def test_merci_sans_message(self):
        self.assertRedirects(self.client.get(self.URL + "merci/"), self.URL)

    def test_garde_le_message_si_le_mail_echoue(self):
        from patrimoine.models import ParametresMail
        ParametresMail.objects.all().delete()  # pas de réglage mail : rien ne part
        self.envoyer()
        self.assertFalse(MessageContact.objects.get().mail_envoye)

    def test_admin(self):
        self.envoyer()
        self.client.force_login(User.objects.create_superuser("fab", "f@example.com", "x"))
        self.assertContains(self.client.get("/admin/blog/messagecontact/"), "lea@exemple.fr")
        self.assertContains(self.client.get(f"/admin/blog/messagecontact/{MessageContact.objects.get().pk}/change/"),
                            "mailto:lea@exemple.fr")
