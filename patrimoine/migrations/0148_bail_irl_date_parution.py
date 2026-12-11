import hashlib
from pathlib import Path

from django.core.files.base import ContentFile
from django.db import migrations, models

MODELES = Path(__file__).resolve().parent.parent / "modeles"
# modèles livrés jusqu'ici (empreinte du fichier) → nouvelle version avec « , publié le … » après l'IRL
ANCIENS = {
    "6852cff08012a11fe7466e63eb6ccfde6a7477f024ec24fc7bfd939288576282": "bail_nu.docx",
    "41d5393db4919a7d134b2aea5fc7b9997e3aa86adee24d6c4eb3d6d0d8bc1db4": "bail_meuble.docx",
    "529f2114bfc38f7e86e6220e9b271a28eda1d9230238cf6aff860911fba36c23": "acte_cautionnement.docx",
}


def mettre_a_jour_modeles(apps, schema_editor):
    """Remplace les modèles Word livrés par l'appli (non modifiés par l'utilisateur) par la version avec {IRL_Publication}."""
    ModeleDocument = apps.get_model("patrimoine", "ModeleDocument")
    for m in ModeleDocument.objects.filter(type__in=["bail_nu", "bail_meuble", "caution"]):
        try:
            with m.fichier.open("rb") as f:
                empreinte = hashlib.sha256(f.read()).hexdigest()
        except Exception:
            continue
        fichier = ANCIENS.get(empreinte)
        if not fichier or not (MODELES / fichier).exists():
            continue  # modèle personnalisé : on n'y touche pas
        m.fichier.save(fichier, ContentFile((MODELES / fichier).read_bytes()), save=False)
        m.save(update_fields=["fichier"])


class Migration(migrations.Migration):
    dependencies = [("patrimoine", "0147_loyer_conserve_preavis")]
    operations = [
        migrations.AddField(
            model_name="bail",
            name="irl_date_parution",
            field=models.DateField(
                blank=True, null=True, verbose_name="date de parution de l'IRL",
                help_text="Date de publication de cet indice par l'INSEE ; écrite dans le bail : « publié le … »",
            ),
        ),
        migrations.RunPython(mettre_a_jour_modeles, migrations.RunPython.noop),
    ]
