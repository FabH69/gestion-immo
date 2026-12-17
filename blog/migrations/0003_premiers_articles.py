"""Met en ligne les premiers articles du blog (fichiers blog/articles/*.md). Seuls les articles absents sont créés :
un article déjà présent ou modifié dans l'administration n'est pas touché. Pour la suite : manage.py importer_articles."""
from django.db import migrations


def importer(apps, schema_editor):
    from blog.importation import importer as importer_fichiers
    importer_fichiers(apps.get_model("blog", "Article"), using=schema_editor.connection.alias)


class Migration(migrations.Migration):
    dependencies = [("blog", "0002_seo_partage")]
    operations = [migrations.RunPython(importer, migrations.RunPython.noop)]
