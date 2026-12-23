"""Page Contrôles : « Compléter » ouvre la fiche à corriger avec ?next=/controles/#<contrôle> ; « Enregistrer » (et
« Annuler ») y ramènent, la carte du contrôle se rouvre. Sans page d'origine, la fiche garde son « Enregistrer » qui reste
sur la fiche."""
import re
from datetime import date
from decimal import Decimal as D
from urllib.parse import quote, unquote

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import RequestFactory, TestCase

from .models import Bail, Bien, EncaissementHistorique, Echeance, Locataire, Lot, Proprietaire


def donnees_formulaire(reponse):
    """Données POST d'une fiche admin telle qu'affichée (champs + sous-listes), pour l'enregistrer sans rien changer."""
    data = {}
    formulaires = [reponse.context["adminform"].form]
    for inline in reponse.context["inline_admin_formsets"]:
        fs = inline.formset
        formulaires += [fs.management_form, *fs.forms]
    for f in formulaires:
        for nom, champ in f.fields.items():
            valeur = f[nom].value()
            if valeur is None or champ.disabled:
                continue
            cle = f.add_prefix(nom)
            if isinstance(valeur, (list, tuple)):
                data[cle] = [str(v) for v in valeur]
            elif isinstance(valeur, bool):
                if valeur:
                    data[cle] = "on"
            else:
                data[cle] = valeur
    return data


