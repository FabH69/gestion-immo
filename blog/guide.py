"""Le petit guide de l'investisseur débutant : PDF offert contre un e-mail (kozilou.fr/guide-investisseur-debutant/).

Le PDF est fabriqué par WeasyPrint à partir du gabarit blog/guide_investisseur_pdf.html, une seule fois par processus
(le texte ne change qu'avec une mise à jour du code). L'accès au téléchargement passe par la session : il est ouvert
dès que la personne a laissé son e-mail dans ce navigateur.
"""
import datetime

from django import forms
from django.utils import timezone
from django.template.loader import render_to_string

NOM_FICHIER = "petit-guide-investisseur-debutant-kozilou.pdf"
CLE_SESSION = "guide_debutant_email"
_pdf = None


class FormulaireGuide(forms.Form):
    prenom = forms.CharField(label="Votre prénom", max_length=80, required=False,
                             widget=forms.TextInput(attrs={"autocomplete": "given-name", "placeholder": "Facultatif"}))
    email = forms.EmailField(label="Votre e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "vous@exemple.fr"}),
                             error_messages={"required": "Indiquez votre e-mail pour recevoir le guide.",
                                             "invalid": "Cette adresse e-mail ne semble pas valide."})
    accepte_nouvelles = forms.BooleanField(required=False,
                                           label="J'accepte de recevoir de temps en temps les nouveaux guides et conseils de Kozilou. "
                                                 "Désinscription possible à tout moment.")
    # Piège à robots : champ caché aux humains, rempli par les robots qui remplissent tout.
    site_web = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def est_un_robot(self):
        return bool(self.cleaned_data.get("site_web"))


def enregistrer(DemandeGuide, donnees):
    """Crée la demande, ou met à jour celle du même e-mail (sans jamais retirer un accord déjà donné)."""
    email = donnees["email"].strip().lower()
    demande, creee = DemandeGuide.objects.get_or_create(
        email=email, defaults={"prenom": donnees.get("prenom", "").strip(), "accepte_nouvelles": donnees.get("accepte_nouvelles", False)})
    if not creee:
        demande.nombre += 1
        if donnees.get("prenom"):
            demande.prenom = donnees["prenom"].strip()
        if donnees.get("accepte_nouvelles"):
            demande.accepte_nouvelles = True
        demande.save()
    return demande


def purger(DemandeGuide, ans=3):
    """Supprime les demandes sans nouvelle demande depuis 3 ans (durée annoncée dans la politique de confidentialité)."""
    limite = timezone.now() - datetime.timedelta(days=365 * ans + 1)
    return DemandeGuide.objects.filter(derniere_demande__lt=limite).delete()[0]


def pdf():
    """Octets du PDF (fabriqué au premier appel, puis gardé en mémoire)."""
    global _pdf
    if _pdf is None:
        from weasyprint import HTML
        _pdf = HTML(string=render_to_string("blog/guide_investisseur_pdf.html")).write_pdf()
    return _pdf
