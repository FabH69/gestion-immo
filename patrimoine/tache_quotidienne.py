"""Tâche quotidienne lancée par l'appli elle-même : sur un compte PythonAnywhere gratuit, il n'y a pas de tâche
planifiée. La première page ouverte par une personne connectée dans la journée (heure de Paris) lance, une fois la page
envoyée, ce que faisait deploiement/tache_quotidienne.sh : mails des rappels, calendriers .ics, synchro des banques.

- Une seule fois par jour : la ligne ExecutionTache « quotidienne » est prise par une mise à jour conditionnelle
  (jour < aujourd'hui), donc deux pages ouvertes en même temps ne la lancent pas deux fois.
- La page n'attend pas : le travail se fait quand la réponse est déjà partie (fermeture de la réponse).
- Une étape en erreur est notée dans le compte rendu et n'empêche ni les suivantes ni la page."""
import io
import logging

from django.conf import settings
from django.core.management import call_command
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

CODE = "quotidienne"
ETAPES = [("envois_automatiques", "Envois automatiques (quittances, relances…)"), ("rappels_par_mail", "Mails des rappels"), ("synchroniser_calendriers", "Calendriers .ics (courte durée)"),
          ("synchroniser_banques", "Synchro des comptes bancaires"),
          ("relever_factures_recues", "Factures reçues (plateforme agréée)"), ("recuperer_irl", "Indices IRL (Insee)"),
          ("envoyer_notifications", "Notifications sur le téléphone (résumé du jour)"),
          ("relancer_signatures", "Relances des signatures électroniques"),
          ("appliquer_changements_exploitation", "Changements de mode d'exploitation datés (courte durée / bail)")]
journal = logging.getLogger(__name__)


def prendre(aujourdhui=None):
    """True si cet appel a pris la tâche du jour (personne d'autre ne l'a lancée aujourd'hui)."""
    from .models import ExecutionTache

    aujourdhui = aujourdhui or timezone.localdate()
    ExecutionTache.objects.get_or_create(code=CODE)
    with transaction.atomic():
        pris = (ExecutionTache.objects.filter(code=CODE).filter(Q(jour__isnull=True) | Q(jour__lt=aujourdhui))
                .update(jour=aujourdhui, debut=timezone.now(), fin=None))
    return pris == 1


def lancer():
    """Exécute les étapes et garde le compte rendu (une ligne par étape)."""
    from .models import ExecutionTache

    lignes = []
    for commande, libelle in ETAPES:
        sortie = io.StringIO()
        try:
            call_command(commande, stdout=sortie, stderr=sortie)
        except Exception as e:  # noqa: BLE001 — une étape ratée n'empêche pas les suivantes
            journal.exception("Tâche quotidienne : %s", commande)
            lignes.append(f"{libelle} : ERREUR {e.__class__.__name__} : {e}")
        else:
            texte = " / ".join(l for l in sortie.getvalue().splitlines() if l.strip())
            lignes.append(f"{libelle} : {texte or 'rien à faire'}")
    ExecutionTache.objects.filter(code=CODE).update(fin=timezone.now(), resultat="\n".join(lignes)[:5000])
    return lignes


_vu_le = {}  # par base : jour où ce processus a déjà vu la tâche prise (pas d'écriture dans la base à chaque page)


def si_necessaire():
    """À appeler quand la page est partie : lance la tâche si elle n'a pas encore tourné aujourd'hui."""
    from . import base_essai

    aujourdhui, base = timezone.localdate(), base_essai.active()
    if _vu_le.get(base) == aujourdhui:
        return
    pris = prendre(aujourdhui)
    _vu_le[base] = aujourdhui  # prise par ce processus ou par un autre : plus rien à vérifier aujourd'hui
    if pris:
        lancer()


class TacheQuotidienneMiddleware:
    """Première page de la journée ouverte par une personne connectée : la tâche quotidienne tourne après l'envoi."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if (getattr(settings, "TACHE_QUOTIDIENNE_AUTO", True) and user is not None and user.is_authenticated
                and user.is_staff and not getattr(request, "base_essai", False)):
            closers = getattr(response, "_resource_closers", None)
            if closers is not None:
                # exécuté à la fermeture de la réponse : la page est déjà affichée. La base de la page (espace séparé
                # compris) est notée maintenant : à la fermeture, la requête a déjà rendu la main.
                from . import base_essai

                base = base_essai.active()
                closers.append(lambda: _dans(base))
        return response


def _dans(base):
    from . import base_essai

    with base_essai.utiliser(base):
        _sans_erreur()


def _sans_erreur():
    try:
        si_necessaire()
    except Exception:  # ne doit jamais casser l'application
        journal.exception("Tâche quotidienne impossible")