class RetourControlesTests(TestCase):
    def setUp(self):
        proprio = Proprietaire.objects.create(nom="Fabien", type=Proprietaire.Type.NOM_PROPRE)
        self.bien = Bien.objects.create(proprietaire=proprio, nom="Chazay", adresse="1 rue", code_postal="69380", ville="Chazay")
        self.lot = Lot.objects.create(bien=self.bien, designation="T2", surface=D("45"), classe_dpe="D")
        self.bail = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 1, 1), loyer_hc=D("700"),
                                        depot_garantie=D("700"))
        self.locataire = Locataire.objects.create(nom="PICOT", prenom="Cindy")  # sans e-mail
        self.bail.locataires.add(self.locataire)
        self.user = User.objects.create_superuser("admin", "", "x")
        self.client.force_login(self.user)
        cache.clear()

    def fiche(self):
        return f"/admin/patrimoine/locataire/{self.locataire.pk}/change/"

    def test_lien_completer_porte_le_retour(self):
        page = self.client.get("/controles/").content.decode()
        attendu = f"{self.fiche()}?next={quote('/controles/#locataire_email', safe='/')}"
        self.assertIn(f'href="{attendu}"', page)
        # toutes les lignes « Compléter » de la page ont leur retour
        liens = re.findall(r'<a href="([^"]+)">Compléter</a>', page)
        self.assertTrue(liens)
        self.assertTrue(all("next=/controles/" in l for l in liens), liens)
        self.assertIn('location.hash', page)  # la carte se rouvre au retour

    def test_fiche_ouverte_depuis_controles(self):
        r = self.client.get(self.fiche(), {"next": "/controles/#locataire_email"})
        page = r.content.decode()
        self.assertRegex(page, r'<input type="submit" value="Enregistrer" class="default" name="_save"')
        self.assertIn('href="/controles/#locataire_email" class="annuler"', page)
        self.assertIn("‹ Retour aux contrôles", page)

    def test_enregistrer_ramene_aux_controles(self):
        url = f"{self.fiche()}?next={quote('/controles/#locataire_email', safe='/')}"
        data = donnees_formulaire(self.client.get(url))
        data["email"] = "cindy@example.fr"
        data["_save"] = "Enregistrer"
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, r.content.decode()[:3000] if r.status_code == 200 else "")
        self.assertEqual(r["Location"], "/controles/#locataire_email")
        self.locataire.refresh_from_db()
        self.assertEqual(self.locataire.email, "cindy@example.fr")
        self.assertNotIn("PICOT", self.client.get("/controles/").content.decode().split("Locataires sans adresse")[-1][:400])

    def test_fiche_sans_origine_inchangee(self):
        page = self.client.get(self.fiche()).content.decode()
        self.assertRegex(page, r'<input type="submit" value="Enregistrer" class="default" name="_continue"')
        self.assertNotIn("Retour aux contrôles", page)

    def test_fins_et_debuts_de_bail_vers_le_bail_precedent(self):
        suivant = Bail.objects.create(lot=self.lot, type=Bail.Type.NU, date_debut=date(2025, 6, 1), loyer_hc=D("700"),
                                      depot_garantie=D("700"))
        Bail.objects.filter(pk=self.bail.pk).update(date_fin=date(2025, 7, 1))  # chevauche l'entrée du suivant
        self.assertTrue(suivant.pk)
        page = self.client.get("/controles/").content.decode()
        self.assertIn(f"/admin/patrimoine/bail/{self.bail.pk}/change/?next={quote('/controles/#bail_dates', safe='/')}", page)
        fiche = self.client.get(f"/admin/patrimoine/bail/{self.bail.pk}/change/", {"next": "/controles/#bail_dates"}).content.decode()
        self.assertIn('name="_save"', fiche)

    def test_encaisser_depuis_un_loyer_ouvert_depuis_controles(self):
        e = Echeance.objects.filter(bail=self.bail).first() or Echeance.objects.create(
            bail=self.bail, periode=date(2025, 1, 1), loyer_hc=D("700"), date_exigibilite=date(2025, 1, 5))
        page = self.client.get(f"/admin/patrimoine/echeance/{e.pk}/change/", {"next": "/controles/#loyer_sans_reglement"}).content.decode()
        self.assertGreater(e.reste_du, 0)
        lien = re.search(r'href="([^"]*virement[^"]*)"', page)
        self.assertIsNotNone(lien)
        self.assertIn("next=" + quote("/controles/#loyer_sans_reglement", safe=""), lien.group(1).replace("&amp;", "&"))
        # sans origine : retour sur la fiche du loyer, comme avant
        page = self.client.get(f"/admin/patrimoine/echeance/{e.pk}/change/").content.decode()
        self.assertIn(quote(f"/admin/patrimoine/echeance/{e.pk}/change/", safe=""), page)

    def test_historique_repris_ramene_aux_controles(self):
        h = EncaissementHistorique.objects.create(lot=self.lot, mois=date(2025, 2, 1), montant=D("700"))
        url = f"/admin/patrimoine/encaissementhistorique/{h.pk}/change/?next={quote('/controles/#historique', safe='/')}"
        data = donnees_formulaire(self.client.get(url))
        data["_save"] = "Enregistrer"
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/controles/#historique")
        self.assertFalse(EncaissementHistorique.objects.filter(pk=h.pk).exists())  # devenu un paiement reçu

    def test_garder_origine_avant_l_ancre(self):
        from .admin.communs import garder_origine

        requete = RequestFactory().get("/x/", {"next": "/controles/#booking"})
        self.assertEqual(unquote(garder_origine(requete, "/lcd/suivi/?lot=3&annee=2026#charges")),
                         "/lcd/suivi/?lot=3&annee=2026&next=/controles/#booking#charges")
        self.assertEqual(garder_origine(RequestFactory().get("/x/"), "/lcd/suivi/"), "/lcd/suivi/")
        self.assertEqual(garder_origine(RequestFactory().get("/x/", {"next": "https://ailleurs.example/"}), "/a/"), "/a/")

    def test_suivi_courte_duree_affiche_retour(self):
        page = self.client.get("/location-courte-duree/", {"lot": self.lot.pk, "next": "/controles/#booking"}).content.decode()
        self.assertIn('href="/controles/#booking"', page)
        self.assertIn("‹ Retour aux contrôles", page)
        self.assertIn('name="next" value="/controles/#booking"', page)  # le choix du logement ou de l'année le garde

    def test_bail_enregistrer_revient_a_la_liste_des_baux(self):
        url = f"/admin/patrimoine/bail/{self.bail.pk}/change/"
        reponse = self.client.get(url)
        self.assertIn('name="_save"', reponse.content.decode())
        data = donnees_formulaire(reponse)
        data["notes"] = "modifié"
        data["_save"] = "Enregistrer"
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, r.content.decode()[:3000] if r.status_code == 200 else "")
        self.assertEqual(r["Location"].split("?")[0], "/admin/patrimoine/bail/")
        # ouvert depuis Contrôles : c'est Contrôles qui gagne
        r = self.client.post(f"{url}?next={quote('/controles/#bail_dates', safe='/')}", data)
        self.assertEqual(r["Location"], "/controles/#bail_dates")
