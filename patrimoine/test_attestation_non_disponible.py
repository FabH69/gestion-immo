"""Attestation de prêt « Non disponible » : la banque n'a pas fourni d'attestation ; la coche valide l'année (plus
d'« attestation manquante ») et la déclaration reprend l'échéancier."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from . import declarations
from .models import AttestationPret, Bien, Pret, Proprietaire


class AttestationNonDisponibleTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@example.com", "x"))
        self.sci = Proprietaire.objects.create(nom="SCI ALFAB", type=Proprietaire.Type.SCI_IR)
        self.bien = Bien.objects.create(proprietaire=self.sci, nom="Saint Pierre", adresse="1 rue", code_postal="69000",
                                        ville="Lyon", comptabilite="foncier", regime_fiscal="sci_ir")
        self.pret = Pret.objects.create(proprietaire=self.sci, bien=self.bien, banque="B", montant=Decimal("100000"),
                                        taux=Decimal("2"), duree_mois=120, date_premiere_echeance=date(2024, 1, 1))

    def emprunts(self):
        c = declarations.carte("2072", self.sci, "SCI", "", "2072", 2025)
        return next(e for e in c["etapes"] if e["libelle"] == "Emprunts")

    def test_lien_ouvre_une_ligne_prete_pour_l_annee(self):
        e = self.emprunts()
        self.assertEqual(e["etat"], "ko")
        self.assertTrue(e["url"].endswith("?attestation=2025"))
        page = self.client.get(e["url"]).content.decode()
        self.assertIn('name="attestations-TOTAL_FORMS" value="1"', page)
        self.assertIn('name="attestations-0-annee" value="2025"', page)
        self.assertIn('name="attestations-0-non_disponible"', page)
        self.assertIn("Non disponible", page)

    def test_sans_annee_demandee_pas_de_ligne_vide(self):
        page = self.client.get(f"/admin/patrimoine/pret/{self.pret.pk}/change/").content.decode()
        self.assertIn('name="attestations-TOTAL_FORMS" value="0"', page)

    def test_non_disponible_valide_l_annee_et_garde_l_echeancier(self):
        a = AttestationPret(pret=self.pret, annee=2025, non_disponible=True, interets=Decimal("5"))
        a.full_clean()
        a.save()
        self.assertIsNone(a.interets)
        e = self.emprunts()
        self.assertEqual(e["etat"], "ok")
        m = self.pret.montants_declares(2025)
        self.assertNotEqual(m["source"], "attestation")
        self.assertEqual(m["interets"], self.pret.cumul_annee(2025)["interets"])

    def test_interets_obligatoires_sans_la_coche(self):
        with self.assertRaisesMessage(ValidationError, "cochez « Non disponible »"):
            AttestationPret(pret=self.pret, annee=2025).full_clean()

    def test_enregistrer_depuis_le_lien(self):
        url = f"/admin/patrimoine/pret/{self.pret.pk}/change/?attestation=2025"
        form = self.client.get(url).context["adminform"].form
        data = {k: ("" if v is None else v) for k, v in form.initial.items() if not isinstance(v, (list, dict))}
        data.update({"date_premiere_echeance": "01/01/2024", "lots_finances-TOTAL_FORMS": "0", "lots_finances-INITIAL_FORMS": "0",
                     "attestations-TOTAL_FORMS": "1", "attestations-INITIAL_FORMS": "0",
                     "attestations-0-annee": "2025", "attestations-0-non_disponible": "on", "attestations-0-assurance": "0"})
        data["proprietaire"], data["bien"] = self.sci.pk, self.bien.pk
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, r.context and r.context.get("errors"))
        self.assertTrue(self.pret.attestations.get(annee=2025).non_disponible)
