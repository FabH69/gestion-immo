"""Articles du blog public (kozilou.fr/blog/) : écrits dans l'administration, en Markdown."""
import math
import re

from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify


class Article(models.Model):
    THEMES = [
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
    def minutes_de_lecture(self):
        mots = len(re.findall(r"\w+", self.contenu))
        return max(1, math.ceil(mots / 220))

    @classmethod
    def en_ligne(cls):
        return cls.objects.filter(publie=True, date_publication__lte=timezone.localdate())
