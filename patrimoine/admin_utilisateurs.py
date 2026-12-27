"""Écran « Utilisateurs » : identité, mot de passe et droits module par module (aucun / consultation / modification)."""
from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.contrib.auth.models import Group, User
from django.utils.html import format_html_join

from . import droits

CHAMPS_DROITS = [f"droit_{code}" for code, *_ in droits.MODULES]


def _champ_droit(libelle):
    return forms.ChoiceField(label=libelle, choices=droits.NIVEAUX, required=False, initial=droits.AUCUN,
                             widget=forms.RadioSelect(attrs={"class": "choix-droit"}))


class _AvecDroits(forms.Form):
    """Un choix de niveau par module (champs déclarés plus bas), prérempli d'après les permissions actuelles."""

    def ajouter_droits(self):
        from . import mode_simple

        if self.instance and self.instance.pk:
            self.fields["mode_simplifie"].initial = mode_simple.actif(self.instance)
        if self.instance and self.instance.pk and not self.instance.is_superuser:
            for code, niveau in droits.niveaux(self.instance).items():
                self.fields[f"droit_{code}"].initial = niveau

    def choix_droits(self):
        return {code: self.cleaned_data.get(f"droit_{code}") or droits.AUCUN for code, *_ in droits.MODULES}


for _code, _libelle, *_ in droits.MODULES:
    _AvecDroits.base_fields[f"droit_{_code}"] = _AvecDroits.declared_fields[f"droit_{_code}"] = _champ_droit(_libelle)
_AvecDroits.base_fields["mode_simplifie"] = _AvecDroits.declared_fields["mode_simplifie"] = forms.BooleanField(
    label="Mode simplifié", required=False,
    help_text="Masque les écrans experts (LMNP, société, courte durée, clôture, outils d'analyse). "
              "L'utilisateur peut revenir au mode complet en bas du menu.")


