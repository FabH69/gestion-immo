"""Outil des tests du relevé de banque (pas un module de tests).

La page du relevé ne porte plus les fenêtres « Choisir » / « Changer » de chaque ligne : elles sont chargées au clic
(?fenetre=<ligne>&action=…), sinon la page pesait plusieurs Mo. Pour les tests qui lisent le contenu de ces fenêtres,
ClientReleve les charge comme le ferait le navigateur et les ajoute à la fin de la page."""
import re
from urllib.parse import parse_qsl, urlencode

from django.test import Client

PAGE = "/loyers/releve-de-banque/"


class ClientReleve(Client):
    def get(self, path, data=None, follow=False, secure=False, **extra):
        r = super().get(path, data, follow=follow, secure=secure, **extra)
        req = getattr(r, "wsgi_request", None)
        if req is None or req.path != PAGE or "fenetre" in req.GET or r.status_code != 200:
            return r
        html = r.content.decode()
        params = [(k, v) for k, v in parse_qsl(req.META.get("QUERY_STRING", ""), keep_blank_values=True)]
        ajouts = []
        for pk, action in dict.fromkeys(re.findall(r'data-fenetre="choix-(\d+)-(\w+)"', html)):
            if f'id="choix-{pk}-{action}"' in html:
                continue  # fenêtre déjà dans la page (ligne en erreur)
            f = super().get(PAGE + "?" + urlencode(params + [("fenetre", pk), ("action", action)]))
            if f.status_code == 200:
                ajouts.append(f.content.decode())
        if ajouts:
            r.content = (html + "".join(ajouts)).encode()
        return r
