"""Site public : page d'accueil de Kozilou, blog, plan du site pour Google. Pages ouvertes à tous, sans compte."""
import markdown
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.safestring import mark_safe

from . import guide
from .models import Article, DemandeGuide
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


def guide_investisseur(request):
    """Page publique du petit guide de l'investisseur débutant : le PDF est offert contre un e-mail."""
    form = guide.FormulaireGuide(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not form.est_un_robot():
            demande = guide.enregistrer(DemandeGuide, form.cleaned_data)
            request.session[guide.CLE_SESSION] = demande.email
            request.session["guide_debutant_prenom"] = demande.prenom
        return redirect("guide_investisseur_merci")
    return render(request, "blog/guide_investisseur.html", {"form": form})


def guide_investisseur_merci(request):
    if not request.session.get(guide.CLE_SESSION):
        return redirect("guide_investisseur")
    return render(request, "blog/guide_investisseur_merci.html", {"prenom": request.session.get("guide_debutant_prenom", "")})


def guide_investisseur_pdf(request):
    """Le PDF, seulement pour un navigateur qui a laissé son e-mail."""
    if not request.session.get(guide.CLE_SESSION):
        return redirect("guide_investisseur")
    reponse = HttpResponse(guide.pdf(), content_type="application/pdf")
    reponse["Content-Disposition"] = f'attachment; filename="{guide.NOM_FICHIER}"'
    reponse["X-Robots-Tag"] = "noindex"
    return reponse


def sitemap(request):
    base = request.build_absolute_uri("/").rstrip("/")
    lignes = [(base + "/", None), (base + reverse("blog:liste"), None), (base + reverse("guide_investisseur"), None)]
    lignes += [(base + a.get_absolute_url(), a.mis_a_jour.date().isoformat()) for a in Article.en_ligne()]
    xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for url, modif in lignes:
        xml.append(f"<url><loc>{url}</loc>" + (f"<lastmod>{modif}</lastmod>" if modif else "") + "</url>")
    xml.append("</urlset>")
    return HttpResponse("\n".join(xml), content_type="application/xml")


def robots(request):
    plan = request.build_absolute_uri(reverse("sitemap"))
    texte = "User-agent: *\nDisallow: /admin/\nDisallow: /prive/\nDisallow: /candidature/\nDisallow: /guide-investisseur-debutant/merci/\nDisallow: /guide-investisseur-debutant/telecharger/\nAllow: /\n\nSitemap: " + plan + "\n"
    return HttpResponse(texte, content_type="text/plain")
