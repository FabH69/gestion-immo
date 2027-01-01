"""Écrans des locataires, baux, garants et états des lieux."""
from decimal import Decimal
from urllib.parse import quote

from django import forms
from django.forms.models import BaseInlineFormSet
from django.contrib import admin, messages
from django.db.models import Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.safestring import mark_safe

from ..models.location import ENVOIS_BAIL
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from ..models import (
    DocumentLocataire,
    DocumentAnnexe,
    ModeleDocument,
    mois_depot_maximum,
    Bail,
    IndiceIRL,
    Lot,
    Garant,
    EtatDesLieux,
    PhotoEDL,
    MouvementDepot,
    Locataire,
    JournalFait,
)
from .. import fiches
from .communs import LotsALouerMixin
from .fiche import FicheMixin

# Série officielle de l'indice de référence des loyers (IRL), lien raccourci de la rubrique « Révision annuelle et rappels »
IRL_INSEE_URL = "https://www.insee.fr/fr/statistiques/serie/001515333"


class GarantInline(admin.StackedInline):
    model = Garant
    extra = 0
    classes = ["fiche-compacte"]

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        champs = formset.form.base_fields
        if "date_naissance" in champs:
            champs["date_naissance"].widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
        return formset
    fields = [("civilite", "prenom", "nom"), ("date_naissance", "lieu_naissance"), "adresse_rue", ("code_postal", "ville"),
              ("email", "telephone"), ("lien", "profession", "revenus_mensuels"), ("piece_identite_numero", "piece_identite_fichier"),
              ("type_caution", "montant_max", "duree_mois"), "acte"]
    readonly_fields = ["acte"]

    @admin.display(description="acte de cautionnement")
    def acte(self, obj):
        if obj.pk and obj.bail_id:
            url = reverse("acte_cautionnement", args=[obj.pk])
            return format_html('Acte de cautionnement : <a href="{}">Word</a> · <a href="{}?format=pdf" target="_blank">PDF</a>', url, url)
        return "Disponible une fois le garant enregistré et rattaché à un bail."


CHAMPS_GARANT_REPRIS = ["locataire", "civilite", "prenom", "nom", "date_naissance", "lieu_naissance", "adresse_rue", "code_postal", "ville", "email",
                        "telephone", "lien", "profession", "revenus_mensuels", "piece_identite_numero"]


def garants_a_reprendre(request):
    """Bail en création ouvert depuis une candidature (?locataires=) : garants du dossier, pas encore sur un bail."""
    if request.method != "GET":
        return []
    ids = [i for i in request.GET.get("locataires", "").split(",") if i.isdigit()]
    return list(Garant.objects.filter(locataire_id__in=ids, bail__isnull=True)) if ids else []


class GarantsDuBailFormSet(BaseInlineFormSet):
    """« Locataire garanti » laissé vide (champ masqué quand le bail n'a qu'un locataire) : c'est le locataire du bail.
    En colocation, il faut le choisir."""

    def clean(self):
        super().clean()
        ids = [int(i) for i in self.data.getlist("locataires") if str(i).isdigit()] if hasattr(self.data, "getlist") else []
        if not ids and self.instance.pk:
            ids = list(self.instance.locataires.values_list("pk", flat=True))
        for form in self.forms:
            if not hasattr(form, "cleaned_data") or form.cleaned_data.get("DELETE") or not form.has_changed():
                continue
            if form.cleaned_data.get("locataire") or form.instance.locataire_id:
                continue
            if len(ids) == 1:
                form.instance.locataire_id = ids[0]
            else:
                form.add_error("locataire", "Choisissez le locataire dont ce garant se porte caution." if ids
                               else "Choisissez d'abord le locataire du bail.")


class GarantBailInline(GarantInline):
    formset = GarantsDuBailFormSet
    fields = ["locataire"] + GarantInline.fields
    verbose_name_plural = "Garants (cautions)"

    def get_extra(self, request, obj=None, **kwargs):
        return len(garants_a_reprendre(request)) if obj is None else 0

    def get_formset(self, request, obj=None, **kwargs):
        """« Locataire garanti » : seulement les locataires de ce bail (sur un bail en création, ceux déjà choisis),
        et non toute la liste des locataires des autres logements. Un seul locataire : il est présélectionné."""
        formset = super().get_formset(request, obj, **kwargs)
        champ = formset.form.base_fields.get("locataire")
        if champ is None:
            return formset
        ids = set()
        if obj is not None and obj.pk:
            ids |= set(obj.locataires.values_list("pk", flat=True))
            ids |= set(obj.garants.values_list("locataire_id", flat=True))  # garant déjà saisi pour un ancien locataire : gardé
        ids |= {int(i) for i in request.GET.get("locataires", "").split(",") if i.isdigit()}
        ids |= {int(i) for i in request.POST.getlist("locataires") if str(i).isdigit()}
        # un seul locataire sur le bail : le champ est masqué (garant_locataire.js) et rempli à l'enregistrement
        champ.required = False
        champ.widget.attrs["data-locataire-garanti"] = "1"
        if ids:
            champ.queryset = Locataire.objects.filter(pk__in=ids)
            champ.help_text = "Locataire du bail dont ce garant se porte caution (colocation)."
            if len(ids) == 1:
                champ.initial = next(iter(ids))
        else:
            # bail en création sans locataire choisi : pas les locataires déjà installés dans un autre logement
            champ.queryset = Locataire.objects.exclude(baux__actif=True)
        return formset


class MouvementDepotInline(admin.TabularInline):
    """Mouvements du dépôt, en lecture : ils se saisissent par « Encaisser » / « Restituer » (une erreur se supprime)."""
    model = MouvementDepot
    fields = ["date", "type", "montant", "mode", "justification", "recu"]
    readonly_fields = fields
    extra = 0
    verbose_name_plural = "Mouvements du dépôt de garantie (compte séparé)"

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="reçu")
    def recu(self, obj):
        if obj.pk and obj.type == MouvementDepot.Type.ENCAISSEMENT:
            return format_html('<a class="bouton-recu" href="{}">Créer le reçu</a> <a class="bouton-recu" href="{}">Envoyer</a>',
                               reverse("recu_depot_mouvement", args=[obj.pk]), reverse("envoyer_recu_depot", args=[obj.bail_id]) + f"?mouvement={obj.pk}")
        return "–"


class PresentFilter(admin.SimpleListFilter):
    title = "statut"
    parameter_name = "present"

    def lookups(self, request, model_admin):
        return [("oui", "Présents et à venir"), ("avenir", "À venir (sans bail)"), ("non", "Partis"), ("tous", "Tous")]

    def choices(self, changelist):
        """« Actifs » est le choix par défaut : pas de lien « Tout » de Django, remplacé par « Tous »."""
        valeur = self.value() or "oui"
        for code, libelle in self.lookup_choices:
            yield {"selected": valeur == code, "query_string": changelist.get_query_string({self.parameter_name: code}), "display": libelle}

    def queryset(self, request, queryset):
        valeur = self.value() or "oui"
        # un locataire sans aucun bail (tout juste créé) est « à venir » : il reste visible dans la liste par défaut
        if valeur == "oui":
            return queryset.filter(Q(baux__actif=True) | Q(baux__isnull=True)).distinct()
        if valeur == "avenir":
            return queryset.filter(baux__isnull=True)
        if valeur == "non":
            return queryset.exclude(baux__actif=True).filter(baux__isnull=False).distinct()
        return queryset


class BailEnCoursFilter(admin.SimpleListFilter):
    """Baux en cours affichés par défaut."""
    title = "statut"
    parameter_name = "statut"

    def lookups(self, request, model_admin):
        return [("actifs", "En cours"), ("termines", "Terminés"), ("tous", "Tous")]

    def choices(self, changelist):
        valeur = self.value() or "actifs"
        for code, libelle in self.lookup_choices:
            yield {"selected": valeur == code, "query_string": changelist.get_query_string({self.parameter_name: code}), "display": libelle}

    def queryset(self, request, queryset):
        valeur = self.value() or "actifs"
        if valeur == "actifs":
            return queryset.filter(actif=True)
        if valeur == "termines":
            return queryset.filter(actif=False)
        return queryset


class BienLocataireFilter(admin.SimpleListFilter):
    """Biens qui ont (ou ont eu) un bail : remplace le filtre par propriétaire sur la liste des locataires."""
    title = "bien"
    parameter_name = "bien"
    a_droite = True

    def lookups(self, request, model_admin):
        from ..models import Bien

        return [(str(b.pk), b.nom) for b in Bien.objects.filter(lots__baux__isnull=False).distinct().order_by("nom")]

    def choices(self, changelist):
        yield {"selected": self.value() is None, "query_string": changelist.get_query_string(remove=[self.parameter_name]),
               "display": "Tous les biens"}
        for code, libelle in self.lookup_choices:
            yield {"selected": self.value() == code, "query_string": changelist.get_query_string({self.parameter_name: code}),
                   "display": libelle}

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        if (request.GET.get(PresentFilter.parameter_name) or "oui") == "oui":
            # présents : le bail en cours doit être dans ce bien (pas un ancien bail d'un locataire parti ailleurs)
            return queryset.filter(baux__lot__bien_id=self.value(), baux__actif=True).distinct()
        return queryset.filter(baux__lot__bien_id=self.value()).distinct()


