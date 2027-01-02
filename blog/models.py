"""Articles du blog public (kozilou.fr/blog/) : écrits dans l'administration, en Markdown."""
import math
import re

from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify


class Article(models.Model):
    THEMES = [
        ("investir", "Investir"),
        ("fiscalite", "Fiscalité"),
        ("sci", "SCI à l'IR"),
        ("loyers", "Loyers"),
        ("baux", "Baux"),
        ("courte_duree", "Courte durée"),
        ("actualite", "Actualité"),
    ]

    titre = models.CharField(max_length=200)
    slug = models.SlugField("Adresse (fin de l'URL)", max_length=200, unique=True, blank=True,
                            help_text="Fin de l'adresse de l'article : kozilou.fr/blog/<adresse>/. Laissez vide pour la créer depuis le titre.")
    theme = models.CharField("Thème", max_length=20, choices=THEMES, default="fiscalite")
    chapeau = models.TextField("Résumé", max_length=300,
                               help_text="Une ou deux phrases. Affiché sur les cartes de l'accueil et repris par Google sous le titre.")
    contenu = models.TextField(help_text="Texte de l'article en Markdown : ## pour un intertitre, **gras**, - pour une liste, "
                                         "| colonnes | pour un tableau, [texte](lien) pour un lien.")
    titre_seo = models.CharField("Titre pour Google", max_length=70, blank=True,
                                 help_text="Moins de 60 caractères, avec le mot-clé principal. Laissez vide pour reprendre le titre.")
    meta_description = models.CharField("Description pour Google", max_length=170, blank=True,
                                        help_text="Environ 155 caractères, affichés sous le titre dans Google. Laissez vide pour reprendre le résumé.")
    mot_cle = models.CharField("Mot-clé principal", max_length=100, blank=True,
                               help_text="L'expression que vous visez sur Google (pour mémoire, n'apparaît pas sur la page).")
    image_partage = models.ImageField("Image de partage", upload_to="blog/", blank=True,
                                      help_text="Image affichée quand l'article est partagé (Facebook, LinkedIn, WhatsApp), idéalement 1200 × 630. "
                                                "Laissez vide pour l'image Kozilou par défaut.")
    publie = models.BooleanField("Publié", default=False, help_text="Décoché : l'article reste un brouillon, invisible sur le site.")
    date_publication = models.DateField("Date de publication", default=timezone.localdate)
    mis_a_jour = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date_publication", "-id"]
        verbose_name = "article du blog"
        verbose_name_plural = "articles du blog"

    def __str__(self):
        return self.titre

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.titre)[:180] or "article"
            slug, n = base, 2
            while Article.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug, n = f"{base}-{n}", n + 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("blog:article", args=[self.slug])

    @property
    def balise_title(self):
        """Titre de l'onglet et de Google : le titre SEO (ou le titre), suivi de « | Kozilou » s'il reste de la place."""
        base = self.titre_seo or self.titre
        return f"{base} | Kozilou" if len(base) <= 50 else base

    @property
    def description_seo(self):
        return self.meta_description or self.chapeau

    @property
    def minutes_de_lecture(self):
        mots = len(re.findall(r"\w+", self.contenu))
        return max(1, math.ceil(mots / 220))

    @classmethod
    def en_ligne(cls):
        return cls.objects.filter(publie=True, date_publication__lte=timezone.localdate())


class DemandeGuide(models.Model):
    """Une personne qui a laissé son e-mail pour télécharger le petit guide de l'investisseur débutant (kozilou.fr/guide-investisseur-debutant/)."""
    email = models.EmailField("E-mail", unique=True)
    prenom = models.CharField("Prénom", max_length=80, blank=True)
    accepte_nouvelles = models.BooleanField("Accepte de recevoir des nouvelles de Kozilou", default=False,
                                            help_text="Case cochée par la personne elle-même (jamais cochée par défaut).")
    cree_le = models.DateTimeField("Première demande", auto_now_add=True)
    derniere_demande = models.DateTimeField("Dernière demande", auto_now=True)
    nombre = models.PositiveIntegerField("Nombre de demandes", default=1)

    class Meta:
        ordering = ["-cree_le"]
        verbose_name = "demande du guide débutant"
        verbose_name_plural = "demandes du guide débutant"

    def __str__(self):
        return self.email


class MessageContact(models.Model):
    """Un message laissé par un visiteur sur kozilou.fr/contact/. Gardé ici même si le mail de prévenance ne part pas."""
    CATEGORIES = [
        ("renseignements", "Je souhaite des renseignements sur Kozilou"),
        ("essai", "Je voudrais essayer Kozilou ou être prévenu de l'ouverture"),
        ("contenu", "J'ai une question sur un article, un guide ou un simulateur"),
        ("probleme", "Je signale un problème sur le site"),
        ("autre", "Autre demande"),
    ]
    # Mot court repris dans l'objet du mail, pour trier d'un coup d'œil.
    OBJETS = {"renseignements": "Renseignements", "essai": "Essai / ouverture", "contenu": "Question sur un contenu",
              "probleme": "Problème sur le site", "autre": "Autre demande"}
    categorie = models.CharField("Votre demande concerne", max_length=20, choices=CATEGORIES, default="autre")
    nom = models.CharField("Nom", max_length=120)
    email = models.EmailField("E-mail")
    message = models.TextField("Message")
    cree_le = models.DateTimeField("Reçu le", auto_now_add=True)
    mail_envoye = models.BooleanField("Mail envoyé à l'adresse de contact", default=False)
    traite = models.BooleanField("Traité", default=False, help_text="À cocher une fois la réponse faite.")

    class Meta:
        ordering = ["-cree_le"]
        verbose_name = "message du formulaire de contact"
        verbose_name_plural = "messages du formulaire de contact"

    def __str__(self):
        return f"{self.nom} <{self.email}>"
