import hashlib
from pathlib import Path

from django.core.files.base import ContentFile
from django.db import migrations

MODELES = Path(__file__).resolve().parent.parent / "modeles"
# versions livrées des baux nu et meublé (empreinte du fichier) → nouvelle version colocation (jusqu'à 5 colocataires,
# solidarité au meublé, fin de la solidarité du colocataire partant, part indicative de chacun)
ANCIENS = {
    "149756a4cf74314e8a548775862789b41bd9574d6d36dcb02d884f7520f595f0": "bail_nu.docx",
    "6852cff08012a11fe7466e63eb6ccfde6a7477f024ec24fc7bfd939288576282": "bail_nu.docx",
    "41d5393db4919a7d134b2aea5fc7b9997e3aa86adee24d6c4eb3d6d0d8bc1db4": "bail_meuble.docx",
    "44259906effac327f7ddd936d08a277fcb9e3ae6e4b56101ccd01764279a9042": "bail_meuble.docx",
    "83dd7e872f9a91ea6bae0f2a9cc6efbcdb8f964c95bd6f07f0b38c02482c7944": "bail_meuble.docx",
}


def mettre_a_jour_modeles(apps, schema_editor):
    """Remplace les baux Word livrés par l'appli (non modifiés par l'utilisateur) par la version colocation.
    Un modèle personnalisé n'est pas touché."""
    ModeleDocument = apps.get_model("patrimoine", "ModeleDocument")
    for m in ModeleDocument.objects.filter(type__in=["bail_nu", "bail_meuble"]):
        try:
            with m.fichier.open("rb") as f:
                empreinte = hashlib.sha256(f.read()).hexdigest()
        except Exception:
            continue
        fichier = ANCIENS.get(empreinte)
        if not fichier or not (MODELES / fichier).exists():
            continue
        m.fichier.save(fichier, ContentFile((MODELES / fichier).read_bytes()), save=False)
        m.save(update_fields=["fichier"])


class Migration(migrations.Migration):
    dependencies = [("patrimoine", "0158_edl_compteurs_photos_notes_envoi")]
    operations = [migrations.RunPython(mettre_a_jour_modeles, migrations.RunPython.noop)]