class UtilisateurCreationForm(_AvecDroits, UserCreationForm):
    """Création d'un utilisateur : par défaut une invitation par mail (la personne choisit son mot de passe) ;
    en décochant, l'administrateur tape le mot de passe lui-même et le transmet."""

    invitation = forms.BooleanField(
        label="Envoyer une invitation par mail", required=False, initial=True,
        help_text="La personne reçoit un lien, valable 7 jours, pour choisir elle-même son mot de passe. "
                  "Décochez pour taper le mot de passe vous-même et le lui transmettre.")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email", "is_superuser")
        labels = {"is_superuser": "Administrateur"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("usable_password", None)
        # Django 5.2 rend les deux mots de passe obligatoires : ils ne le sont ici que sans invitation (voir clean)
        for nom in ("password1", "password2"):
            if nom in self.fields:
                self.fields[nom].required = False
        self.ajouter_droits()

    def par_invitation(self):
        return bool(self.cleaned_data.get("invitation"))

    def clean(self):
        donnees = super().clean()
        if self.par_invitation() and not donnees.get("email"):
            self.add_error("email", "Indiquez l'adresse mail où envoyer l'invitation.")
        if not self.par_invitation():
            for nom in ("password1", "password2"):
                if not donnees.get(nom) and nom not in self.errors:
                    self.add_error(nom, "Ce champ est obligatoire.")
        return donnees

    # avec une invitation, pas de mot de passe à taper : il reste inutilisable jusqu'au clic sur le lien
    def validate_passwords(self, *args, **kwargs):
        if not self.par_invitation():
            super().validate_passwords(*args, **kwargs)

    def validate_password_for_user(self, user, **kwargs):
        if not self.par_invitation():
            super().validate_password_for_user(user, **kwargs)

    def set_password_and_save(self, user, commit=True, **kwargs):
        if not self.par_invitation():
            return super().set_password_and_save(user, commit=commit, **kwargs)
        user.set_unusable_password()
        if commit:
            user.save()
        return user


class UtilisateurForm(_AvecDroits, UserChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ajouter_droits()


class UtilisateurAdmin(UserAdmin):
    form = UtilisateurForm
    add_form = UtilisateurCreationForm
    list_display = ["username", "nom_complet", "email", "role", "resume_droits", "is_active"]
    list_filter = ["is_active", "is_superuser"]
    TEXTE_DROITS = ("Consultation : voir les pages et les documents sans rien pouvoir modifier. "
                    "Modification : ajouter, modifier et supprimer. Les Paramètres (sauvegardes, mails, utilisateurs) "
                    "sont réservés aux administrateurs. Un administrateur a tous les droits : les choix ci-dessous ne comptent pas pour lui.")
    fieldsets = [
        (None, {"fields": ["username", "password"]}),
        ("Identité", {"fields": ["first_name", "last_name", "email"]}),
        ("Accès", {"fields": ["is_active", "is_superuser", "mode_simplifie", "last_login"]}),
        ("Droits par module", {"fields": CHAMPS_DROITS, "description": TEXTE_DROITS, "classes": ["droits-modules"]}),
    ]
    add_fieldsets = [
        (None, {"fields": ["username"]}),
        ("Identité", {"fields": ["first_name", "last_name", "email"]}),
        ("Mot de passe", {"fields": ["invitation", "password1", "password2"], "classes": ["choix-mot-de-passe"]}),
        ("Accès", {"fields": ["is_superuser", "mode_simplifie"]}),
        ("Droits par module", {"fields": CHAMPS_DROITS, "description": TEXTE_DROITS, "classes": ["droits-modules"]}),
    ]
    readonly_fields = ["last_login"]
    actions = ["envoyer_lien_mot_de_passe"]

    class Media:
        css = {"all": ["patrimoine/droits.css"]}
        js = ["patrimoine/invitation.js"]

    @admin.action(description="Envoyer un lien pour choisir son mot de passe")
    def envoyer_lien_mot_de_passe(self, request, queryset):
        from . import comptes

        for user in queryset:
            if not user.email:
                self.message_user(request, f"{user.get_username()} n'a pas d'adresse mail : ajoutez-la sur sa fiche.", messages.WARNING)
                continue
            parti, lien = comptes.envoyer_invitation(request, user)
            comptes.annoncer_invitation(request, user, parti, lien)

    def get_form(self, request, obj=None, **kwargs):
        kwargs["labels"] = {"is_superuser": "Administrateur", "is_active": "Compte actif", "last_login": "Dernière connexion"}
        kwargs["help_texts"] = {"is_superuser": "Tous les droits, y compris les Paramètres et les utilisateurs.",
                                "is_active": "Décochez pour bloquer la connexion sans supprimer le compte."}
        return super().get_form(request, obj, **kwargs)

    @admin.display(description="nom")
    def nom_complet(self, obj):
        return obj.get_full_name() or "–"

    @admin.display(description="rôle")
    def role(self, obj):
        from espaces.aiguillage import membre

        m = membre(obj)
        if m is not None:
            return f"Espace séparé · {m.espace}"
        return "Administrateur" if obj.is_superuser else "Utilisateur"

    @admin.display(description="droits")
    def resume_droits(self, obj):
        from espaces.aiguillage import membre

        if membre(obj) is not None:
            return "Tout, dans son espace (rien de vos données)"
        if obj.is_superuser:
            return "Tout"
        n = droits.niveaux(obj)
        lignes = [(droits.LIBELLES[c], "modification" if v == droits.MODIFICATION else "consultation") for c, v in n.items() if v]
        return format_html_join(", ", "{} ({})", lignes) if lignes else "Aucun accès"

    def save_model(self, request, obj, form, change):
        obj.is_staff = True  # indispensable pour se connecter à l'application
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        from espaces import aiguillage

        if aiguillage.membre(form.instance) is not None:
            # titulaire d'un espace séparé : tous les droits dans SON espace, jamais administrateur du site
            if form.instance.is_superuser:
                form.instance.is_superuser = False
                form.instance.save(update_fields=["is_superuser"])
            aiguillage.donner_tous_les_droits(form.instance)
        else:
            droits.appliquer(form.instance, {} if form.instance.is_superuser else form.choix_droits())
        from . import mode_simple

        if "mode_simplifie" in form.cleaned_data:
            mode_simple.regler(form.instance, form.cleaned_data["mode_simplifie"])
        if not change and form.cleaned_data.get("invitation"):
            from . import comptes

            parti, lien = comptes.envoyer_invitation(request, form.instance)
            comptes.annoncer_invitation(request, form.instance, parti, lien)

    def response_add(self, request, obj, post_url_continue=None):
        # pas de passage obligé par la fiche après création : retour à la liste
        from django.contrib.admin.options import ModelAdmin
        return ModelAdmin.response_add(self, request, obj, post_url_continue)


admin.site.unregister(User)
admin.site.register(User, UtilisateurAdmin)
admin.site.unregister(Group)  # les droits se règlent sur chaque utilisateur
