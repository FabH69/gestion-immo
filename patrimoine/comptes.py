"""Comptes utilisateurs : « Mot de passe oublié ? » et invitation par mail.

- Mot de passe oublié : depuis la page de connexion, la personne tape son adresse mail ; si un compte actif l'utilise,
  elle reçoit un lien (valable 24 heures, une seule fois) pour choisir un nouveau mot de passe. La page répond la même
  chose que l'adresse existe ou non (on ne révèle pas qui a un compte). 5 demandes par heure au plus depuis une même
  adresse internet, 3 par heure au plus pour une même adresse mail.
- Invitation : en créant un utilisateur (Paramètres › Utilisateurs), l'administrateur peut cocher « Envoyer une
  invitation par mail » au lieu de taper un mot de passe. La personne reçoit un lien (valable 7 jours) pour choisir
  elle-même son mot de passe ; elle est ensuite connectée directement. L'action « Envoyer un lien pour choisir son
  mot de passe » de la liste des utilisateurs renvoie ce mail (invitation perdue, mot de passe à refaire…).

Les deux liens ne servent qu'une fois : dès que le mot de passe change, ils ne marchent plus (jeton Django lié au
mot de passe et à la dernière connexion). Les mails partent comme les autres (mails.envoyer : Brevo sur le VPS).
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.tokens import PasswordResetTokenGenerator, default_token_generator
from django.core.cache import cache
from django.http import HttpResponseRedirect
from django.urls import reverse, reverse_lazy
from django.utils.crypto import constant_time_compare
from django.utils.encoding import force_bytes
from django.utils.html import escape
from django.utils.http import base36_to_int, urlsafe_base64_encode

from . import mails
from .connexion_protegee import adresse_ip

DUREE_LIEN_OUBLI = timedelta(hours=24)  # aussi PASSWORD_RESET_TIMEOUT dans config/settings.py
DUREE_INVITATION = timedelta(days=7)
DEMANDES_PAR_IP = 5
DEMANDES_PAR_MAIL = 3
FENETRE_DEMANDES = 3600


class JetonInvitation(PasswordResetTokenGenerator):
    """Comme le jeton « mot de passe oublié », mais valable 7 jours et distinct de lui (sel différent)."""

    key_salt = "patrimoine.comptes.JetonInvitation"

    def check_token(self, user, token):
        if not (user and token):
            return False
        try:
            ts_b36, _ = token.split("-")
            ts = base36_to_int(ts_b36)
        except ValueError:
            return False
        for secret in [self.secret, *self.secret_fallbacks]:
            if constant_time_compare(self._make_token_with_timestamp(user, ts, secret), token):
                break
        else:
            return False
        return (self._num_seconds(self._now()) - ts) <= DUREE_INVITATION.total_seconds()


jeton_invitation = JetonInvitation()


def _lien(request, nom, user, generateur):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    return request.build_absolute_uri(reverse(nom, args=[uid, generateur.make_token(user)]))


def _html(paragraphes, bouton, lien, fin):
    corps = "".join(f"<p>{escape(p)}</p>" for p in paragraphes)
    return f"""<!doctype html><html lang="fr"><body style="font-family:Arial,Helvetica,sans-serif;font-size:15px;color:#222;line-height:1.5">
{corps}
<p style="margin:24px 0"><a href="{escape(lien)}" style="background:#13293D;color:#fff;padding:12px 22px;border-radius:6px;text-decoration:none;font-weight:bold">{escape(bouton)}</a></p>
<p style="font-size:13px;color:#555">Si le bouton ne fonctionne pas, copiez ce lien dans votre navigateur :<br><a href="{escape(lien)}">{escape(lien)}</a></p>
{"".join(f"<p>{escape(p)}</p>" for p in fin)}
<p>L'équipe Kozilou</p>
</body></html>"""


def _texte(paragraphes, lien, fin):
    return "\n\n".join([*paragraphes, lien, *fin, "L'équipe Kozilou"])


def _bonjour(user):
    return f"Bonjour {user.first_name}," if user.first_name else "Bonjour,"


# ---------- mot de passe oublié ----------

def mail_oubli(user, lien):
    paragraphes = [_bonjour(user),
                   "Vous avez demandé à changer le mot de passe de votre compte Kozilou "
                   f"(identifiant : {user.get_username()}). Cliquez sur le bouton ci-dessous pour en choisir un nouveau :"]
    fin = ["Ce lien est valable 24 heures et ne sert qu'une fois.",
           "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message : votre mot de passe actuel reste valable."]
    return ("Kozilou – choisir un nouveau mot de passe", _texte(paragraphes, lien, fin),
            _html(paragraphes, "Choisir un nouveau mot de passe", lien, fin))


def _trop_de_demandes(cle, maximum):
    n = cache.get(cle, 0)
    if n >= maximum:
        return True
    cache.set(cle, n + 1, FENETRE_DEMANDES)
    return False


class MotDePasseOublieForm(PasswordResetForm):
    def get_users(self, email):
        # comptes actifs avec cette adresse, y compris une invitation pas encore utilisée (pas encore de mot de passe)
        modele = get_user_model()
        champ = modele.get_email_field_name()
        return [u for u in modele._default_manager.filter(**{f"{champ}__iexact": email, "is_active": True})
                if getattr(u, champ).casefold() == email.casefold()]

    def save(self, request=None, **kwargs):
        email = self.cleaned_data["email"]
        if _trop_de_demandes(f"oubli-ip:{adresse_ip(request)}", DEMANDES_PAR_IP) or \
                _trop_de_demandes(f"oubli-mail:{email.casefold()}", DEMANDES_PAR_MAIL):
            return
        for user in self.get_users(email):
            sujet, texte, html = mail_oubli(user, _lien(request, "password_reset_confirm", user, default_token_generator))
            mails.envoyer([getattr(user, get_user_model().get_email_field_name())], sujet, texte, html=html)


class AvecContexteAdmin:
    """Pages hors administration qui reprennent son habillage (titre du site, styles), comme la page de connexion."""

    def get_context_data(self, **kwargs):
        from django.contrib import admin

        return {**admin.site.each_context(self.request), **super().get_context_data(**kwargs)}


class MotDePasseOublieView(AvecContexteAdmin, auth_views.PasswordResetView):
    form_class = MotDePasseOublieForm
    success_url = reverse_lazy("password_reset_done")

    def form_valid(self, form):
        form.save(request=self.request)
        return HttpResponseRedirect(self.get_success_url())


class MotDePasseOublieEnvoyeView(AvecContexteAdmin, auth_views.PasswordResetDoneView):
    pass


class NouveauMotDePasseView(AvecContexteAdmin, auth_views.PasswordResetConfirmView):
    success_url = reverse_lazy("password_reset_complete")


class NouveauMotDePasseFaitView(AvecContexteAdmin, auth_views.PasswordResetCompleteView):
    pass


# ---------- invitation ----------

def mail_invitation(user, lien, invite_par=""):
    par = f"{invite_par} vous invite" if invite_par else "Vous êtes invité"
    paragraphes = [_bonjour(user),
                   f"{par} à utiliser Kozilou, l'appli de gestion locative. Votre identifiant est : {user.get_username()}.",
                   "Pour activer votre compte, choisissez votre mot de passe :"]
    fin = ["Ce lien est valable 7 jours et ne sert qu'une fois. S'il a expiré, utilisez « Mot de passe oublié ? » "
           "sur la page de connexion, ou demandez une nouvelle invitation.",
           "Si vous ne vous attendiez pas à ce message, ignorez-le simplement."]
    return ("Kozilou – votre invitation", _texte(paragraphes, lien, fin),
            _html(paragraphes, "Choisir mon mot de passe", lien, fin))


def envoyer_invitation(request, user):
    """Envoie le lien d'invitation ; renvoie (parti, lien). Si le mail ne part pas, l'administrateur peut copier le lien."""
    lien = _lien(request, "invitation_confirmer", user, jeton_invitation)
    invite_par = request.user.get_full_name() if request.user.is_authenticated else ""
    sujet, texte, html = mail_invitation(user, lien, invite_par)
    parti = bool(user.email) and mails.envoyer([user.email], sujet, texte, html=html)
    return parti, lien


def annoncer_invitation(request, user, parti, lien):
    if parti:
        messages.success(request, f"Invitation envoyée à {user.email} : le lien est valable 7 jours.")
    else:
        messages.warning(request, f"Le mail d'invitation n'a pas pu partir (adresse mail ou réglage Paramètres › Mails). "
                                  f"Vous pouvez transmettre ce lien à {user.get_username()} vous-même, il est valable 7 jours : {lien}")


class InvitationView(AvecContexteAdmin, auth_views.PasswordResetConfirmView):
    """La personne invitée choisit son mot de passe, puis elle est connectée et arrive sur l'accueil (guide de démarrage)."""

    token_generator = jeton_invitation
    template_name = "registration/invitation_confirmer.html"
    post_reset_login = True
    success_url = reverse_lazy("admin:index")
    title = "Bienvenue sur Kozilou"

    def form_valid(self, form):
        reponse = super().form_valid(form)
        if not form.user.is_staff:  # indispensable pour entrer dans l'appli
            form.user.is_staff = True
            form.user.save(update_fields=["is_staff"])
        messages.success(self.request, "Votre mot de passe est enregistré. Bienvenue !")
        return reponse
