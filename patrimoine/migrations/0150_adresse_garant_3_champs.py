import re

from django.db import migrations, models


def decouper(texte):
    """Copie figée de patrimoine.adresses.decouper_adresse : (rue, code postal, ville)."""
    texte = " ".join((texte or "").replace(",", ", ").split()).strip(" ,")
    if not texte:
        return "", "", ""
    trouves = list(re.finditer(r"\b\d{5}\b", texte))
    if not trouves:
        return texte[:255], "", ""
    m = trouves[-1]
    rue, ville = texte[:m.start()].strip(" ,"), texte[m.end():].strip(" ,")
    if not rue and not ville:
        return texte[:255], "", ""
    return rue[:255], m.group(0), ville[:100]


def decouper_adresses(apps, schema_editor):
    Garant = apps.get_model("patrimoine", "Garant")
    for g in Garant.objects.exclude(adresse=""):
        g.adresse_rue, g.code_postal, g.ville = decouper(g.adresse)
        g.save(update_fields=["adresse_rue", "code_postal", "ville"])
    Candidature = apps.get_model("patrimoine", "Candidature")
    for c in Candidature.objects.exclude(garant_adresse=""):
        c.garant_adresse_rue, c.garant_code_postal, c.garant_ville = decouper(c.garant_adresse)
        c.save(update_fields=["garant_adresse_rue", "garant_code_postal", "garant_ville"])


def recoller_adresses(apps, schema_editor):
    for modele, champs, cible in (("Garant", ("adresse_rue", "code_postal", "ville"), "adresse"),
                                  ("Candidature", ("garant_adresse_rue", "garant_code_postal", "garant_ville"), "garant_adresse")):
        for o in apps.get_model("patrimoine", modele).objects.all():
            rue, cp, ville = (getattr(o, c) for c in champs)
            bas = " ".join(x for x in (cp, ville) if x)
            setattr(o, cible, "\n".join(x for x in (rue, bas) if x))
            o.save(update_fields=[cible])


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0149_notice_information_fournie"),
    ]

    operations = [
        migrations.AddField(model_name="garant", name="adresse_rue",
                            field=models.CharField(blank=True, max_length=255, verbose_name="n° et rue")),
        migrations.AddField(model_name="garant", name="code_postal",
                            field=models.CharField(blank=True, max_length=10, verbose_name="code postal")),
        migrations.AddField(model_name="garant", name="ville", field=models.CharField(blank=True, max_length=100)),
        migrations.AddField(model_name="candidature", name="garant_adresse_rue",
                            field=models.CharField(blank=True, max_length=255, verbose_name="garant : n° et rue")),
        migrations.AddField(model_name="candidature", name="garant_code_postal",
                            field=models.CharField(blank=True, max_length=10, verbose_name="garant : code postal")),
        migrations.AddField(model_name="candidature", name="garant_ville",
                            field=models.CharField(blank=True, max_length=100, verbose_name="garant : ville")),
        migrations.RunPython(decouper_adresses, recoller_adresses),
        migrations.RemoveField(model_name="garant", name="adresse"),
        migrations.RemoveField(model_name="candidature", name="garant_adresse"),
    ]
