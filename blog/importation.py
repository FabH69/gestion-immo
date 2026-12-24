"""Import des articles écrits en Markdown dans blog/articles/*.md (en-tête « cle: valeur » entre deux lignes ---).

Utilisé par la commande « importer_articles » et par la migration de données qui met en ligne les premiers articles.

Publication échelonnée : un article dont la « date » est dans le futur reste invisible du public jusqu'à ce jour-là
(voir Article.en_ligne). « brouillon: oui » le crée décoché « Publié » (par exemple un tutoriel qui attend ses captures) :
il ne passe en ligne que lorsqu'on coche « Publié » dans l'administration.
"""
import datetime
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent / "articles"
CHAMPS = {"titre": "titre", "titre_seo": "titre_seo", "description": "meta_description", "mot_cle": "mot_cle",
          "theme": "theme", "chapeau": "chapeau"}


def lire(chemin):
    """Renvoie (slug, valeurs) pour un fichier d'article. Le slug est le nom du fichier."""
    texte = Path(chemin).read_text(encoding="utf-8")
    if not texte.startswith("---\n"):
        raise ValueError(f"{chemin} : l'en-tête doit commencer par une ligne ---")
    entete, _, contenu = texte[4:].partition("\n---\n")
    valeurs = {}
    for ligne in entete.splitlines():
        if not ligne.strip():
            continue
        cle, _, valeur = ligne.partition(":")
        cle, valeur = cle.strip(), valeur.strip()
        if cle == "date":
            valeurs["date_publication"] = datetime.date.fromisoformat(valeur)
        elif cle == "brouillon":
            if valeur.lower() not in ("oui", "non"):
                raise ValueError(f"{chemin} : « brouillon » vaut oui ou non")
            valeurs["brouillon"] = valeur.lower() == "oui"
        elif cle in CHAMPS:
            valeurs[CHAMPS[cle]] = valeur
        else:
            raise ValueError(f"{chemin} : champ inconnu « {cle} »")
    if "titre" not in valeurs or "chapeau" not in valeurs:
        raise ValueError(f"{chemin} : titre et chapeau sont obligatoires")
    valeurs["contenu"] = contenu.strip() + "\n"
    return Path(chemin).stem, valeurs


def importer(Article, forcer=False, publier=True, dossier=DOSSIER, using="default"):
    """Crée les articles absents. Avec forcer, met aussi à jour le texte de ceux qui existent déjà
    (la case « Publié » et l'image de partage ne sont jamais touchées). Renvoie (créés, mis à jour, inchangés)."""
    objets = Article.objects.using(using)
    crees, maj, inchanges = [], [], []
    for chemin in sorted(Path(dossier).glob("*.md")):
        slug, valeurs = lire(chemin)
        brouillon = valeurs.pop("brouillon", False)
        article = objets.filter(slug=slug).first()
        if article is None:
            objets.create(slug=slug, publie=publier and not brouillon, **valeurs)
            crees.append(slug)
        elif forcer:
            for champ, valeur in valeurs.items():
                setattr(article, champ, valeur)
            article.save(using=using)
            maj.append(slug)
        else:
            inchanges.append(slug)
    return crees, maj, inchanges
