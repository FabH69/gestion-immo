from django.db import migrations, models
import django.db.models.deletion


def texte_vers_associes(apps, schema_editor):
    """Les noms saisis sur chaque compte (séparés par des virgules) deviennent des associés du titulaire, cochés sur le compte."""
    CompteBancaire = apps.get_model("patrimoine", "CompteBancaire")
    Associe = apps.get_model("patrimoine", "Associe")
    for compte in CompteBancaire.objects.exclude(associes_texte=""):
        for nom in (compte.associes_texte or "").split(","):
            nom = " ".join(nom.split())[:120]
            if nom:
                a = Associe.objects.filter(proprietaire_id=compte.proprietaire_id, nom__iexact=nom).first() \
                    or Associe.objects.create(proprietaire_id=compte.proprietaire_id, nom=nom)
                compte.associes.add(a)


def associes_vers_texte(apps, schema_editor):
    CompteBancaire = apps.get_model("patrimoine", "CompteBancaire")
    for compte in CompteBancaire.objects.all():
        compte.associes_texte = ", ".join(a.nom for a in compte.associes.all())[:255]
        compte.save(update_fields=["associes_texte"])


class Migration(migrations.Migration):

    dependencies = [
        ("patrimoine", "0106_rubrique_reparation_entretien"),
    ]

    operations = [
        migrations.CreateModel(
            name="Associe",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("nom", models.CharField(help_text="Tel qu'il apparaît dans les libellés de la banque, ex. « Martin Paul »", max_length=120, verbose_name="nom et prénom")),
                ("parts", models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, verbose_name="% des parts")),
                ("proprietaire", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="associes", to="patrimoine.proprietaire", verbose_name="propriétaire")),
            ],
            options={"verbose_name": "associé", "ordering": ["nom"]},
        ),
        migrations.AddConstraint(
            model_name="associe",
            constraint=models.UniqueConstraint(fields=("proprietaire", "nom"), name="associe_unique_par_proprietaire"),
        ),
        migrations.RenameField(model_name="comptebancaire", old_name="associes", new_name="associes_texte"),
        migrations.AddField(
            model_name="comptebancaire",
            name="associes",
            field=models.ManyToManyField(blank=True, help_text="Les associés se créent sur la fiche du propriétaire. Un virement de ou vers ces noms est proposé comme apport ou remboursement en compte courant d'associé (jamais une recette ni une charge). Rien de coché : tous les associés du titulaire.", related_name="comptes_bancaires", to="patrimoine.associe", verbose_name="associés du compte"),
        ),
        migrations.RunPython(texte_vers_associes, associes_vers_texte),
        migrations.RemoveField(model_name="comptebancaire", name="associes_texte"),
    ]
