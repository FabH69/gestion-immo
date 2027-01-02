"""Formulaire de contact du site public (kozilou.fr/contact/).

Chaque message est enregistré (Paramètres › Messages du formulaire de contact), puis envoyé par mail à l'adresse de
contact du site (settings.SITE_EDITEUR["email"], contact@kozilou.fr par défaut), avec l'e-mail du visiteur en adresse de
réponse : il suffit de répondre au mail pour lui écrire. Si le mail ne part pas, le message reste dans l'appli.
"""
import datetime

from django import forms
from django.conf import settings
from django.utils import timezone

CLE_SESSION = "contact_envoye_prenom"
MAX_PAR_HEURE = 5  # au-delà, par e-mail, les messages sont ignorés (anti-abus)


class FormulaireContact(forms.Form):
    categorie = forms.ChoiceField(label="Votre demande concerne", error_messages={"required": "Choisissez l'objet de votre demande."})
    nom = forms.CharField(label="Votre nom", max_length=120,
                          widget=forms.TextInput(attrs={"autocomplete": "name", "placeholder": "Prénom Nom"}),
                          error_messages={"required": "Indiquez votre nom."})
    email = forms.EmailField(label="Votre e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "vous@exemple.fr"}),
                             error_messages={"required": "Indiquez votre e-mail pour que nous puissions vous répondre.",
                                             "invalid": "Cette adresse e-mail ne semble pas valide."})
    message = forms.CharField(label="Votre message", max_length=5000,
                              widget=forms.Textarea(attrs={"rows": 7, "placeholder": "Votre question, votre remarque…"}),
                              error_messages={"required": "Écrivez votre message.",
                                              "max_length": "Votre message est trop long (5 000 caractères au plus)."})
    # Piège à robots : champ caché aux humains, rempli par les robots qui remplissent tout.
    site_web = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, **kwargs):
        from .models import MessageContact

        super().__init__(*args, **kwargs)
        self.fields["categorie"].choices = [("", "Choisissez…")] + MessageContact.CATEGORIES

    def est_un_robot(self):
        return bool(self.cleaned_data.get("site_web"))


NOM_EXPEDITEUR = "Contact Kozilou"  # seulement pour ces mails : ceux des candidats et locataires gardent le nom de Paramètres › Mails


def objet_du_mail(m):
    """Objet selon la catégorie choisie, ex. « Contact Kozilou : Renseignements, Marie Durand »."""
    return f"Contact Kozilou : {m.OBJETS.get(m.categorie, 'Autre demande')}, {m.nom}"


def purger(MessageContact, ans=3):
    """Supprime les messages de plus de 3 ans (durée annoncée dans la politique de confidentialité)."""
    limite = timezone.now() - datetime.timedelta(days=365 * ans + 1)
    return MessageContact.objects.filter(cree_le__lt=limite).delete()[0]


def trop_de_messages(MessageContact, email):
    depuis = timezone.now() - datetime.timedelta(hours=1)
    return MessageContact.objects.filter(email__iexact=email, cree_le__gte=depuis).count() >= MAX_PAR_HEURE


def enregistrer_et_prevenir(MessageContact, donnees):
    """Enregistre le message puis l'envoie à l'adresse de contact. Renvoie le message enregistré."""
    from patrimoine import mails

    m = MessageContact.objects.create(nom=donnees["nom"].strip(), email=donnees["email"].strip(),
                                      message=donnees["message"].strip(), categorie=donnees["categorie"])
    texte = (f"Nouveau message reçu par le formulaire de contact de kozilou.fr\n\n"
             f"Demande : {m.get_categorie_display()}\n"
             f"De : {m.nom} <{m.email}>\n"
             f"Le : {timezone.localtime(m.cree_le):%d/%m/%Y à %H:%M}\n\n"
             f"{m.message}\n\n"
             "Pour répondre, répondez simplement à ce mail.")
    destinataire = settings.SITE_EDITEUR.get("email") or "contact@kozilou.fr"
    if mails.envoyer([destinataire], objet_du_mail(m), texte, repondre_a=m.email,
                     nom_expediteur=NOM_EXPEDITEUR):
        m.mail_envoye = True
        m.save(update_fields=["mail_envoye"])
    return m
