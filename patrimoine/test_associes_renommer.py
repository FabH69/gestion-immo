"""Fiche du propriétaire : renommer les associés (échange de noms, doublon) sans erreur serveur. Données fictives."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from .models import Associe, Bien, CompteBancaire, Proprietaire


def donnees(r):
    data = {}
    for f in r.context["adminform"].form:
        if f.value() is not None:
            data[f.html_name] = f.value()
    for fs in r.context["inline_admin_formsets"]:
        for f in fs.formset.management_form:
            data[f.html_name] = f.value()
        for form in fs.formset.forms:
            for f in form:
                if f.value() not in (None, False):
                    data[f.html_name] = f.value()
    return data


class RenommerAssociesTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@a.fr", "x"))
        self.p = Proprietaire.objects.create(nom="SCI ALFAB", type="sci_ir")
        Bien.objects.create(proprietaire=self.p, nom="B", adresse="1 rue", code_postal="69000", ville="Lyon")
        self.paul = Associe.objects.create(proprietaire=self.p, nom="Martin Paul", parts=Decimal("60"))
        self.anne = Associe.objects.create(proprietaire=self.p, nom="Martin Anne", parts=Decimal("40"))
        self.compte = CompteBancaire.objects.create(proprietaire=self.p, nom="Compte", iban="FR7600000000000000000000001")
        self.compte.associes.add(self.paul)
        self.url = f"/admin/patrimoine/proprietaire/{self.p.pk}/change/"

    def envoyer(self, renommer):
        d = donnees(self.client.get(self.url))
        for k, v in list(d.items()):
            if v in renommer:
                d[k] = renommer[v]
        return self.client.post(self.url, d)

    def test_echanger_deux_noms(self):
        r = self.envoyer({"Martin Paul": "Martin Anne", "Martin Anne": "Martin Paul"})
        self.assertEqual(r.status_code, 302)
        self.paul.refresh_from_db()
        self.anne.refresh_from_db()
        self.assertEqual((self.paul.nom, self.anne.nom), ("Martin Anne", "Martin Paul"))
        self.assertEqual(list(self.compte.associes.all()), [self.paul])  # le compte suit l'associé, pas le nom

    def test_renommer_simplement(self):
        self.assertEqual(self.envoyer({"Martin Paul": "TEST Fabien"}).status_code, 302)
        self.paul.refresh_from_db()
        self.assertEqual(self.paul.nom, "TEST Fabien")
        self.assertEqual(self.p.representant_bailleur, "Martin Anne")  # 1er associé dans l'ordre affiché

    def test_doublon_refuse_sans_erreur_serveur(self):
        r = self.envoyer({"Martin Paul": "Martin Anne"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "errornote")
        self.paul.refresh_from_db()
        self.assertEqual(self.paul.nom, "Martin Paul")
