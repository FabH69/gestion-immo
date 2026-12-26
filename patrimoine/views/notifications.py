"""Paramètres › Notifications : activer les notifications sur le téléphone et choisir ce qu'on reçoit."""
import json

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .. import notifications
from ..models import AppareilNotification

BASE = notifications.BASE


@staff_member_required
def notifications_reglages(request):
    r = notifications.reglages(request.user, creer=True)
    permis = notifications.types_permis(request.user)
    if request.method == "POST":
        quoi = request.POST.get("action")
        if quoi == "reglages":
            r.actif = request.POST.get("actif") == "1"
            codes = {c for c, *_ in permis}
            r.types = ",".join(c for c in notifications.CODES if c in request.POST.getlist("types") and c in codes)
            try:
                heure = int(request.POST.get("heure", r.heure))
            except ValueError:
                heure = r.heure
            r.heure = heure if heure in notifications.HEURES else r.heure
            r.save(using=BASE)
            messages.success(request, "Notifications activées et enregistrées." if r.actif
                             else "Notifications coupées : vos appareils ne recevront plus rien (ils restent abonnés).")
        elif quoi == "essai":
            n = notifications.envoyer(request.user, "Kozilou : notification d'essai",
                                      "Les notifications marchent sur cet appareil 👍", url="/reglages/notifications/", tag="essai")
            if n:
                messages.success(request, f"Notification d'essai envoyée à {n} appareil{'s' if n > 1 else ''}.")
            else:
                messages.error(request, "Aucun appareil n'a reçu la notification. Activez-la d'abord sur votre téléphone (bouton ci-dessous).")
        elif quoi == "resume":
            if not notifications.envoyer_resume(request.user):
                messages.info(request, "Rien à signaler aujourd'hui dans les sujets cochés (ou aucun appareil abonné) : pas de notification.")
            else:
                messages.success(request, "Résumé du jour envoyé maintenant.")
        elif quoi == "retirer":
            AppareilNotification.objects.using(BASE).filter(utilisateur_id=request.user.pk, pk=request.POST.get("appareil")).delete()
            messages.success(request, "Appareil retiré : il ne recevra plus de notifications.")
        return redirect("notifications_reglages")

    publique, _ = notifications.cles()
    choisis = r.liste_types
    return render(request, "patrimoine/notifications.html", {
        **admin.site.each_context(request), "title": "Notifications", "reglages": r, "cle_publique": publique,
        "types": [{"code": c, "libelle": l, "detail": d, "coche": c in choisis} for c, l, _, d in permis],
        "heures": notifications.HEURES,
        "appareils": AppareilNotification.objects.using(BASE).filter(utilisateur_id=request.user.pk),
    })


@staff_member_required
@require_POST
def notifications_abonner(request):
    """Le navigateur envoie son abonnement (adresse d'envoi + clés) après l'accord de l'utilisateur."""
    try:
        donnees = json.loads(request.body or b"{}")
        endpoint, cles = donnees["endpoint"], donnees["keys"]
        p256dh, auth = cles["p256dh"], cles["auth"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False, "erreur": "Abonnement incomplet."}, status=400)
    if not str(endpoint).startswith("https://"):
        return JsonResponse({"ok": False, "erreur": "Adresse d'envoi refusée."}, status=400)
    nom = notifications.nom_appareil(request.META.get("HTTP_USER_AGENT"))
    AppareilNotification.objects.using(BASE).update_or_create(
        endpoint=endpoint, defaults={"utilisateur_id": request.user.pk, "p256dh": p256dh, "auth": auth, "nom": nom, "derniere_erreur": ""})
    r = notifications.reglages(request.user, creer=True)
    if not r.actif:
        r.actif = True
        r.save(using=BASE, update_fields=["actif"])
    n = notifications.envoyer(request.user, "Kozilou : notifications activées",
                              f"Cet appareil ({nom}) recevra vos notifications.", url="/reglages/notifications/", tag="essai")
    return JsonResponse({"ok": True, "nom": nom, "envoyee": bool(n)})


@never_cache
def service_worker(request):
    """Script qui reçoit les notifications sur le téléphone, servi à la racine pour couvrir toute l'appli."""
    script = """// Kozilou : notifications (Paramètres › Notifications)
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "Kozilou", {
    body: d.body || "", tag: d.tag || "kozilou", renotify: true, data: { url: d.url || "/admin/" },
    icon: "/static/patrimoine/icones/icone-192.png", badge: "/static/patrimoine/icones/icone-192.png",
  }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/admin/", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((fenetres) => {
    for (const f of fenetres) {
      if (f.url.startsWith(self.location.origin) && "focus" in f) { f.navigate(url); return f.focus(); }
    }
    return self.clients.openWindow(url);
  }));
});
"""
    reponse = HttpResponse(script, content_type="application/javascript; charset=utf-8")
    reponse["Service-Worker-Allowed"] = "/"
    return reponse
