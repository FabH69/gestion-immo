"""Site public : page d'accueil de Kozilou, blog, plan du site pour Google. Pages ouvertes à tous, sans compte."""
import markdown
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.safestring import mark_safe

from .models import Article
from .seo import json_ld


def _peut_voir_brouillons(request):
    return request.user.is_authenticated and request.user.is_staff


def accueil(request):
    return render(request, "blog/accueil.html", {"articles": Article.en_ligne()[:6]})


def liste(request):
    articles = Article.en_ligne()
    themes = dict(Article.THEMES)
    theme = request.GET.get("theme")
    if theme in themes:
        articles = articles.filter(theme=theme)
    else:
        theme = None
    return render(request, "blog/liste.html", {"articles": articles, "themes": Article.THEMES, "theme": theme,
                                                "theme_libelle": themes.get(theme)})


def article(request, slug):
    a = get_object_or_404(Article, slug=slug)
    en_ligne = Article.en_ligne().filter(pk=a.pk).exists()
    if not en_ligne and not _peut_voir_brouillons(request):
        raise Http404
    html = markdown.markdown(a.contenu, extensions=["tables", "sane_lists", "toc"])
    autres = Article.en_ligne().exclude(pk=a.pk)
    similaires = list(autres.filter(theme=a.theme)[:3])
    if len(similaires) < 3:
        similaires += list(autres.exclude(theme=a.theme)[: 3 - len(similaires)])
    url = request.build_absolute_uri(a.get_absolute_url())
    image = request.build_absolute_uri(a.image_partage.url if a.image_partage else static("blog/partage.png"))
    return render(request, "blog/article.html", {"article": a, "contenu": mark_safe(html), "similaires": similaires,
                                                  "brouillon": not en_ligne, "image_partage": image,
                                                  "donnees_structurees": [mark_safe(j) for j in json_ld(a, url, image)]})


def sitemap(request):
    base = request.build_absolute_uri("/").rstrip("/")
    lignes = [(base + "/", None), (base + reverse("blog:liste"), None)]
    lignes += [(base + a.get_absolute_url(), a.mis_a_jour.date().isoformat()) for a in Article.en_ligne()]
    xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for url, modif in lignes:
        xml.append(f"<url><loc>{url}</loc>" + (f"<lastmod>{modif}</lastmod>" if modif else "") + "</url>")
    xml.append("</urlset>")
    return HttpResponse("\n".join(xml), content_type="application/xml")


def robots(request):
    plan = request.build_absolute_uri(reverse("sitemap"))
    texte = "User-agent: *\nDisallow: /admin/\nDisallow: /prive/\nDisallow: /candidature/\nAllow: /\n\nSitemap: " + plan + "\n"
    return HttpResponse(texte, content_type="text/plain")
