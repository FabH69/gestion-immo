"""Fiche du bail : électricité en deux cases HP / HC (plus index unique), à l'entrée et à la sortie, enregistrées « HP … / HC … »
pour rester synchronisées avec les états des lieux et le Word du bail."""
from datetime import date

from django.contrib.auth.models import User
from django.forms.models import model_to_dict
from django.test import TestCase

from .admin.location import BailForm
from .champs import _decouper_index
from .models import Bail, Bien, EtatDesLieux, Locataire, Lot, Proprietaire


class BailHpHcTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("admin", "a@x.fr", "x"))
        proprio = Proprietaire.objects.create(nom="SCI HP", type=Proprietaire.Type.SCI_IR)
        bien = Bien.objects.create(nom="Imm", proprietaire=proprio, adresse="1 rue", code_postal="69000", ville="Lyon")
        lot = Lot.objects.create(bien=bien, designation="T2")
        self.bail = Bail.objects.create(lot=lot, type=Bail.Type.NU, date_debut=date(2026, 1, 1), loyer_hc=600,
                                        index_elec_entree="HP 12345 / HC 6789", index_elec_sortie="4567")
        self.bail.locataires.add(Locataire.objects.create(nom="DURAND", prenom="Lea"))

    def _donnees(self, **modifs):
        donnees = {k: v for k, v in model_to_dict(self.bail).items() if v is not None}
        donnees["locataires"] = [l.pk for l in donnees.get("locataires", [])]
        donnees["annexes"] = []
        donnees.update(modifs)
        return donnees

    def test_cases_separees_sur_la_fiche(self):
        page = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/").content.decode()
        self.assertIn("heures pleines (HP) à l&#x27;entrée", page)
        self.assertIn("heures creuses (HC) à la sortie", page)
        self.assertRegex(page, r'name="elec_hp_entree"[^>]*value="12345"|value="12345"[^>]*name="elec_hp_entree"')
        self.assertRegex(page, r'name="elec_hc_entree"[^>]*value="6789"|value="6789"[^>]*name="elec_hc_entree"')
        self.assertRegex(page, r'name="index_elec_sortie"[^>]*value="4567"|value="4567"[^>]*name="index_elec_sortie"')
        self.assertIn("ou index unique", page)

    def test_enregistrement_au_format_hp_hc(self):
        form = BailForm(data=self._donnees(elec_hp_entree="111", elec_hc_entree="222", index_elec_entree="",
                                           elec_hp_sortie="", elec_hc_sortie="", index_elec_sortie="999"), instance=self.bail)
        self.assertTrue(form.is_valid(), form.errors)
        bail = form.save()
        self.assertEqual((bail.index_elec_entree, bail.index_elec_sortie), ("HP 111 / HC 222", "999"))
        self.assertEqual(_decouper_index(bail.index_elec_entree), ("111", "222"))  # Word du bail : Index_HP / Index_HC
        # l'état des lieux d'entrée reprend l'index du bail, et ses cases HP / HC le relisent
        edl = EtatDesLieux.objects.create(bail=bail, type="entree", date=date(2026, 1, 1))
        self.assertEqual(edl.compteur_electricite, "HP 111 / HC 222")
