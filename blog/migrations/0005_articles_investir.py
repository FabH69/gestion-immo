"""Met en ligne les articles du parcours « Investir » (blog/articles/*.md). Seuls les articles absents sont créés :
un article déjà présent ou modifié dans l'administration n'est pas touché."""
from django.db import migrations


def importer(apps, schema_editor):
    from blog.importation import importer as importer_fichiers
    importer_fichiers(apps.get_model("blog", "Article"), using=schema_editor.connection.alias)


class Migration(migrations.Migration):
    dependencies = [("blog", "0004_theme_investir")]
    operations = [migrations.RunPython(importer, migrations.RunPython.noop)]
