"""Protection de la page de connexion : après 5 mots de passe faux en 15 minutes depuis la même adresse IP,
cette adresse ne peut plus essayer pendant 15 minutes (contre les robots qui testent des mots de passe)."""
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.cache import cache
from django.dispatch import receiver
from django.http import HttpResponse

ESSAIS_MAX = 5
DUREE = 15 * 60
CHEMINS = ("/admin/login/",)


def adresse_ip(request):
    if request is None:
        return ""
    # derrière Caddy (VPS) ou le proxy de PythonAnywhere : la vraie adresse est la dernière ajoutée par le proxy
    transmis = [x.strip() for x in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if x.strip()]
    return transmis[-1] if transmis else request.META.get("REMOTE_ADDR", "")


def _cle(ip):
    return f"connexion-echecs:{ip}"


@receiver(user_login_failed)
def noter_echec(sender, credentials=None, request=None, **kwargs):
    ip = adresse_ip(request)
    if ip:
        cache.set(_cle(ip), cache.get(_cle(ip), 0) + 1, DUREE)


@receiver(user_logged_in)
def effacer_echecs(sender, request=None, user=None, **kwargs):
    ip = adresse_ip(request)
    if ip:
        cache.delete(_cle(ip))


class ConnexionProtegeeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST" and request.path in CHEMINS and cache.get(_cle(adresse_ip(request)), 0) >= ESSAIS_MAX:
            return HttpResponse("Trop de mots de passe faux : réessayez dans 15 minutes.", status=429,
                                content_type="text/plain; charset=utf-8")
        return self.get_response(request)