class LocataireForm(forms.ModelForm):
    """Fiche locataire : identité et notes. Le bail se crée dans Baux › Nouveau bail (ou depuis une candidature),
    le départ se déclare avec « Déclarer un départ »."""

    class Meta:
        model = Locataire
        exclude = ["garant"]
        widgets = {"type_personne": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "type_personne" in self.fields:
            self.fields["type_personne"].required = False  # rien de coché : particulier

    def clean(self):
        donnees = super().clean()
        donnees["type_personne"] = donnees.get("type_personne") or "particulier"
        essai = Locataire(**{c: donnees.get(c) or "" for c in ["type_personne", *Locataire.CHAMPS_SOCIETE]})
        for champ, message in essai.erreurs_societe().items():
            self.add_error(champ, message)
        return donnees


class DocumentLocataireInline(admin.TabularInline):
    model = DocumentLocataire
    extra = 0
    fields = ["type", "titre", "date", "fichier"]
    verbose_name_plural = "Ranger un document (bail signé, attestation d'assurance…)"


@admin.register(Locataire)
class LocataireAdmin(FicheMixin, admin.ModelAdmin):
    form = LocataireForm
    onglets = [
        ("general", "Identité et coordonnées", ["Particulier ou société", "Société", "Identité", "Notes"], [], "🪪", "Identité"),
        ("documents", "Documents", ["Documents"], ["DocumentLocataireInline"], "📎"),
        ("garants", "Garants", [], ["GarantInline"], "🤝"),
    ]

    class Media:
        js = ["patrimoine/type_locataire.js"]

    def contenu_fiche(self, request, obj):
        return fiches.fiche_locataire(obj)
    list_display = ["fiche", "statut_present", "contact", "bouton_contacter"]
    list_display_links = ["fiche"]
    list_filter = [PresentFilter, BienLocataireFilter]
    search_fields = ["nom", "prenom", "email", "denomination", "siren"]
    inlines = [DocumentLocataireInline, GarantInline]
    readonly_fields = ["encart_documents"]

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        for nom in ("adresse_actuelle", "notes"):
            if nom in form.base_fields:
                form.base_fields[nom].widget.attrs.update(rows=2)
        if "date_naissance" in form.base_fields:
            form.base_fields["date_naissance"].widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
        return form

    def get_fieldsets(self, request, obj=None):
        identite = ("Identité", {"classes": ["fiche-compacte"], "fields": [
            ("civilite", "prenom", "nom"), ("email", "telephone"), ("date_naissance", "lieu_naissance", "nationalite"), "adresse_actuelle"]})
        notes = ("Notes", {"classes": ["fiche-compacte"], "fields": ["notes"]})
        # société : la dénomination, le SIREN, le RCS et le siège ; « Identité » devient le représentant légal (type_locataire.js)
        type_personne = ("Particulier ou société", {"classes": ["fiche-compacte", "bloc-type-personne"], "fields": ["type_personne"]})
        societe = ("Société", {"classes": ["fiche-compacte", "bloc-societe"], "fields": [
            ("denomination", "forme_juridique"), ("siren", "rcs"), "siege_rue", ("siege_code_postal", "siege_ville"),
            "representant_qualite"]})
        if not obj:
            return [type_personne, societe, identite, notes]
        documents = ("Documents", {"classes": ["encart-documents"], "fields": ["encart_documents"]})
        return self.avec_onglets([type_personne, societe, identite, notes, documents], obj)

    @admin.display(description="")
    def encart_documents(self, obj):
        """Encart : documents à générer pour chaque bail, puis documents rangés sur la fiche."""
        if not obj.pk:
            return ""
        blocs = []
        for bail in obj.baux.select_related("lot__bien").order_by("-actif", "-date_debut")[:3]:
            liens = [(reverse("admin:patrimoine_bail_change", args=[bail.pk]), "Fiche du bail", "")]
            for m in ModeleDocument.objects.filter(actif=True):
                if not m.convient(bail) or (m.type == ModeleDocument.Type.CAUTION and not bail.garants.exists()):
                    continue
                url = reverse("remplir_modele", args=[m.pk, bail.pk])
                if m.type == ModeleDocument.Type.EDL:
                    liens += [(url + "?edl=entree", f"{m.nom} – entrée", "W"), (url + "?edl=sortie", f"{m.nom} – sortie", "W")]
                else:
                    liens.append((url, m.nom, "W"))
            liens.append((reverse("document_bail", args=[bail.pk]), "Résumé du bail (PDF de l'appli)", "PDF"))
            derniere = bail.echeances.order_by("-periode").first()
            if derniere:
                libelle = derniere.document[1]
                liens.append((reverse("document_echeance", args=[derniere.pk]), f"{libelle} {derniere.periode:%m/%Y}", "PDF"))
            titre = f"{'Bail en cours' if bail.actif else 'Ancien bail'} – {bail.lot} – depuis le {bail.date_debut:%d/%m/%Y}"
            blocs.append(format_html('<div class="doc-bail"><div class="doc-titre">{}</div><ul>{}</ul></div>', titre, format_html_join(
                "", '<li><span class="doc-type">{}</span><a href="{}"{}>{}</a></li>',
                ((type_ or "↗", url, format_html(' target="_blank"') if type_ == "PDF" else "", libelle) for url, libelle, type_ in liens))))
        ranges = list(obj.documents.all())
        if ranges:
            blocs.append(format_html('<div class="doc-bail"><div class="doc-titre">Documents rangés</div><ul>{}</ul></div>', format_html_join(
                "", '<li><span class="doc-type">{}</span><a href="{}" target="_blank">{}</a> <span class="doc-date">{}</span></li>',
                ((d.fichier.name.rsplit(".", 1)[-1].upper()[:4], d.fichier.url, d, d.date.strftime("%d/%m/%Y")) for d in ranges))))
        else:
            blocs.append(format_html('<p class="help">Aucun document rangé : ajoutez le bail signé, l\'attestation d\'assurance… dans « Ranger un document » plus bas.</p>'))
        return format_html("{}", format_html_join("", "{}", ((b,) for b in blocs)))

    @admin.display(description="présent", boolean=True)
    def present(self, obj):
        """Présent = au moins un bail en cours (décocher « actif » sur le bail au départ du locataire)."""
        return any(b.actif for b in obj.baux.all())

    @admin.display(description="logement")
    def logement(self, obj):
        baux = sorted(obj.baux.all(), key=lambda b: (b.actif, b.date_debut), reverse=True)
        return str(baux[0].lot) if baux else "–"

    def get_list_display(self, request):
        colonnes = list(super().get_list_display(request))
        if request.GET.get(PresentFilter.parameter_name) == "non":
            # filtre « Partis » : date de départ juste après le statut
            colonnes.insert(colonnes.index("statut_present") + 1, "date_sortie")
        return colonnes

    @admin.display(description="date de départ", ordering="derniere_sortie")
    def date_sortie(self, obj):
        baux = list(obj.baux.all())
        if not baux or any(b.actif for b in baux):
            return "–"
        fins = [b.date_fin for b in baux if b.date_fin]
        return max(fins).strftime("%d/%m/%Y") if fins else "date inconnue"

    def get_queryset(self, request):
        qs = super().get_queryset(request).prefetch_related("baux__lot__bien", "garants")
        if request.GET.get(PresentFilter.parameter_name) == "non":
            qs = qs.annotate(derniere_sortie=Max("baux__date_fin"))  # tri de la colonne « date de départ »
        return qs

    @admin.display(description="garants")
    def liste_garants(self, obj):
        return ", ".join(dict.fromkeys(str(g) for g in obj.garants.all())) or "–"

    @admin.display(description="locataire", ordering="nom")
    def fiche(self, obj):
        return format_html('<span class="cellule-personne"><span><b>{}</b><small>{}</small></span></span>', obj, self.logement(obj))

    @admin.display(description="statut")
    def statut_present(self, obj):
        if self.present(obj):
            return format_html('<span class="pill ok">Présent</span>')
        if not obj.baux.all():
            return format_html('<span class="pill bleu" title="Pas encore de bail : créez-le dans Baux › Nouveau bail">À venir</span>')
        return format_html('<span class="pill gris">Parti</span>')

    @admin.display(description="")
    def bouton_contacter(self, obj):
        if not obj.email:
            return format_html('<span class="quiet">pas d\'e-mail</span>')
        return format_html('<a class="bouton-encaisser" href="{}">Contacter</a>', reverse("admin:patrimoine_locataire_contacter", args=[obj.pk]))

    def get_search_results(self, request, queryset, search_term):
        qs, doublons = super().get_search_results(request, queryset, search_term)
        if request.GET.get("model_name") == "bail" and request.GET.get("field_name") == "locataires":
            # ajout d'un locataire sur un bail : seulement ceux qui n'ont encore aucun bail (nouveaux locataires,
            # candidats retenus). Ni ceux des autres biens, ni les anciens locataires partis.
            qs = qs.filter(baux__isnull=True)
        return qs, doublons

    def get_urls(self):
        return [path("<int:pk>/contacter/", self.admin_site.admin_view(self.contacter_view), name="patrimoine_locataire_contacter")] + super().get_urls()

    def contacter_view(self, request, pk):
        from .. import contact, mails

        locataire = get_object_or_404(Locataire, pk=pk)
        retour = request.POST.get("retour") or request.GET.get("retour") or _page_precedente(request) \
            or reverse("admin:patrimoine_locataire_changelist")
        if not retour.startswith("/"):
            retour = reverse("admin:patrimoine_locataire_changelist")
        bail = contact.bail_du_locataire(locataire, request.POST.get("bail") or request.GET.get("bail"))
        motifs = contact.motifs(locataire, bail)
        motif_choisi = request.POST.get("motif") or request.GET.get("motif", "")
        if request.method == "POST" and not locataire.email:
            messages.error(request, f"{locataire} n'a pas d'adresse mail : ajoutez-la sur sa fiche.")
        elif request.method == "POST":
            sujet, texte = request.POST.get("sujet", "").strip(), request.POST.get("message", "").strip()
            if not (sujet and texte):
                messages.error(request, "Le sujet et le message sont obligatoires.")
            elif not mails.reglage():
                messages.error(request, "Réglez d'abord l'envoi des mails (Paramètres › Mails).")
            elif mails.envoyer([locataire.email], sujet, texte):
                messages.success(request, f"Mail envoyé à {locataire} ({locataire.email}).")
                demande = {"assurance": ("Attestation d'assurance demandée", "Assurance"),
                           "chaudiere": ("Attestation d'entretien de la chaudière demandée", "Chaudière")}.get(motif_choisi)
                if demande and bail:
                    # trace pour « Déjà fait » et « demandée le … » sur la ligne de l'accueil (le rappel reste jusqu'à réception)
                    JournalFait.objects.create(titre=demande[0], detail=f"{bail.lot} – {locataire}", categorie=demande[1],
                                               url=reverse("admin:patrimoine_bail_change", args=[bail.pk]))
                return redirect(retour)
            else:
                messages.error(request, "Le mail n'est pas parti : vérifiez les Paramètres › Mails.")
        contexte = {**self.admin_site.each_context(request), "title": f"Contacter {locataire}", "locataire": locataire,
                    "motifs": motifs, "opts": self.model._meta, "retour": retour,
                    "sujet": request.POST.get("sujet", ""), "message": request.POST.get("message", ""),
                    "motif_choisi": motif_choisi, "bail": bail,
                    "url_fiche": reverse("admin:patrimoine_locataire_change", args=[locataire.pk]) + "?next="
                    + quote(request.path + f"?motif={motif_choisi}&bail={bail.pk if bail else ''}&retour={quote(retour)}")}
        return render(request, "admin/patrimoine/locataire/contacter.html", contexte)

    @admin.display(description="contact")
    def contact(self, obj):
        if not obj.email and not obj.telephone:
            return "–"
        return format_html('<span class="cellule-contact">{}{}</span>',
                           format_html('<a href="mailto:{}">{}</a>', obj.email, obj.email) if obj.email else "",
                           format_html('<small>{}</small>', obj.telephone) if obj.telephone else "")


def _page_precedente(request):
    """Page d'où l'on vient (accueil, page À faire…), pour y revenir après l'envoi : chemin seul, et de ce site uniquement."""
    from urllib.parse import urlsplit

    precedente = urlsplit(request.META.get("HTTP_REFERER", ""))
    if precedente.netloc != request.get_host() or not precedente.path.startswith("/") or "/contacter/" in precedente.path:
        return ""
    return precedente.path + (f"?{precedente.query}" if precedente.query else "")


def _noms_bail(b):
    return ", ".join(str(l) for l in b.locataires.all()) or "un bail sans locataire"


def baux_qui_chevauchent(lot, debut, fin, exclure_pk=None):
    """Autres baux du même logement dont les dates croisent [debut, fin] (fin vide = sans fin). Un bail terminé sans
    date de fin (décoché « actif ») est ignoré. Même règle que le contrôle « Fins et débuts de bail à vérifier » :
    un bail qui finit le jour de l'entrée du suivant chevauche ; un bail qui commence après la fin de l'autre, non.
    La colocation se fait dans un seul bail (plusieurs locataires) : deux baux sur les mêmes dates sont une erreur."""
    if lot is None or debut is None:
        return []
    qs = (Bail.objects.filter(lot=lot).exclude(pk=exclure_pk).filter(Q(date_fin__gte=debut) | Q(date_fin__isnull=True, actif=True))
          .prefetch_related("locataires").order_by("date_debut", "pk"))
    if fin is not None:
        qs = qs.filter(date_debut__lte=fin)
    return list(qs)


def texte_occupation(b):
    if b.date_fin is None:
        return f"{_noms_bail(b)} depuis le {b.date_debut:%d/%m/%Y} (bail sans date de fin)"
    return f"{_noms_bail(b)} du {b.date_debut:%d/%m/%Y} au {b.date_fin:%d/%m/%Y}"


def occupation_des_lots(exclure_pk=None):
    """Pour l'alerte dès le choix du lot (occupation_lot.js) : {lot: [[début, fin ou null, locataires], …]}."""
    donnees = {}
    for b in (Bail.objects.filter(lot__vendu=False).exclude(pk=exclure_pk).filter(Q(date_fin__isnull=False) | Q(actif=True))
              .prefetch_related("locataires").order_by("date_debut", "pk")):
        donnees.setdefault(str(b.lot_id), []).append(
            [b.date_debut.isoformat(), b.date_fin.isoformat() if b.date_fin else None, _noms_bail(b)])
    return donnees


class BailForm(forms.ModelForm):
    confirmer_occupation = forms.BooleanField(
        label="Enregistrer quand même", required=False,
        help_text="Le logement est déjà loué sur ces dates : cochez pour confirmer.")
    # électricité en heures pleines / creuses : deux cases, enregistrées dans l'index du bail sous la forme « HP … / HC … »
    # (format repris par les états des lieux et par le Word du bail)
    elec_hp_entree = forms.CharField(label="heures pleines (HP) à l'entrée", max_length=40, required=False)
    elec_hp_sortie = forms.CharField(label="heures pleines (HP) à la sortie", max_length=40, required=False)
    elec_hc_entree = forms.CharField(label="heures creuses (HC) à l'entrée", max_length=40, required=False)
    elec_hc_sortie = forms.CharField(label="heures creuses (HC) à la sortie", max_length=40, required=False)

    class Meta:
        model = Bail
        fields = "__all__"
        widgets = {nom: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for nom in ("date_loyer_precedent", "date_revision_precedente", "reduction_debut", "reduction_fin")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for code in ENVOIS_BAIL:  # envois automatiques : pas envoyé (formulaire sans le bloc) = reste éteint
            if f"{code}_auto" in self.fields:
                self.fields[f"{code}_auto"].required = False
        if "locataires" in self.fields:
            # seuls les locataires sans bail en cours et ceux déjà sur ce bail sont proposés (recherche par le nom)
            deja = self.instance.locataires.all() if self.instance.pk else Locataire.objects.none()
            self.fields["locataires"].queryset = (Locataire.objects.filter(baux__isnull=True) | Locataire.objects.filter(pk__in=deja)).distinct()
            self.fields["locataires"].help_text = ("Tapez le nom pour ajouter un locataire : seuls ceux qui n'ont pas encore de bail "
                                                   "(nouveaux locataires, candidats retenus) sont proposés.")
        if "annexes" in self.fields:  # cases à cocher : annexes actives (et celles déjà cochées), nouvelles annexes cochées d'office
            deja = self.instance.annexes.all() if self.instance.pk else DocumentAnnexe.objects.none()
            champ = self.fields["annexes"]
            champ.queryset = (DocumentAnnexe.objects.filter(actif=True) | DocumentAnnexe.objects.filter(pk__in=deja)).distinct().order_by("ordre", "nom")
            champ.widget = forms.CheckboxSelectMultiple()
            champ.widget.choices = champ.choices
            champ.label_from_instance = lambda a: a.nom + {"nu": " (location nue)", "meuble": " (meublé)"}.get(a.types_bail, "") + (" 📎" if a.a_un_fichier else "")
            if not self.instance.pk and not self.initial.get("annexes"):
                self.initial["annexes"] = [a.pk for a in DocumentAnnexe.objects.filter(actif=True, coche_par_defaut=True)]
        from ..edl import separer_hp_hc

        for moment in ("entree", "sortie"):
            champ = f"index_elec_{moment}"
            if champ in self.fields:
                self.fields[champ].label = f"ou index unique à {'l’entrée' if moment == 'entree' else 'la sortie'}"
                self.fields[champ].help_text = "Compteur sans heures creuses"
                hp, hc, base = separer_hp_hc(self.initial.get(champ, ""))
                self.initial.update({f"elec_hp_{moment}": hp, f"elec_hc_{moment}": hc, champ: base})
        if "depot_garantie" in self.fields:
            self.fields["depot_garantie"].help_text = ("Maximum légal : 1 mois de loyer hors charges en location nue, 2 mois en meublé, "
                                                       "aucun en bail mobilité, pas de plafond pour un garage loué seul. "
                                                       "Calculé automatiquement à la saisie du loyer (ou du nombre de mois).")

    def clean(self):
        donnees = super().clean()
        for code in ENVOIS_BAIL:  # envois automatiques absents du formulaire envoyé : on garde le réglage (éteint pour un nouveau bail)
            if f"{code}_auto" in self.fields and not donnees.get(f"{code}_auto"):
                donnees[f"{code}_auto"] = (getattr(self.instance, f"{code}_auto") if self.instance.pk else "") or "eteint"
        from ..edl import assembler_hp_hc

        for moment in ("entree", "sortie"):
            champ = f"index_elec_{moment}"
            if champ in self.fields:
                donnees[champ] = assembler_hp_hc(donnees.get(f"elec_hp_{moment}"), donnees.get(f"elec_hc_{moment}"), donnees.get(champ))[:50]
        r_montant, r_debut, r_fin = donnees.get("reduction_montant"), donnees.get("reduction_debut"), donnees.get("reduction_fin")
        if r_montant and not r_debut:
            self.add_error("reduction_debut", "Indiquez à partir de quand la réduction s'applique.")
        if (r_debut or r_fin) and not r_montant:
            self.add_error("reduction_montant", "Indiquez le montant de la réduction.")
        if r_debut and r_fin and r_fin < r_debut:
            self.add_error("reduction_fin", "La fin doit être après le début.")
        mois = mois_depot_maximum(donnees.get("type"))
        loyer, depot = donnees.get("loyer_initial") or donnees.get("loyer_hc"), donnees.get("depot_garantie")
        if donnees.get("depot_mois") and loyer is not None:  # dépôt en nombre de mois : le montant suit le loyer à la signature
            depot = donnees["depot_garantie"] = (loyer * donnees["depot_mois"]).quantize(Decimal("0.01"))
        if mois is not None and loyer is not None and depot is not None and depot > loyer * mois:
            maximum = loyer * mois
            self.add_error("depot_garantie", f"Le dépôt ne peut pas dépasser {maximum:.2f} € pour ce type de bail "
                                             f"({mois} mois de loyer hors charges)." if mois else
                                             "Le dépôt de garantie est interdit en bail mobilité.")
        lot = donnees.get("lot")
        majore = donnees.get("loyer_reference_majore")
        if lot and lot.bien.encadrement_loyers and majore and lot.surface and loyer is not None:
            plafond = (majore * lot.surface).quantize(Decimal("0.01"))
            complement = donnees.get("complement_loyer") or Decimal(0)
            if loyer - complement > plafond + Decimal("0.01"):
                self.add_error("loyer_reference_majore",
                               f"Le loyer hors complément ({loyer - complement:.2f} €) dépasse le loyer de référence majoré "
                               f"× surface ({majore} € × {lot.surface} m² = {plafond:.2f} €). Baissez le loyer ou justifiez un complément de loyer.")
            if complement and not donnees.get("complement_loyer_motif"):
                self.add_error("complement_loyer_motif", "Indiquez ce qui justifie le complément de loyer (obligatoire).")
        self.verifier_occupation(donnees)
        return donnees

    def verifier_occupation(self, donnees):
        """Logement déjà loué sur ces dates (lot changé, nouveau bail…) : message avec le locataire en place et ses
        dates ; l'enregistrement demande de cocher « Enregistrer quand même ». Rien si le lot et les dates n'ont pas
        changé (on ne redemande pas à chaque modification d'un vieux bail)."""
        from datetime import date, timedelta

        if "lot" not in self.fields or donnees.get("confirmer_occupation"):
            return
        if self.instance.pk and not {"lot", "date_debut", "date_fin", "actif"} & set(self.changed_data):
            return
        lot, debut, fin = donnees.get("lot"), donnees.get("date_debut"), donnees.get("date_fin")
        if fin is None and donnees.get("actif") is False:
            return
        autres = baux_qui_chevauchent(lot, debut, fin, self.instance.pk)
        if not autres:
            return
        liste = " ; ".join(texte_occupation(b) for b in autres)
        texte = f"Ce logement est déjà loué sur ces dates : {liste}."
        # nouveau bail commencé : le bail resté ouvert d'avant se termine tout seul la veille (Bail.save)
        fermes = [b for b in autres if b.date_fin is None and b.actif and b.date_debut < debut]
        if not self.instance.pk and debut <= date.today() and len(fermes) == len(autres):
            texte += (f" En enregistrant, ce bail sera terminé le {debut - timedelta(days=1):%d/%m/%Y} (veille de l'entrée) : "
                      "vérifiez que c'est le bon logement.")
        elif all(b.date_fin for b in autres):
            fin_max = max(b.date_fin for b in autres)
            texte += (f" Le locataire en place part le {fin_max:%d/%m/%Y} : choisissez une date d'entrée à partir du "
                      f"{fin_max + timedelta(days=1):%d/%m/%Y}. Colocation : ajoutez le locataire dans le bail existant.")
        else:
            texte += (" Colocation : ajoutez le locataire dans le bail existant plutôt que d'en créer un second. Départ du "
                      "locataire en place : déclarez son départ (Changement de locataire), la date de fin de son bail suivra.")
        self.add_error("lot", texte + " Pour enregistrer malgré tout, cochez « Enregistrer quand même ».")


def refaire_repartition_historique(modeladmin, request, lots):
    """Action commune (baux, paiements reçus) : refait la répartition des loyers repris de l'historique de ces logements."""
    from ..reprise_historique import nettoyer_hors_bail, reconstruire

    lots = list(lots)
    n = reconstruire(lots=lots)
    for e in nettoyer_hors_bail(lots):
        for p in e.paiements.select_related("versement"):
            lien = reverse("admin:patrimoine_versement_change", args=[p.versement_id])
            modeladmin.message_user(request, format_html(
                "{} : loyer de {} en dehors des dates du bail, réglé par un paiement de {} € du {} que l'historique ne "
                "couvre pas. <a href=\"{}\">Ouvrir ce paiement</a> pour l'annuler s'il n'a pas été reçu.",
                e.bail, f"{e.periode:%m/%Y}", p.montant, f"{p.date:%d/%m/%Y}", lien), messages.WARNING)
    noms = ", ".join(sorted({str(l.designation) for l in lots})) or "ces logements"
    if n:
        modeladmin.message_user(request, f"Répartition de l'historique refaite pour {noms} : {n} paiement(s) repris réparti(s) "
                                         "à nouveau, avec les baux et loyers tels qu'ils sont saisis maintenant.", messages.SUCCESS)
    else:
        modeladmin.message_user(request, f"Aucun paiement repris de l'historique pour {noms} : rien à refaire.", messages.INFO)


def _signaler_depot_recu_avant(request, bail):
    """Dépôt de garantie arrivé sur le relevé avant la création du bail : la ligne attend, on la montre avec un lien."""
    from urllib.parse import urlencode

    from ..rapprochement import lignes_depot_en_attente

    for ligne in lignes_depot_en_attente(bail):
        lien = reverse("releve_banque") + "?" + urlencode({"compte": ligne.compte_id, "q": f"{ligne.montant:.2f}".replace(".", ","),
                                                           "an": ligne.date.year})
        messages.info(request, format_html(
            "Le relevé du compte {} a une ligne de {} € du {} (« {} ») qui ressemble au dépôt de garantie de ce bail. "
            '<a href="{}">La rattacher au bail</a>', ligne.compte, f"{ligne.montant:.2f}".replace(".", ","),
            ligne.date.strftime("%d/%m/%Y"), ligne.libelle, lien))


def _signaler_chevauchement(request, bail):
    """Bail dont le locataire suivant entre avant la fin du préavis (ou nouveau bail qui commence avant la sortie de
    l'ancien) : le loyer de l'ancien s'arrête la veille (art. 15), avec un bouton pour l'appliquer et le trop-perçu."""
    from django.middleware.csrf import get_token

    from .. import chevauchement

    anciens = [bail] + [b for b in Bail.objects.filter(lot_id=bail.lot_id, date_debut__lt=bail.date_debut, date_fin__gte=bail.date_debut)
                        .exclude(pk=bail.pk) if chevauchement.bail_suivant(b) == bail]
    jeton = get_token(request)
    for ancien in anciens:
        if ancien.loyer_conserve_preavis and chevauchement.conserver_permis() and chevauchement.bail_suivant(ancien):
            messages.info(request, format_html(
                'Loyer de {} conservé jusqu\'au {} malgré l\'entrée du locataire suivant (choix « Conserver »). '
                '<form method="post" action="{}" style="display:inline"><input type="hidden" name="csrfmiddlewaretoken" value="{}">'
                '<button type="submit" name="annuler" value="1" class="button">Revenir sur ce choix</button></form>',
                ", ".join(str(x) for x in ancien.locataires.all()) or ancien.lot, f"{ancien.date_fin:%d/%m/%Y}",
                reverse("conserver_loyer_bail", args=[ancien.pk]), jeton))
            continue
        c = chevauchement.calcul(ancien)
        if not c:
            continue
        conserver = format_html(
            ' <form method="post" action="{}" style="display:inline"><input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            '<button type="submit" class="button annuler" title="Le loyer reste dû et compté en loyer jusqu\'à la date de fin du bail">'
            'Conserver jusqu\'au {}</button></form>', reverse("conserver_loyer_bail", args=[ancien.pk]), jeton,
            f"{c['ancienne_fin']:%d/%m/%Y}") if chevauchement.conserver_permis() else ""
        noms = ", ".join(str(x) for x in ancien.locataires.all()) or str(ancien.lot)
        trop = (f" Il a déjà payé {fiches.eur(c['trop_percu'])} de trop : à lui rendre (proposé à la restitution du dépôt)."
                if c["trop_percu"] else "")
        messages.warning(request, format_html(
            "Le locataire suivant entre le {} alors que {} sort le {} : son loyer s'arrête le {} (loi de 1989, art. 15).{} "
            '<form method="post" action="{}" style="display:inline"><input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            '<button type="submit" class="button">Arrêter son loyer le {}</button></form>{}',
            f"{c['suivant'].date_debut:%d/%m/%Y}", noms, f"{c['ancienne_fin']:%d/%m/%Y}", f"{c['fin_loyer']:%d/%m/%Y}", trop,
            reverse("arreter_loyer_bail", args=[ancien.pk]), jeton, f"{c['fin_loyer']:%d/%m/%Y}", conserver))


def signaler_candidats_sans_fiche(request):
    """Nouveau bail : les candidats retenus dont la fiche locataire n'est pas encore créée ne peuvent pas être choisis
    dans « Locataires ». Un bouton par candidat crée sa fiche (garants, pièces, cotitulaires) depuis la candidature
    et rouvre ce formulaire pré-rempli avec lui."""
    from django.middleware.csrf import get_token

    from ..models import Candidature

    jeton = get_token(request)
    for c in Candidature.objects.filter(statut=Candidature.Statut.RETENUE, locataire__isnull=True).select_related("lot"):
        nom = " ".join(x for x in (c.civilite, c.prenom, c.nom) if x) or "Candidat sans nom"
        messages.info(request, format_html(
            'Candidat retenu pour {} : {}, pas encore locataire. <form method="post" action="{}" style="display:inline">'
            '<input type="hidden" name="csrfmiddlewaretoken" value="{}"><button type="submit" class="button">'
            'Créer le locataire et son bail</button></form>',
            c.lot.designation, nom, reverse("creer_bail_candidature", args=[c.pk]), jeton))


def candidatures_retenues_par_lot():
    """Nouveau bail : par logement, les candidatures retenues dont le bail n'est pas encore créé, avec l'adresse du bouton
    « Créer le bail » de la candidature (locataire, garants, loyer, dates repris)."""
    from ..models import Candidature

    par_lot = {}
    for c in Candidature.objects.filter(statut=Candidature.Statut.RETENUE).select_related("lot").order_by("-pk"):
        if c.bail_cree() is not None:
            continue
        nom = " ".join(x for x in (c.civilite, c.prenom, c.nom) if x) or "candidat sans nom"
        par_lot.setdefault(str(c.lot_id), []).append([nom, reverse("creer_bail_candidature", args=[c.pk])])
    return par_lot


def importer_garants_candidature(bail, candidature, locataires=None):
    """Copie sur le bail les garants saisis par le candidat (sans doublon nom + prénom). Renvoie les noms ajoutés."""
    locataires = locataires if locataires is not None else list(bail.locataires.all())
    if not locataires:
        return []
    garanti = next((l for l in locataires if l.pk == candidature.locataire_id), locataires[0])
    deja = {(g.nom.lower(), g.prenom.lower()) for g in bail.garants.all()}
    ajoutes = []
    for g in candidature.garants.all():
        if (g.nom.lower(), g.prenom.lower()) in deja:
            continue
        # le garant déjà créé sur la fiche du locataire (« Créer le bail ») est rattaché plutôt que recopié
        existant = Garant.objects.filter(locataire__in=locataires, bail__isnull=True, nom__iexact=g.nom, prenom__iexact=g.prenom).first()
        if existant:
            existant.bail = bail
            existant.save(update_fields=["bail"])
        else:
            Garant.objects.create(
                bail=bail, locataire=garanti, civilite=g.civilite, nom=g.nom, prenom=g.prenom, date_naissance=g.date_naissance,
                lieu_naissance=g.lieu_naissance, adresse_rue=g.adresse_rue, code_postal=g.code_postal, ville=g.ville, email=g.email, telephone=g.telephone, lien=g.lien,
                profession=g.profession, revenus_mensuels=g.revenus_mensuels, piece_identite_numero=g.piece_identite_numero,
                piece_identite_fichier=g.piece_identite_fichier.name)
        ajoutes.append(str(g))
    return ajoutes


def _rattacher_garants(request, bail):
    """Garants des locataires du bail pas encore rattachés à un bail (ceux du dossier de candidature) : rattachés à celui-ci."""
    if not bail.actif:
        return
    noms = []
    for o in Garant.objects.filter(locataire__in=bail.locataires.all(), bail__isnull=True):
        meme = bail.garants.filter(locataire=o.locataire, nom__iexact=o.nom, prenom__iexact=o.prenom).first()
        if meme:
            # déjà saisi dans le bloc « Garants (cautions) » (pré-rempli) : on y reporte la copie de la pièce d'identité
            # et ce qui manque, puis la fiche en double du dossier de candidature est retirée
            for champ in ("piece_identite_fichier", "piece_identite_numero", "date_naissance", "lieu_naissance", "adresse_rue",
                          "code_postal", "ville", "email", "telephone", "lien", "profession", "revenus_mensuels", "civilite"):
                if not getattr(meme, champ) and getattr(o, champ):
                    setattr(meme, champ, getattr(o, champ))
            meme.save()
            o.delete()
            noms.append(str(meme))
        else:
            o.bail = bail
            o.save(update_fields=["bail"])
            noms.append(str(o))
    if noms:
        messages.success(request, f"Garant(s) rattaché(s) au bail : {', '.join(noms)}.")


def _champs_du_fieldset(options):
    for ligne in options.get("fields", []):
        yield from (ligne if isinstance(ligne, (list, tuple)) else [ligne])


def _replie(options, get):
    """Ajoute la classe « collapse » (rubrique repliée) sauf si un champ de la rubrique est prérempli par l'adresse."""
    classes = list(options.get("classes", []))
    if any(get.get(c) for c in _champs_du_fieldset(options)):
        return {**options, "classes": [c for c in classes if c != "collapse"]}
    return options if "collapse" in classes else {**options, "classes": classes + ["collapse"]}


@admin.register(Bail)
class BailAdmin(FicheMixin, LotsALouerMixin, admin.ModelAdmin):
    enregistrer_vers_liste = True  # après « Enregistrer » sur un bail existant : retour à la liste des baux
    form = BailForm
    actions = ["refaire_historique"]
    radio_fields = {c: admin.HORIZONTAL for c in ("quittance_auto", "avis_auto", "relance_auto", "assurance_auto")}

    def add_view(self, request, form_url="", extra_context=None):
        if request.method == "GET" and "locataires" not in request.GET:
            signaler_candidats_sans_fiche(request)
        if request.method == "GET" and request.GET.get("locataires"):
            # bail ouvert depuis une candidature : les garants saisis par le candidat sont sur la fiche du locataire
            ids = [i for i in request.GET["locataires"].split(",") if i.isdigit()]
            garants = Garant.objects.filter(locataire_id__in=ids, bail__isnull=True)
            if garants:
                messages.info(request, "Garant(s) repris du dossier du candidat, déjà rempli(s) dans « Garants (cautions) » "
                              "(onglet Garants et documents) : " + ", ".join(f"{g} (caution de {g.locataire})" for g in garants)
                              + ". Vérifiez puis enregistrez : le garant est créé sur le bail.")
        return super().add_view(request, form_url, extra_context)

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        if not any(initial.get(c) for c in ("irl_trimestre", "irl_valeur", "indice_reference")):
            from ..irl import dernier_publie

            indice = dernier_publie()  # nouveau bail : dernier IRL publié par l'Insee (modifiable avant d'enregistrer)
            if indice:
                initial.update(irl_trimestre=indice.trimestre, irl_valeur=indice.valeur, irl_date_parution=indice.date_parution,
                               indice_reference=f"IRL {indice.libelle} : {indice.valeur}")
        return initial

    @admin.action(description="Refaire la répartition de l'historique (logements cochés, après une correction des baux)")
    def refaire_historique(self, request, queryset):
        refaire_repartition_historique(self, request, Lot.objects.filter(baux__in=queryset).distinct())

    def change_view(self, request, object_id, form_url="", extra_context=None):
        if request.method == "GET":
            bail = Bail.objects.filter(pk=object_id).first()
            if bail:
                _signaler_chevauchement(request, bail)
        return super().change_view(request, object_id, form_url, extra_context)

    def get_formset_kwargs(self, request, obj, inline, prefix):
        kwargs = super().get_formset_kwargs(request, obj, inline, prefix)
        if isinstance(inline, GarantBailInline) and obj is not None and not obj.pk:
            repris = garants_a_reprendre(request)
            if repris:  # bloc « Garants (cautions) » déjà rempli avec le garant du dossier de candidature
                kwargs["initial"] = [{c: (g.locataire_id if c == "locataire" else getattr(g, c)) for c in CHAMPS_GARANT_REPRIS}
                                     for g in repris]
        return kwargs

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        _signaler_depot_recu_avant(request, form.instance)
        _rattacher_garants(request, form.instance)
        if "_continue" not in request.POST:  # sinon la fiche rouverte le signale déjà
            _signaler_chevauchement(request, form.instance)
    onglets = [
        ("general", "Le bail", [None, "Clauses particulières", "Envois automatiques"], [], "📄", "Bail"),
        ("argent", "Loyer, dépôt et garantie", ["Conditions financières", "Préavis (garage / parking)", "Locataire société", "Réduction temporaire", "Garantie"], ["MouvementDepotInline"], "💶", "Argent"),
        ("compteurs", "Compteurs", ["Relevés des compteurs"], [], "🔌"),
        ("revisions", "Révisions du loyer", ["Zone tendue", "Révision annuelle et rappels", "Historique des révisions"], [], "📈", "Révisions"),
        ("garants", "Garants et documents", ["Garants", "Pièces annexées", "Documents pré-remplis"], ["GarantBailInline"], "🤝", "Garants"),
        ("historique", "Historique des loyers", [], [], "🕘", "Historique"),
    ]

    def contenu_fiche(self, request, obj):
        return fiches.fiche_bail(obj)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        lot = form.base_fields.get("lot")
        if obj is not None and lot is not None:  # le lot s'ouvre par le lien de l'en-tête : pas d'icônes sous la liste
            lot.widget.can_add_related = lot.widget.can_change_related = lot.widget.can_delete_related = lot.widget.can_view_related = False
        if lot is not None:  # alerte « logement déjà loué » dès le choix du lot (occupation_lot.js)
            import json
            getattr(lot.widget, "widget", lot.widget).attrs["data-occupation"] = json.dumps(occupation_des_lots(obj.pk if obj else None))
            if obj is None and not request.GET.get("locataires"):  # bandeau « Reprendre ses informations » (candidature_lot.js)
                getattr(lot.widget, "widget", lot.widget).attrs["data-candidatures"] = json.dumps(candidatures_retenues_par_lot())
        return form

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is not None and obj.pk and any(l.est_societe for l in obj.locataires.all()):
            # locataire société (Code civil) : occupant logé et délais de congé écrits dans le bail société
            fieldsets = [("Locataire société" if t == "Préavis (garage / parking)" else t, {**o, "classes": [c for c in o.get("classes", []) if c != "bail-garage"] + ["bail-societe"],
                              "fields": ["occupant", *o["fields"]],
                              "description": "Locataire société : le bail relève du Code civil (pas de la loi de 1989). Indiquez la personne "
                                             "logée et les délais de congé de chaque partie, écrits dans le modèle « Bail d'habitation à une société »."})
                         if t == "Préavis (garage / parking)" else (t, o) for t, o in fieldsets]
        if obj is not None:
            return [(t, {**o, "description": "Les garants se saisissent dans l'onglet « Garants et documents »."} if t == "Garantie" else o)
                    for t, o in fieldsets]
        # création : « Garants » (bouton d'import) ne sert qu'une fois le bail enregistré
        return [(t, _replie(o, request.GET) if t in self.REPLIES_A_LA_CREATION else o) for t, o in fieldsets if t != "Garants"]

    def get_inline_instances(self, request, obj=None):
        inlines = super().get_inline_instances(request, obj)
        if obj is not None:
            return inlines
        # création : pas encore de mouvement du dépôt ; « Garants (cautions) » replié sauf garant repris d'une candidature
        inlines = [i for i in inlines if not isinstance(i, MouvementDepotInline)]
        for i in inlines:
            if isinstance(i, GarantBailInline) and not garants_a_reprendre(request):
                i.classes = [*(i.classes or []), "collapse"]
        return inlines

    # « Ajouter un bail » : rubriques secondaires repliées (clic pour déplier). Django les rouvre seul si un champ a une erreur ;
    # elles restent ouvertes si un de leurs champs arrive prérempli dans l'adresse (ex. bail créé depuis une candidature).
    REPLIES_A_LA_CREATION = {"Garantie", "Réduction temporaire", "Relevés des compteurs", "Zone tendue", "Révision annuelle et rappels",
                             "Historique des révisions", "Clauses particulières", "Pièces annexées", "Documents pré-remplis",
                             "Envois automatiques"}

    class Media:
        js = ["patrimoine/depot_garantie.js", "patrimoine/heures_creuses.js", "patrimoine/occupation_lot.js",
              "patrimoine/candidature_lot.js", "patrimoine/garant_locataire.js"]
    list_display = ["liste_locataires", "lot", "colonne_type", "date_debut", "colonne_date_sortie", "colonne_loyer_initial", "colonne_loyer_actuel", "colonne_charges", "loyer_cc", "actif"]
    list_display_links = ["liste_locataires", "lot"]
    list_filter = [BailEnCoursFilter, "lot__bien__proprietaire", "mode_charges"]

    PASTILLES_TYPE = {"nu": ("Nu", "gris"), "meuble": ("Meublé", "bleu"), "etudiant": ("Étudiant", "bleu"), "mobilite": ("Mobilité", "bleu"),
                      "commercial": ("Commercial", "orange"), "professionnel": ("Pro", "orange"), "parking": ("Parking", "gris")}

    @admin.display(description="type", ordering="type")
    def colonne_type(self, obj):
        """Pastille courte (Nu, Meublé…) au lieu du libellé complet : la colonne prend moins de place."""
        texte, couleur = self.PASTILLES_TYPE.get(obj.type, (obj.get_type_display(), "gris"))
        return format_html('<span class="pill {}" title="{}">{}</span>', couleur, obj.get_type_display(), texte)

    @admin.display(description="date de sortie", ordering="date_fin")
    def colonne_date_sortie(self, obj):
        """Date de départ du locataire (fin du bail) ; « – » tant qu'aucune sortie n'est prévue."""
        return f"{obj.date_fin:%d/%m/%Y}" if obj.date_fin else "–"

    @admin.display(description="prochaine échéance (location nue)")
    def echeance_conge(self, obj):
        """Fiche du bail nu : prochaine échéance et date limite du congé pour vente."""
        if obj is None or not obj.pk or obj.type != "nu":
            return "Seulement pour une location nue."
        conge = obj.conge_pour_vente()
        if not conge:
            return "Aucune échéance à venir (bail terminé ou sortie prévue avant l'échéance)."
        return format_html("Échéance le <strong>{}</strong> (bail de {} ans, reconduit tacitement) · congé pour vente à faire "
                           "recevoir au locataire avant le <strong>{}</strong> · rappel dans « À faire » à partir du {}",
                           f"{conge['echeance']:%d/%m/%Y}", obj.duree_location_nue, f"{conge['limite']:%d/%m/%Y}", f"{conge['rappel']:%d/%m/%Y}")

    @admin.display(description="charges (€)", ordering="charges")
    def colonne_charges(self, obj):
        """Les charges, avec « forfait » quand elles sont au forfait : elles sont alors déclarées avec le loyer."""
        if not obj.charges:
            return "–"
        if obj.mode_charges == "forfait":
            return format_html('{} <span class="pill" title="Charges au forfait : déclarées avec le loyer (ligne 1 de la 2072, 211 de la 2044)">forfait</span>', obj.charges)
        return obj.charges
    search_fields = ["lot__designation", "lot__bien__nom", "locataires__nom", "locataires__prenom"]
    autocomplete_fields = ["locataires"]
    # Pas de filtre de période (« Cette année / Année dernière / Tout / Période… ») : retiré à la demande, la liste
    # montre tous les baux du statut choisi. Un ancien lien qui porte encore une période est redirigé sans elle.
    readonly_fields = ["documents", "etat_depot", "historique", "echeance_conge", "importer_garant"]

    @admin.display(description="importer")
    def importer_garant(self, obj):
        if not obj.pk:
            return "Enregistrez le bail pour importer un garant d'une candidature."
        return format_html('<a class="button" href="{}">Importer un garant d\'une candidature</a> '
                           '<span class="help">Reprend le garant saisi par le candidat dans son dossier (identité, adresse, '
                           'pièce d\'identité…). Les garants se modifient ensuite dans « Garants (cautions) » ci-dessous.</span>',
                           reverse("admin:patrimoine_bail_importer_garant", args=[obj.pk]))

    def get_urls(self):
        return [path("<int:pk>/importer-garant/", self.admin_site.admin_view(self.importer_garant_view),
                     name="patrimoine_bail_importer_garant")] + super().get_urls()

    def importer_garant_view(self, request, pk):
        """Choisir une candidature : ses garants (saisis par le candidat au dossier de bail) sont ajoutés à ce bail."""
        from ..models import Candidature

        bail = get_object_or_404(Bail, pk=pk)
        retour = reverse("admin:patrimoine_bail_change", args=[pk]) + "#garants"
        locataires = list(bail.locataires.all())
        if request.method == "POST":
            c = get_object_or_404(Candidature, pk=request.POST.get("candidature"))
            ajoutes = importer_garants_candidature(bail, c, locataires)
            if ajoutes:
                messages.success(request, f"Garant(s) importé(s) de la candidature de {c.prenom} {c.nom} : {', '.join(ajoutes)}.")
            else:
                messages.info(request, "Aucun garant ajouté : ils sont déjà sur ce bail.")
            return redirect(retour)
        ids = {l.pk for l in locataires}
        # seulement les candidatures de ce logement (ou de ses locataires), sans les garants déjà sur le bail d'un autre logement
        autres_baux = set(Garant.objects.filter(bail__isnull=False).exclude(bail__lot=bail.lot)
                          .values_list("locataire_id", flat=True))
        candidatures = (Candidature.objects.filter(garants__isnull=False).filter(Q(lot=bail.lot) | Q(locataire__in=ids))
                        .distinct().select_related("lot__bien").prefetch_related("garants").order_by("-complete_le", "-pk"))
        proposees = sorted((c for c in candidatures if not c.locataire_id or c.locataire_id in ids or c.locataire_id not in autres_baux),
                           key=lambda c: (c.locataire_id not in ids, c.lot_id != bail.lot_id))
        return render(request, "admin/patrimoine/bail/importer_garant.html", {
            **self.admin_site.each_context(request), "title": "Importer un garant d'une candidature", "bail": bail,
            "candidatures": [{"c": c, "conseillee": c.locataire_id in ids or c.lot_id == bail.lot_id} for c in proposees],
            "retour": retour, "opts": self.model._meta,
        })

    def changelist_view(self, request, extra_context=None):
        anciens = [k for k in request.GET if k.startswith("date_debut__")]
        if anciens:
            params = request.GET.copy()
            for k in anciens:
                del params[k]
            return redirect(f"{request.path}?{params.urlencode()}" if params else request.path)
        return super().changelist_view(request, extra_context)
    fieldsets = [
        (None, {"fields": [("lot", "type"), "locataires", ("date_debut", "date_fin"), "confirmer_occupation", "destination", ("actif", "signe_le")]}),
        ("Conditions financières", {"fields": [("loyer_initial", "loyer_hc"), ("charges", "mode_charges"), ("depot_mois", "depot_garantie", "etat_depot"), "jour_echeance", "paiement_a_echoir"]}),
        ("Préavis (garage / parking)", {"classes": ["bail-garage"], "fields": [("preavis_bailleur_mois", "preavis_locataire_mois")],
                                        "description": "Garage ou parking loué seul (Code civil, durée indéterminée) : délais de congé écrits "
                                                       "dans le bail de garage. Les baux d'habitation suivent la loi de 1989."}),
        ("Réduction temporaire", {"classes": ["identite-lot"], "fields": [("reduction_montant", "reduction_debut", "reduction_fin")],
                                  "description": "Montant déduit du loyer hors charges chaque mois entre ces deux dates (au prorata des jours si la période "
                                                 "commence ou finit en cours de mois). Les loyers non encore réglés sont recalculés à l'enregistrement."}),
        ("Garantie", {"fields": [("type_garantie", "detail_garantie")], "description": "Les personnes qui se portent caution se saisissent dans « Garants (cautions) »."}),
        ("Relevés des compteurs", {"fields": [("pdl_electricite", "elec_hp_entree", "elec_hp_sortie"),
                                              ("heures_creuses", "elec_hc_entree", "elec_hc_sortie"),
                                              ("plages_heures_creuses", "index_elec_entree", "index_elec_sortie"),
                                              ("pce_gaz", "index_gaz_entree", "index_gaz_sortie"),
                                              ("compteur_eau", "index_eau_froide_entree", "index_eau_froide_sortie"),
                                              ("compteur_eau_chaude", "index_eau_chaude_entree", "index_eau_chaude_sortie")],
                                   "classes": ["releves-compteurs"],
                                   "description": "Index relevés à l'entrée et à la sortie : ils sont repris automatiquement dans les états des lieux "
                                                  "(et inversement, un index saisi dans un état des lieux complète le bail)."}),
        ("Zone tendue", {"classes": ["collapse"], "fields": [("loyer_reference", "loyer_reference_majore"), ("complement_loyer", "complement_loyer_motif"),
                                                            ("loyer_precedent", "date_loyer_precedent", "date_revision_precedente")],
                         "description": "À remplir si le bien est en zone tendue ou soumis à l'encadrement des loyers (cases sur la fiche du bien). "
                                        "Loyer de référence : sur le site de la préfecture ou de la métropole (ex. Lyon : loyers.grandlyon.com)."}),
        ("Révision annuelle et rappels", {"fields": [("revision_annuelle", "rappel_revision"), ("irl_trimestre", "irl_valeur", "irl_date_parution"), "indice_reference", "date_derniere_revision", ("date_attestation_assurance", "rappel_assurance"), "assurance_non_disponible",
                                                     ("duree_annees", "rappel_conge_vente"), "echeance_conge"],
                                          "description": format_html(
                                              '🔗 <a href="{}" target="_blank" rel="noopener">Voir l\'indice IRL sur insee.fr</a> '
                                              "(valeurs de chaque trimestre et dates de parution). Nouveau bail : le dernier IRL "
                                              'récupéré sur l\'Insee est prérempli (<a href="{}">Indices IRL</a>).', IRL_INSEE_URL,
                                              "/admin/patrimoine/indiceirl/")}),
        ("Historique des révisions", {"fields": ["historique"]}),
        ("Clauses particulières", {"fields": ["notes"]}),
        ("Envois automatiques", {"fields": ["quittance_auto", "avis_auto", "relance_auto", "assurance_auto"],
                                 "classes": ["envois-auto-bail"],
                                 "description": mark_safe(
                                     "Ce que l'appli envoie au locataire pour ce bail : « Envoyer seul », « Me demander » (prêt, à "
                                     "valider dans À faire) ou « Éteint ». Tout est éteint par défaut. Délais et textes communs : "
                                     '<a href="/reglages/envois/">Paramètres › Envois automatiques</a>.')}),
        ("Garants", {"fields": ["importer_garant"]}),
        ("Pièces annexées", {"fields": ["annexes"],
                             "description": "Cochez les pièces jointes à ce bail : seules leurs lignes restent dans le tableau « Annexes » du bail Word "
                                            "(📎 = document à remettre, téléchargeable dans « Documents pré-remplis »). Sans garant, la ligne "
                                            "« Acte de caution solidaire » et la colonne « LA CAUTION » des signatures sont retirées."}),
        ("Documents pré-remplis", {"fields": ["documents"]}),
    ]
    inlines = [GarantBailInline, MouvementDepotInline]

    @admin.display(description="détenu aujourd'hui")
    def etat_depot(self, obj):
        """Solde du dépôt avec « Encaisser », « Restituer » et le reçu : les mouvements se saisissent ici, pas dans la liste."""
        if not obj.pk:
            return "Enregistrez le bail pour encaisser le dépôt."
        detenu = obj.depot_detenu
        boutons = []
        if detenu < obj.depot_garantie:
            boutons.append((reverse("depot_bail", args=[obj.pk, "encaisser"]), "button", "Encaisser"))
        if detenu > 0:
            boutons.append((reverse("depot_bail", args=[obj.pk, "restituer"]), "button annuler", "Restituer"))
        if obj.depot_garantie:
            boutons.append((reverse("recu_depot_bail", args=[obj.pk]), "lien-recu", "Créer le reçu (Word)"))
            boutons.append((reverse("envoyer_recu_depot", args=[obj.pk]), "lien-recu", "Envoyer le reçu au locataire"))
        return format_html('<span class="depot-detenu">{}</span>{}', fiches.eur(detenu),
                           format_html_join("", ' <a class="{1}" href="{0}">{2}</a>', boutons))

    @admin.display(description="documents")
    def documents(self, obj):
        if not obj.pk:
            return "Enregistrez le bail pour générer les documents."
        edl_tel = format_html(
            "<p style='margin:0 0 10px'><strong>État des lieux sur téléphone :</strong> <a href='{}'>entrée</a> · <a href='{}'>sortie</a>"
            " <span class='help'>(pièce par pièce, photos horodatées, signature à l'écran)</span></p>",
            reverse("edl_commencer", args=[obj.pk, "entree"]), reverse("edl_commencer", args=[obj.pk, "sortie"]))
        liens = [
            (reverse("revision_loyer", args=[obj.pk]), "Réviser le loyer"),
            (reverse("document_bail", args=[obj.pk]), "Résumé du bail (PDF de l'appli)"),
            (reverse("document_edl_vierge", args=[obj.pk, "entree"]), "Fiche d'état des lieux d'entrée"),
            (reverse("document_edl_vierge", args=[obj.pk, "sortie"]), "Fiche d'état des lieux de sortie"),
        ]
        if obj.lot.meuble or obj.type in (Bail.Type.MEUBLE, Bail.Type.ETUDIANT, Bail.Type.MOBILITE):
            liens += [
                (reverse("document_inventaire", args=[obj.pk, "entree"]), "Inventaire du mobilier (entrée)"),
                (reverse("document_inventaire", args=[obj.pk, "sortie"]), "Inventaire du mobilier (sortie)"),
            ]
        mes_modeles = []
        for m in ModeleDocument.objects.filter(actif=True):
            if not m.convient(obj):
                continue
            url = reverse("remplir_modele", args=[m.pk, obj.pk])
            if m.type == ModeleDocument.Type.EDL:
                mes_modeles += [(url + "?edl=entree", f"{m.nom} – entrée"), (url + "?edl=sortie", f"{m.nom} – sortie")]
            elif m.type == ModeleDocument.Type.CAUTION and not obj.garants.exists():
                continue
            else:
                mes_modeles.append((url, m.nom))
        from ..annexes_bail import annexes_cochees, pieces_dpe_du_lot

        liens_annexes = [(reverse("annexe_bail", args=[a.pk]), a.nom) for a in annexes_cochees(obj) if a.a_un_fichier]
        liens_annexes += [(reverse("lot_fichier_dpe", args=[obj.lot_id, champ]), libelle) for champ, libelle in pieces_dpe_du_lot(obj)]
        bloc_annexes = ""
        if liens_annexes:
            bloc_annexes = format_html(
                "<p style='margin-top:10px'><strong>Annexes à joindre :</strong> {} · <a href='{}'>Toutes (zip)</a></p>",
                format_html_join(" · ", '<a href="{}" target="_blank">{}</a>', liens_annexes),
                reverse("annexes_du_bail_zip", args=[obj.pk]))
        bloc_word = ""
        if mes_modeles:
            bloc_word = format_html(
                "<p style='margin-top:10px'><strong>Mes modèles Word :</strong> {}</p>",
                format_html(" · ".join('<a href="{}">{}</a>' for _ in mes_modeles), *[x for l in mes_modeles for x in l]))
        return format_html(
            "{}{}{}{}{}<p class='help'>Les champs manquants restent vides : complétez la fiche du lot, du locataire ou du propriétaire. "
            "Vérifiez le bail avec le modèle officiel (décret n° 2015-587) avant signature. Vos modèles Word se gèrent dans le menu Modèles.</p>",
            self._bloc_signature(obj), edl_tel,
            format_html(" · ".join('<a href="{}" target="_blank">{}</a>' for _ in liens), *[x for l in liens for x in l]), bloc_word,
            bloc_annexes,
        )

    @staticmethod
    def _bloc_signature(obj):
        """Signature électronique dans l'appli : envoyer le bail, ou voir où en est la signature."""
        from ..signature import etat_bail

        etat = etat_bail(obj)
        if etat is None:
            return format_html("<p style='margin:0 0 10px'><strong>Signature électronique :</strong> <a href='{}'>Envoyer le bail pour signature</a>"
                               " <span class='help'>(lien par mail, code de confirmation, signature au doigt, exemplaires signés envoyés à chacun)</span></p>",
                               reverse("signature_preparer", args=[obj.pk]))
        suivi = reverse("signature_suivi", args=[obj.pk])
        if etat["en_cours"]:
            return format_html("<p style='margin:0 0 10px'><strong>Signature électronique :</strong> en cours, {} signature{} sur {} · <a href='{}'>Suivre</a></p>",
                               etat["faits"], "s" if etat["faits"] > 1 else "", etat["total"], suivi)
        return format_html("<p style='margin:0 0 10px'><strong>Signature électronique :</strong> ✓ signé par tous le {} · <a href='{}'>Voir les documents signés</a></p>",
                           f"{timezone.localtime(etat['termine_le']):%d/%m/%Y}" if etat["termine_le"] else "", suivi)

    @admin.display(description="locataires", ordering="locataires__nom")
    def liste_locataires(self, obj):
        return ", ".join(str(l) for l in obj.locataires.all()) or "(sans locataire)"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("lot__bien").prefetch_related("locataires")

    @admin.display(description="loyer initial (€)", ordering="loyer_initial")
    def colonne_loyer_initial(self, obj):
        return obj.loyer_initial

    @admin.display(description="loyer actuel (€)", ordering="loyer_hc")
    def colonne_loyer_actuel(self, obj):
        return obj.loyer_hc

    STATUTS_REVISION = {
        "appliquee": ("Appliquée", "ok"), "calculee": ("Calculée, pas encore appliquée", "attention"),
        "sans_detail": ("Faite (détail non enregistré)", ""), "a_faire": ("À faire", "attention"),
        "manquee": ("Non appliquée", "alerte"), "pas_de_clause": ("Pas de révision prévue au bail", ""),
        "non_revisee": ("Non révisée (choix)", ""),
    }

    @admin.display(description="")
    def historique(self, obj):
        if not obj.pk:
            return "–"
        lignes = obj.historique_revisions()
        euros = lambda v: f"{v:,.2f} €".replace(",", " ").replace(".", ",") if v is not None else ""
        corps = []
        for l in reversed(lignes):
            r, (statut, classe) = l["revision"], self.STATUTS_REVISION[l["statut"]]
            if l.get("decision"):
                statut = f"Non révisée (choix du {l['decision']:%d/%m/%Y})"
            if r:
                cellules = (euros(r.ancien_loyer), f"{r.ancien_irl}", f"{r.nouvel_irl} ({r.trimestre})",
                            f"+{l['pourcentage']:.2f} %".replace(".", ",") if l["pourcentage"] is not None else "", euros(r.nouveau_loyer), f"{r.date_effet:%d/%m/%Y}")
            else:
                cellules = ("", "", "", "", "", f"{l['anniversaire']:%d/%m/%Y}")
            corps.append(format_html("<tr><td>{}</td>" + "<td>{}</td>" * 6 + '<td><span class="statut-revision {}">{}</span></td></tr>',
                                     l["anniversaire"].year, *cellules, classe, statut))
        if not corps:
            return "Première révision à la date anniversaire du bail, le " + obj.prochaine_revision().strftime("%d/%m/%Y") if obj.prochaine_revision() else "Aucune révision."
        tableau = format_html(
            '<table class="historique-revisions"><thead><tr><th>Année</th><th>Loyer avant révision</th><th>Indice de référence</th>'
            "<th>Nouvel indice</th><th>Hausse</th><th>Nouveau loyer</th><th>Date d'application</th><th>Statut</th></tr></thead><tbody>{}</tbody></table>",
            format_html("".join(["{}"] * len(corps)), *corps),
        )
        lien = reverse("admin:patrimoine_revisionloyer_changelist") + f"?bail__id__exact={obj.pk}"
        return format_html('{}<p class="help">Loyer initial {} · loyer actuel {}. <a href="{}">Voir les révisions enregistrées</a> · <a href="{}">Réviser le loyer</a></p>',
                           tableau, euros(obj.loyer_initial), euros(obj.loyer_hc), lien, reverse("revision_loyer", args=[obj.pk]))

    @admin.display(description="loyer CC (€)")
    def loyer_cc(self, obj):
        return obj.loyer_cc


class EntreePhotosCompteur(forms.ClearableFileInput):
    allow_multiple_selected = True


class ChampPhotosCompteur(forms.FileField):
    widget = EntreePhotosCompteur

    def clean(self, data, initial=None):
        if isinstance(data, (list, tuple)):
            return [super(ChampPhotosCompteur, self).clean(d, initial) for d in data if d]
        fichier = super().clean(data, initial)
        return [fichier] if fichier else []


class EtatDesLieuxForm(forms.ModelForm):
    """Formulaire de l'état des lieux (fiche papier) : électricité en heures pleines / creuses (stockée « HP … / HC … »,
    comme dans la saisie pièce par pièce et sur le bail) et photos des compteurs (mêmes photos que la saisie sur téléphone)."""

    elec_hp = forms.CharField(label="Électricité heures pleines (HP)", max_length=40, required=False)
    elec_hc = forms.CharField(label="Électricité heures creuses (HC)", max_length=40, required=False)
    photos_electricite = ChampPhotosCompteur(label="Photos compteur électricité", required=False)
    photos_gaz = ChampPhotosCompteur(label="Photos compteur gaz", required=False)
    photos_eau_froide = ChampPhotosCompteur(label="Photos compteur eau froide", required=False)
    photos_eau_chaude = ChampPhotosCompteur(label="Photos compteur eau chaude", required=False)

    class Meta:
        model = EtatDesLieux
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from ..edl import COMPTEURS, photos_compteurs, separer_hp_hc

        if "compteur_electricite" in self.fields:
            self.fields["compteur_electricite"].label = "ou index électricité unique"
            self.fields["compteur_electricite"].help_text = "Compteur sans heures creuses"
            hp, hc, base = separer_hp_hc(self.initial.get("compteur_electricite", ""))
            self.initial.update({"elec_hp": hp, "elec_hc": hc, "compteur_electricite": base})
        existantes = photos_compteurs(self.instance) if self.instance.pk else {}
        for code, _, _ in COMPTEURS:
            champ = self.fields.get(f"photos_{code}")
            if champ is None:
                continue
            champ.widget.attrs.update({"accept": "image/*", "multiple": True})
            photos = existantes.get(code, [])
            if photos:
                champ.help_text = format_html_join(
                    "", '<label class="photo-compteur" style="display:inline-block;margin:4px 8px 0 0;text-align:center">'
                        '<a href="{}" target="_blank"><img src="{}" alt="Photo du compteur" style="height:70px;border-radius:4px;display:block"></a>'
                        '<small>{}</small><br><input type="checkbox" name="supprimer_photo_compteur" value="{}"> supprimer</label>',
                    ((reverse("fichier_prive", args=[p.image.name]), reverse("fichier_prive", args=[p.image.name]),
                      f"{timezone.localtime(p.recue_le):%d/%m %H:%M}", p.pk) for p in photos))
            else:
                champ.help_text = "Une ou plusieurs photos de l'index (téléphone ou PC)."

    def clean(self):
        from ..edl import assembler_hp_hc

        donnees = super().clean()
        if "compteur_electricite" in self.fields:
            donnees["compteur_electricite"] = assembler_hp_hc(donnees.get("elec_hp"), donnees.get("elec_hc"),
                                                              donnees.get("compteur_electricite"))[:50]
        return donnees


@admin.register(EtatDesLieux)
class EtatDesLieuxAdmin(admin.ModelAdmin):
    form = EtatDesLieuxForm
    date_hierarchy = "date"
    navigation_par = "annee"
    list_display = ["date", "type", "bail", "statut", "document"]
    list_filter = ["type", "bail__lot__bien__proprietaire"]
    readonly_fields = ["saisie", "document", "photos_des_compteurs"]
    fields = ["saisie", "bail", "type", "date", ("elec_hp", "elec_hc"), ("compteur_electricite", "photos_electricite"),
              ("compteur_gaz", "photos_gaz"), ("compteur_eau_froide", "photos_eau_froide"), ("compteur_eau_chaude", "photos_eau_chaude"),
              "nb_cles", "nouvelle_adresse", "observations", "document"]
    fields_signe = ["saisie", "bail", "type", "date", ("compteur_electricite", "compteur_gaz"), ("compteur_eau_froide", "compteur_eau_chaude"),
                    "photos_des_compteurs", "nb_cles", "nouvelle_adresse", "observations", "document"]

    def get_fields(self, request, obj=None):
        """Signé (ou consultation seule) : les index tels qu'enregistrés et les photos en lecture, sans champ d'envoi."""
        if obj and not self.has_change_permission(request, obj):
            return self.fields_signe
        return self.fields

    @admin.display(description="photos des compteurs")
    def photos_des_compteurs(self, obj):
        from ..edl import COMPTEURS, photos_compteurs

        if not obj or not obj.pk:
            return "–"
        photos = photos_compteurs(obj)
        blocs = [(libelle, photos.get(code, [])) for code, libelle, _ in COMPTEURS if photos.get(code)]
        if not blocs:
            return "Aucune photo"
        return format_html_join(mark_safe("<br>"), "<strong>{}</strong> : {}", (
            (libelle, format_html_join(" ", '<a href="{}" target="_blank"><img src="{}" alt="Photo du compteur" style="height:70px;border-radius:4px;vertical-align:middle"></a>',
                                       ((reverse("fichier_prive", args=[p.image.name]),) * 2 for p in liste)))
            for libelle, liste in blocs))

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        from ..edl import COMPTEURS, enregistrer_photo

        a_supprimer = [pk for pk in request.POST.getlist("supprimer_photo_compteur") if pk.isdigit()]
        for photo in PhotoEDL.objects.filter(edl=obj, element__isnull=True, pk__in=a_supprimer):
            photo.image.delete(save=False)
            photo.delete()
        for code, _, _ in COMPTEURS:
            for fichier in (form.cleaned_data.get(f"photos_{code}") or [])[:5]:
                try:
                    enregistrer_photo(None, fichier, edl=obj, compteur=code)
                except Exception:
                    messages.error(request, f"La photo « {fichier.name} » n'a pas pu être lue (format non reconnu).")

    def has_change_permission(self, request, obj=None):
        """Signé : plus rien ne se modifie (la fiche reste consultable), sinon l'empreinte ne correspondrait plus."""
        if obj and obj.signe:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj and obj.signe:
            return False
        return super().has_delete_permission(request, obj)

    @admin.display(description="statut")
    def statut(self, obj):
        if obj.signe:
            return format_html('<a class="pill ok" href="{}">Signé le {}</a>', reverse("edl_resume", args=[obj.pk]), f"{timezone.localtime(obj.signe_le):%d/%m/%Y}")
        if obj.elements.exists():
            return format_html('<a class="pill orange" href="{}">En cours</a>', reverse("edl_saisie", args=[obj.pk]))
        return "Fiche papier"

    @admin.display(description="saisie pièce par pièce")
    def saisie(self, obj):
        if not obj or not obj.pk:
            return "Plus simple : depuis la fiche du bail, « Faire l'état des lieux sur téléphone »."
        if obj.signe:
            return format_html('Signé et verrouillé le {}. <a href="{}">Voir l\'état des lieux signé et vérifier son intégrité</a>',
                               f"{timezone.localtime(obj.signe_le):%d/%m/%Y à %H:%M:%S}", reverse("edl_resume", args=[obj.pk]))
        texte = "Continuer la saisie pièce par pièce" if obj.elements.exists() else "Saisir pièce par pièce sur téléphone (photos, signatures)"
        return format_html('<a class="button" href="{}">{}</a>', reverse("edl_saisie", args=[obj.pk]), texte)

    @admin.display(description="document")
    def document(self, obj):
        if not obj.pk:
            return "Enregistrez pour générer la fiche pré-remplie."
        texte = "PDF avec photos et signatures" if obj.elements.exists() else "Fiche PDF pré-remplie"
        return format_html('<a href="{}" target="_blank">{}</a>', reverse("document_edl", args=[obj.pk]), texte)


class GarantActifFilter(admin.SimpleListFilter):
    title = "statut"
    parameter_name = "actif"

    def lookups(self, request, model_admin):
        return [("oui", "Actifs"), ("non", "Anciens"), ("tous", "Tous")]

    def choices(self, changelist):
        valeur = self.value() or "oui"
        for code, libelle in self.lookup_choices:
            yield {"selected": valeur == code, "query_string": changelist.get_query_string({self.parameter_name: code}), "display": libelle}

    def queryset(self, request, queryset):
        """Actif = garant d'un bail en cours."""
        valeur = self.value() or "oui"
        if valeur == "oui":
            return queryset.filter(bail__actif=True)
        if valeur == "non":
            return queryset.exclude(bail__actif=True)
        return queryset


@admin.register(Garant)
class GarantAdmin(admin.ModelAdmin):
    list_display = ["__str__", "locataire", "bail", "type_caution", "montant_max", "acte"]
    list_filter = [GarantActifFilter, "bail__lot__bien__proprietaire"]
    search_fields = ["nom", "prenom", "locataire__nom", "locataire__prenom"]

    @admin.display(description="acte")
    def acte(self, obj):
        if obj.bail_id:
            url = reverse("acte_cautionnement", args=[obj.pk])
            return format_html('<a href="{}">Word</a> · <a href="{}?format=pdf" target="_blank">PDF</a>', url, url)
        return "–"


@admin.register(IndiceIRL)
class IndiceIRLAdmin(admin.ModelAdmin):
    """Loyers › Indices IRL : valeurs récupérées chaque nuit sur l'Insee ; ajout à la main si l'Insee ne répond pas."""

    list_display = ["libelle_court", "valeur", "variation", "date_parution", "source", "mis_a_jour"]
    list_filter = ["source", "trimestre"]
    fields = [("annee", "trimestre"), "valeur", "date_parution"]
    change_list_template = "admin/patrimoine/indiceirl/change_list.html"

    @admin.display(description="trimestre", ordering="annee")
    def libelle_court(self, obj):
        return obj.libelle

    @admin.display(description="sur un an")
    def variation(self, obj):
        v = obj.variation_annuelle
        return "–" if v is None else f"{'+' if v >= 0 else ''}{v} %".replace(".", ",")

    def save_model(self, request, obj, form, change):
        obj.source = "manuel"  # la prochaine récupération Insee la remplacera par la valeur officielle
        super().save_model(request, obj, form, change)

    def get_urls(self):
        return [path("insee/", self.admin_site.admin_view(self.depuis_insee), name="patrimoine_indiceirl_insee")] + super().get_urls()

    def depuis_insee(self, request):
        from .. import irl

        if request.method == "POST" and self.has_add_permission(request):
            try:
                messages.success(request, "Insee : " + irl.recuperer())
            except Exception as e:  # noqa: BLE001 — l'Insee injoignable : on le dit, la saisie à la main reste possible
                messages.error(request, f"L'Insee ne répond pas ({e.__class__.__name__}). Réessayez plus tard ou ajoutez l'indice à la main.")
        return redirect("admin:patrimoine_indiceirl_changelist")

    def changelist_view(self, request, extra_context=None):
        from ..models import ExecutionTache

        tache = ExecutionTache.objects.filter(code="quotidienne").first()
        ligne = next((l for l in (tache.resultat if tache else "").splitlines() if l.startswith("Indices IRL")), "")
        if ligne and tache.jour:
            ligne += f" (tâche du {tache.jour:%d/%m/%Y})"
        return super().changelist_view(request, {"derniere_recuperation": ligne, **(extra_context or {})})
