"""Dossier comptable en cours : le dernier dossier de Ma comptabilité ouvert (page du dossier, un de ses onglets ou une
page filtrée ?dossier=…) est garde en session. Les pages de comptabilité hors dossier (contrôle du solde, prévision,
déclarations…) ajoutent alors ce dossier dans leur fil d'Ariane (et leur lien « ← … » de bas de page) : on revient au
dossier sur lequel on travaille sans repasser par Mes dossiers. Ouvrir Ma comptabilité › Mes dossiers l'oublie."""
from django.urls import reverse

CLE = "dossier_en_cours"


class DossierEnCoursMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method != "GET" or not hasattr(request, "session") or not getattr(request, "user", None) \
                or not request.user.is_authenticated:
            return None
        match = getattr(request, "resolver_match", None)
        nom = match.url_name if match else ""
        if nom == "compta_accueil":
            request.session.pop(CLE, None)
            return None
        code = view_kwargs.get("code") if request.path.startswith("/comptabilite/dossier/") else None
        code = code or request.GET.get("dossier", "")
        if code and code != (request.session.get(CLE) or {}).get("code"):
            from . import dossiers

            try:
                d = dossiers.trouver(code)
            except Exception:  # base pas prête (migration) : on ne garde rien
                d = None
            if d:
                request.session[CLE] = {"code": d["code"], "titre": d["titre"]}
        return None


def contexte(request):
    """{{ dossier_en_cours.titre }} / {{ dossier_en_cours.url }} (avec l'année fiscale choisie), ou rien."""
    session = getattr(request, "session", None)
    garde = session.get(CLE) if session is not None else None
    if not garde:
        return {}
    url = reverse("dossier_compta", args=[garde["code"]])
    annee = session.get("annee_fiscale")
    if isinstance(annee, int):
        url += f"?annee={annee}"
    return {"dossier_en_cours": {"code": garde["code"], "titre": garde["titre"], "url": url}}
