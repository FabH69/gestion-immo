"""Inscription par lien : l'administrateur du site crée un lien à usage unique, la personne crée son compte et
arrive dans son propre espace, vide et séparé."""
from django import forms
from django.contrib import admin, messages
from django.contrib.auth import login, password_validation
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone

from . import aiguillage
from .models import Espace, LienInscription


def _reserve_site(request):
    if not (request.user.is_authenticated and request.user.is_superuser and getattr(request, "espace", None) is None):
        raise PermissionDenied("Réservé à l'administrateur du site.")


def liens_inscription(request):
    """Paramètres › Inscriptions : créer un lien d'inscription, voir les espaces créés."""
    _reserve_site(request)
    nouveau = None
    if request.method == "POST":
        if request.POST.get("action") == "supprimer":
            LienInscription.objects.using(aiguillage.PRINCIPAL).filter(pk=request.POST.get("lien"), utilise_le__isnull=True).delete()
            messages.success(request, "Lien supprimé : il ne marche plus.")
            return redirect("lien_inscription")
        lien = LienInscription.objects.using(aiguillage.PRINCIPAL).create(cree_par=request.user, note=request.POST.get("note", "").strip()[:120])
        return redirect(f"{request.path}?nouveau={lien.pk}")
    if request.GET.get("nouveau"):
        nouveau = LienInscription.objects.using(aiguillage.PRINCIPAL).filter(pk=request.GET["nouveau"]).first()
    liens = list(LienInscription.objects.using(aiguillage.PRINCIPAL).select_related("espace")[:30])
    for l in liens:
        l.url = request.build_absolute_uri(f"/inscription/{l.jeton}/")
    espaces = Espace.objects.using(aiguillage.PRINCIPAL).prefetch_related("membres__utilisateur")
    return render(request, "espaces/liens.html", {
        **admin.site.each_context(request), "title": "Inscriptions (espaces séparés)", "liens": liens, "nouveau": nouveau,
        "espaces": espaces, "duree": LienInscription.DUREE_JOURS})


class InscriptionForm(forms.Form):
    prenom = forms.CharField(label="Prénom", max_length=150)
    nom = forms.CharField(label="Nom", max_length=150)
    email = forms.EmailField(label="Adresse mail", help_text="Elle vous servira d'identifiant pour vous connecter.")
    password1 = forms.CharField(label="Mot de passe", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                                help_text=password_validation.password_validators_help_text_html())
    password2 = forms.CharField(label="Confirmation", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.using(aiguillage.PRINCIPAL).filter(username__iexact=email).exists() or \
                User.objects.using(aiguillage.PRINCIPAL).filter(email__iexact=email).exists():
            raise forms.ValidationError("Un compte existe déjà avec cette adresse : utilisez « Mot de passe oublié ? » sur la page de connexion.")
        return email

    def clean(self):
        donnees = super().clean()
        p1, p2 = donnees.get("password1"), donnees.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Les deux mots de passe ne sont pas identiques.")
        elif p1:
            essai = User(username=donnees.get("email", ""), email=donnees.get("email", ""),
                         first_name=donnees.get("prenom", ""), last_name=donnees.get("nom", ""))
            try:
                password_validation.validate_password(p1, essai)
            except forms.ValidationError as e:
                self.add_error("password1", e)
        return donnees


def inscription(request, jeton):
    """Page publique du lien d'inscription : la personne crée son compte, son espace vide est créé, elle est connectée."""
    lien = LienInscription.objects.using(aiguillage.PRINCIPAL).filter(jeton=jeton).first()
    contexte = {**admin.site.each_context(request), "title": "Créer mon compte Kozilou", "site_header": "Kozilou"}
    if lien is None or not lien.valable:
        return render(request, "espaces/inscription.html", {**contexte, "lien_mort": True}, status=404 if lien is None else 410)
    if request.user.is_authenticated:
        return render(request, "espaces/inscription.html", {**contexte, "deja_connecte": True})
    form = InscriptionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        # le lien est pris avant de créer quoi que ce soit : deux envois en même temps ne font pas deux comptes
        pris = LienInscription.objects.using(aiguillage.PRINCIPAL).filter(pk=lien.pk, utilise_le__isnull=True).update(utilise_le=timezone.now())
        if not pris:
            return render(request, "espaces/inscription.html", {**contexte, "lien_mort": True}, status=410)
        user = User.objects.db_manager(aiguillage.PRINCIPAL).create_user(
            username=d["email"], email=d["email"], password=d["password1"], first_name=d["prenom"], last_name=d["nom"], is_staff=True)
        try:
            espace = aiguillage.creer_espace(user, f"Espace de {d['prenom']} {d['nom']}".strip())
        except Exception:
            user.delete(using=aiguillage.PRINCIPAL)
            LienInscription.objects.using(aiguillage.PRINCIPAL).filter(pk=lien.pk).update(utilise_le=None)
            raise
        LienInscription.objects.using(aiguillage.PRINCIPAL).filter(pk=lien.pk).update(espace=espace)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, "Votre compte est créé. Bienvenue ! Votre espace est vide : commencez par ajouter un bien.")
        return redirect("admin:index")
    return render(request, "espaces/inscription.html", {**contexte, "form": form, "lien": lien})
