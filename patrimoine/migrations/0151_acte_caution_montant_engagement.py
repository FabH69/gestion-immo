import hashlib
from pathlib import Path

from django.core.files.base import ContentFile
from django.db import migrations, models

MODELES = Path(__file__).resolve().parent.parent / "modeles"
# versions livrées de l'acte de cautionnement (empreinte du fichier) → nouvelle version avec le montant maximum de l'engagement
ANCIENS = {
    "2ef147906af497a982ad71ab86e5079934d6dd9ede147186a654eb8b74537829",
    "529f2114bfc38f7e86e6220e9b271a28eda1d9230238cf6aff860911fba36c23",
    "3f0d87d1c74996b705ee038eba2bca9d46d70b48da5262ca4ff3c94f1de986d5",
}


def mettre_a_jour(apps, schema_editor):
    """Remplace l'acte de cautionnement livré par l'appli (non modifié par l'utilisateur) par la version avec
    « dans la limite de {Montant_engagement} euros ». Un modèle personnalisé n'est pas touché."""
    ModeleDocument = apps.get_model("patrimoine", "ModeleDocument")
    nouveau = MODELES / "acte_cautionnement.docx"
    for m in ModeleDocument.objects.filter(type="caution"):
        try:
            with m.fichier.open("rb") as f:
                empreinte = hashlib.sha256(f.read()).hexdigest()
        except Exception:
            continue
        if empreinte in ANCIENS and nouveau.exists():
            m.fichier.save("acte_cautionnement.docx", ContentFile(nouveau.read_bytes()), save=False)
            m.save(update_fields=["fichier"])


class Migration(migrations.Migration):
    dependencies = [("patrimoine", "0150_adresse_garant_3_champs")]
    operations = [
        migrations.AlterField(
            model_name="garant",
            name="montant_max",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=10, null=True, verbose_name="montant maximum garanti (€)",
                help_text="Si vide : loyer et charges sur la durée de l'engagement (durée indéterminée : sur la durée initiale du bail)",
            ),
        ),
        migrations.RunPython(mettre_a_jour, migrations.RunPython.noop),
    ]
