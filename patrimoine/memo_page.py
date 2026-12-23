"""Calculs gardés le temps d'une page : une même page (Mes dossiers, Revue des comptes, accueil…) refait souvent le même
calcul pour le même bien et la même année (loyers de la 2072, montants d'un bien…). Pendant l'affichage d'une page (GET),
le premier résultat est gardé et réutilisé ; il est oublié à la fin de la page et dès qu'une donnée est enregistrée ou
supprimée (signal post_save / post_delete / m2m_changed), donc jamais un chiffre périmé.

Hors d'une page (commandes, tâche quotidienne, envoi de formulaire POST) rien n'est gardé : le calcul est refait à chaque
appel, comme avant."""
import contextlib
import contextvars
import copy
import functools

from django.db.models.signals import m2m_changed, post_delete, post_save

_memo = contextvars.ContextVar("memo_page", default=None)


def _cle(valeur):
    pk = getattr(valeur, "pk", None)
    if pk is not None and hasattr(valeur, "_meta"):
        return (valeur._meta.label, pk)
    return valeur


def par_page(fonction=None, *, hors_cle=()):
    """Décorateur : résultat gardé pendant la page en cours (copie rendue à chaque appel, l'appelant peut la modifier).
    hors_cle : arguments nommés qui ne comptent pas dans la clé (déjà résumés par les autres arguments)."""
    if fonction is None:
        return lambda f: par_page(f, hors_cle=hors_cle)

    @functools.wraps(fonction)
    def enveloppe(*args, **kwargs):
        memo = _memo.get()
        if memo is None:
            return fonction(*args, **kwargs)
        from . import base_essai

        try:
            cle = (fonction.__module__, fonction.__qualname__, base_essai.active(), tuple(_cle(a) for a in args),
                   tuple(sorted((k, _cle(v)) for k, v in kwargs.items() if k not in hors_cle)))
            hash(cle)
        except TypeError:  # argument non hachable : pas de mémoire
            return fonction(*args, **kwargs)
        if cle not in memo:
            memo[cle] = fonction(*args, **kwargs)
        return _copie(memo[cle])
    return enveloppe


def partage(cle, fabrique):
    """Données lues une fois pour toute la page (pas de copie : à lire seulement). Hors d'une page : None, l'appelant
    fait sa requête habituelle."""
    memo = _memo.get()
    if memo is None:
        return None
    from . import base_essai

    cle = ("partage", base_essai.active(), cle)
    if cle not in memo:
        memo[cle] = fabrique()
    return memo[cle]


def _copie(valeur):
    """Copie des listes et dictionnaires (les objets de la base, eux, sont partagés)."""
    if isinstance(valeur, list):
        return [_copie(v) for v in valeur]
    if isinstance(valeur, dict):
        nouveau = copy.copy(valeur)  # garde le type (defaultdict…)
        for k, v in valeur.items():
            nouveau[k] = _copie(v)
        return nouveau
    if isinstance(valeur, tuple):
        return tuple(_copie(v) for v in valeur)
    return valeur


def oublier(**kwargs):
    memo = _memo.get()
    if memo:
        memo.clear()


for _signal in (post_save, post_delete, m2m_changed):
    _signal.connect(oublier, dispatch_uid=f"memo_page_{id(_signal)}")


@contextlib.contextmanager
def calcul():
    """Mémoire active le temps d'un calcul hors page (commande, contrôle) ; réutilise celle de la page s'il y en a une."""
    if _memo.get() is not None:
        yield
        return
    jeton = _memo.set({})
    try:
        yield
    finally:
        _memo.reset(jeton)


class MemoPageMiddleware:
    """Active la mémoire pendant l'affichage d'une page (GET ou HEAD seulement)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in ("GET", "HEAD"):
            return self.get_response(request)
        jeton = _memo.set({})
        try:
            return self.get_response(request)
        finally:
            _memo.reset(jeton)
