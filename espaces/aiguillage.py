"""Aiguillage vers le fichier de base de l'espace de la personne connectée.

S'appuie sur le routeur de la base de test (patrimoine/base_essai.py) : la base « active » est une variable de
contexte, posée pour toute la requête. Ici on la pose sur le fichier de l'espace du compte connecté.

Règles de sûreté :
- un compte membre d'un espace ne travaille JAMAIS dans la base principale ni dans la base de test ;
- une adresse publique (lien de candidature) peut porter /e/<n>/ devant elle : seules les pages listées dans
  PAGES_PUBLIQUES l'acceptent, et la page ne montre que ce que son jeton secret ouvre ;
- les écrans communs à tout le site (sauvegardes complètes, comptes, mode test, blog) sont fermés aux espaces.
"""
import contextvars
import logging
import shutil
import threading
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

journal = logging.getLogger(__name__)
PRINCIPAL = "default"
PREFIXE = "espace_"
PAGES_PUBLIQUES = {"candidature_publique", "candidature_bail", "signature_publique", "signature_document"}
# écrans réservés à l'administrateur du site (espace principal) : ils touchent à tout le site
ECRANS_DU_SITE = {"sauvegardes", "telecharger_sauvegarde", "essai_entrer", "essai_reinitialiser", "essai_demo", "essai_sortir",
                  "lien_inscription", "indexation_google"}
CHEMINS_DU_SITE = ("/admin/auth/", "/admin/blog/", "/admin/espaces/", "/admin/sessions/")

# titulaire de l'espace ouvert pendant cette requête ou cette tâche (id du compte), pour les droits « administrateur »
_titulaire = contextvars.ContextVar("titulaire_espace", default=None)
_verrou = threading.Lock()
_a_jour = set()  # alias dont ce processus a vérifié les mises à jour (migrations)
_tables_pretes = False
MODELE = "modele"  # le modèle vierge a son propre dossier de fichiers (modèles Word…), recopié dans chaque nouvel espace


def tables_pretes():
    """Les tables des espaces existent-elles dans la base principale ? Non pendant une mise à jour, entre le nouveau
    code et ses migrations (sauvegarde d'avant mise à jour, redémarrage du service) : il n'y a alors encore aucun
    espace, tout le monde travaille dans l'espace principal comme avant."""
    global _tables_pretes
    if not _tables_pretes:
        from django.db import connections

        from .models import Espace, LienInscription, Membre

        try:
            existantes = set(connections[PRINCIPAL].introspection.table_names())
        except Exception:
            return False
        _tables_pretes = {m._meta.db_table for m in (Espace, Membre, LienInscription)} <= existantes
    return _tables_pretes


