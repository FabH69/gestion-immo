"""Données structurées pour Google (schema.org) : Article et, si l'article a une rubrique « Questions fréquentes », FAQPage."""
import json
import re

import markdown
from django.utils.html import strip_tags

TITRE_FAQ = re.compile(r"^##\s+Questions fréquentes\s*$", re.M | re.I)


def _texte(md):
    """Markdown → texte simple (liens et gras retirés)."""
    return re.sub(r"\s+", " ", strip_tags(markdown.markdown(md))).strip()


def questions_frequentes(contenu):
    """Liste de (question, réponse) lue sous l'intertitre « ## Questions fréquentes » : chaque ### est une question."""
    debut = TITRE_FAQ.search(contenu)
    if not debut:
        return []
    section = contenu[debut.end():]
    fin = re.search(r"^##\s", section, re.M)
    if fin:
        section = section[:fin.start()]
    faq = []
    for bloc in re.split(r"^###\s+", section, flags=re.M)[1:]:
        question, _, reponse = bloc.partition("\n")
        question, reponse = question.strip(), _texte(reponse)
        if question and reponse:
            faq.append((question, reponse))
    return faq


def json_ld(article, url, image_url):
    donnees = [{
        "@context": "https://schema.org", "@type": "Article",
        "headline": article.titre_seo or article.titre, "description": article.description_seo,
        "datePublished": article.date_publication.isoformat(), "dateModified": article.mis_a_jour.isoformat() if article.mis_a_jour else None,
        "inLanguage": "fr", "mainEntityOfPage": url, "image": [image_url],
        "author": {"@type": "Organization", "name": "Kozilou"},
        "publisher": {"@type": "Organization", "name": "Kozilou"},
    }]
    if article.mot_cle:
        donnees[0]["keywords"] = article.mot_cle
    faq = questions_frequentes(article.contenu)
    if faq:
        donnees.append({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": r}} for q, r in faq]})
    # « </ » ne doit pas fermer la balise <script>
    return [json.dumps(d, ensure_ascii=False).replace("</", "<\\/") for d in donnees]