def dossier():
    d = Path(getattr(settings, "ESPACES_ROOT", settings.BASE_DIR / "donnees-espaces"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def fichier(espace_id):
    return dossier() / f"espace-{int(espace_id)}.sqlite3"


def alias(espace_id):
    return f"{PREFIXE}{int(espace_id)}"


def id_de(alias_base):
    """Numéro de l'espace d'un alias de base, ou None (base principale, base de test)."""
    if alias_base and alias_base.startswith(PREFIXE):
        reste = alias_base[len(PREFIXE):]
        return MODELE if reste == MODELE else int(reste)
    return None


def actif():
    """Numéro de l'espace ouvert (None = espace principal ou base de test)."""
    from patrimoine import base_essai

    return id_de(base_essai.active())


def principal():
    return actif() is None


def titulaire_actif():
    return _titulaire.get()


# ---------- bases ----------

def _declarer(espace_id):
    """Ajoute la connexion au fichier de l'espace (une fois par processus)."""
    from django.db import connections

    nom = alias(espace_id)
    if nom not in connections.settings:
        reglage = dict(connections.settings[PRINCIPAL])
        reglage["NAME"] = str(fichier(espace_id))
        reglage["TEST"] = {**reglage.get("TEST", {}), "NAME": str(fichier(espace_id))}
        connections.settings[nom] = reglage
    return nom


def _migrer(nom):
    from django.core.management import call_command

    from patrimoine import base_essai

    with base_essai.utiliser(nom):
        call_command("migrate", database=nom, interactive=False, verbosity=0)


def _modele_vierge():
    return dossier() / "modele-vierge.sqlite3"


def brancher(espace_id, verifier=True):
    """Rend l'alias de base de l'espace, prêt à servir (fichier créé et mis à jour si besoin)."""
    from django.db import connections

    nom = _declarer(espace_id)
    if not verifier or nom in _a_jour:
        return nom
    with _verrou:
        if nom in _a_jour:
            return nom
        if not fichier(espace_id).exists():
            raise LookupError(f"Fichier de l'espace {espace_id} introuvable")
        from django.db.migrations.executor import MigrationExecutor

        executeur = MigrationExecutor(connections[nom])
        if executeur.migration_plan(executeur.loader.graph.leaf_nodes()):
            _migrer(nom)
        _a_jour.add(nom)
    return nom


def preparer_modele():
    """(Re)fait le modèle vierge à jour : la création d'un espace devient une simple copie (sinon ~15 s)."""
    from django.db import connections

    from .stockage import dossier_espace

    modele = _modele_vierge()
    provisoire = modele.with_suffix(".tmp")
    provisoire.unlink(missing_ok=True)
    shutil.rmtree(Path(dossier_espace(MODELE, "media")).parent, ignore_errors=True)  # fichiers écrits par les migrations
    nom = PREFIXE + MODELE
    reglage = dict(connections.settings[PRINCIPAL])
    reglage["NAME"] = str(provisoire)
    reglage["TEST"] = {**reglage.get("TEST", {}), "NAME": str(provisoire)}
    connections.settings[nom] = reglage
    try:
        _migrer(nom)
    finally:
        connections[nom].close()
    provisoire.replace(modele)
    return modele


def creer_fichier(espace_id):
    """Crée le fichier vierge d'un nouvel espace (copie du modèle vierge, puis mises à jour)."""
    from django.db import connections

    from .stockage import dossier_espace

    cible = fichier(espace_id)
    if cible.exists():
        raise FileExistsError(cible)
    nom = _declarer(espace_id)
    modele = _modele_vierge()
    if not modele.exists():
        preparer_modele()  # premier espace : ~15 s, les suivants sont une simple copie
    shutil.copyfile(modele, cible)
    # les fiches recopiées (modèles de bail Word…) citent des fichiers écrits dans le dossier du modèle
    for sorte in ("media", "prive"):
        source = Path(dossier_espace(MODELE, sorte))
        if source.exists():
            shutil.copytree(source, dossier_espace(espace_id, sorte), dirs_exist_ok=True)
    _migrer(nom)  # mises à jour arrivées depuis la préparation du modèle
    connections[nom].close()
    _a_jour.add(nom)
    return nom


def tous_les_alias():
    """Alias des espaces actifs dont le fichier existe (pour les tâches de nuit)."""
    from .models import Espace

    if not tables_pretes():
        return []
    noms = []
    for e in Espace.objects.using(PRINCIPAL).filter(actif=True).order_by("pk"):
        if fichier(e.pk).exists():
            noms.append(brancher(e.pk))
    return noms


@contextmanager
def ouvrir(alias_base, titulaire_id=None):
    """Travaille dans la base donnée (et, pour les droits, au nom de son titulaire)."""
    from patrimoine import base_essai

    jeton = _titulaire.set(titulaire_id)
    try:
        with base_essai.utiliser(alias_base):
            yield
    finally:
        _titulaire.reset(jeton)


def titulaire_de(espace_id):
    from .models import Membre

    m = Membre.objects.using(PRINCIPAL).filter(espace_id=espace_id, role=Membre.TITULAIRE).order_by("pk").first()
    return m.utilisateur_id if m else None


@contextmanager
def espace_de(user):
    """Ouvre la base de l'espace du compte (rien à faire pour un compte de l'espace principal)."""
    m = membre(user)
    if m is None:
        with ouvrir(PRINCIPAL):
            yield
        return
    with ouvrir(brancher(m.espace_id), user.pk if m.role == m.TITULAIRE else None):
        yield


def membre(user):
    from .models import Membre

    if user is None or not getattr(user, "pk", None) or not tables_pretes():
        return None
    cache = getattr(user, "_membre_espace_cache", False)
    if cache is not False:
        return cache
    m = Membre.objects.using(PRINCIPAL).select_related("espace").filter(utilisateur_id=user.pk).first()
    try:
        user._membre_espace_cache = m
    except AttributeError:
        pass
    return m


def utilisateurs_de_l_espace(qs=None):
    """Comptes qui travaillent dans l'espace ouvert (notifications, résumés…)."""
    from django.contrib.auth.models import User

    from .models import Membre

    qs = qs if qs is not None else User.objects.using(PRINCIPAL).all()
    e = actif()
    if not tables_pretes():
        return qs
    if e is None:
        return qs.exclude(pk__in=Membre.objects.using(PRINCIPAL).values("utilisateur_id"))
    return qs.filter(pk__in=Membre.objects.using(PRINCIPAL).filter(espace_id=e).values("utilisateur_id"))


def copier_compte(user, nom):
    """Recopie le compte dans la base de l'espace (même numéro) : les fiches qui citent « qui a fait quoi » en ont besoin."""
    from django.contrib.auth.models import User

    champs = ["username", "password", "first_name", "last_name", "email", "is_staff", "is_active", "date_joined"]
    User.objects.using(nom).update_or_create(id=user.pk, defaults={**{c: getattr(user, c) for c in champs}, "is_superuser": False})


def donner_tous_les_droits(user):
    """Le titulaire a tous les droits dans son espace : toutes les permissions des tables d'un espace."""
    from django.contrib.auth.models import Permission

    from patrimoine import base_essai

    applis = base_essai.APPLIS_SUIVIES - {"admin", "contenttypes"}
    user.user_permissions.set(Permission.objects.using(PRINCIPAL).filter(content_type__app_label__in=applis))


def creer_espace(user, nom):
    """Nouvel espace vide dont le compte est titulaire. Rend l'Espace."""
    from .models import Espace, Membre

    if membre(user) is not None:
        raise ValueError("Ce compte a déjà un espace.")
    if not user.is_staff:
        user.is_staff = True
    user.is_superuser = False
    user.save(using=PRINCIPAL)
    espace = Espace.objects.using(PRINCIPAL).create(nom=nom or f"Espace de {user.get_full_name() or user.username}")
    try:
        nom_base = creer_fichier(espace.pk)
    except Exception:
        espace.delete(using=PRINCIPAL)
        raise
    Membre.objects.using(PRINCIPAL).create(utilisateur=user, espace=espace, role=Membre.TITULAIRE)
    donner_tous_les_droits(user)
    copier_compte(user, nom_base)
    if hasattr(user, "_membre_espace_cache"):
        del user._membre_espace_cache
    journal.info("Espace %s créé pour %s", espace.pk, user.username)
    return espace


class EspaceMiddleware:
    """Juste après l'authentification : ouvre la base de l'espace de la personne connectée pour toute la requête."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.http import Http404, HttpResponseNotFound
        from django.urls import get_script_prefix, set_script_prefix

        request.espace = None
        request.espace_public = None
        # adresse publique /e/<n>/… : lien de candidature d'un espace, sans connexion
        chemin = request.path_info
        if chemin.startswith("/e/"):
            morceaux = chemin.split("/", 3)  # ["", "e", "<n>", "reste"]
            if len(morceaux) < 4 or not morceaux[2].isdigit():
                return HttpResponseNotFound()
            from .models import Espace

            if not tables_pretes():
                return HttpResponseNotFound()

            e = Espace.objects.using(PRINCIPAL).filter(pk=int(morceaux[2]), actif=True).first()
            if e is None or not fichier(e.pk).exists():
                return HttpResponseNotFound()
            request.espace_public = e
            request.path_info = "/" + morceaux[3]
            avant = get_script_prefix()
            set_script_prefix(f"{avant.rstrip('/')}/e/{e.pk}/")
            try:
                with ouvrir(brancher(e.pk)):
                    return self.get_response(request)
            except Http404:
                return HttpResponseNotFound()
            finally:
                set_script_prefix(avant)

        user = getattr(request, "user", None)
        m = membre(user) if user is not None and user.is_authenticated else None
        if m is None:
            return self.get_response(request)
        if not m.espace.actif:
            from django.contrib.auth import logout

            logout(request)
            return self.get_response(request)
        request.espace = m.espace
        request.base_essai = False  # le mode test n'existe pas dans un espace
        nom = brancher(m.espace_id)
        with ouvrir(nom, user.pk if m.role == m.TITULAIRE else None):
            response = self.get_response(request)
        return response

    def process_view(self, request, vue, args, kwargs):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404

        match = request.resolver_match
        if getattr(request, "espace_public", None) is not None:
            if match is None or match.url_name not in PAGES_PUBLIQUES:
                raise Http404
            return None
        if getattr(request, "espace", None) is None:
            return None
        if (match is not None and match.url_name in ECRANS_DU_SITE) or request.path.startswith(CHEMINS_DU_SITE):
            raise PermissionDenied("Réservé à l'administrateur du site.")
        return None


def contexte(request):
    e = getattr(request, "espace", None)
    return {"espace_actuel": e, "espace_principal": e is None}
