"""Explique les loyers d'un logement : baux, loyers (statut, remise, d'où viennent les paiements), paiements reçus et
avances, historique pas encore repris. Sert à comprendre un loyer « payé » à tort ou un impayé disparu.

    python manage.py expliquer_loyers Garage          (nom du bien, du lot ou du locataire, un mot suffit)
    python manage.py expliquer_loyers Chazay --depuis 2026-06"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from patrimoine.models import Bail, EncaissementHistorique, LigneReleve, Lot


def _e(x):
    return f"{x:,.2f}".replace(",", " ").replace(".", ",") + " €"


class Command(BaseCommand):
    help = "Explique les loyers d'un logement (baux, loyers, paiements, avances)"

    def add_arguments(self, parser):
        parser.add_argument("texte", help="Nom du bien, du lot ou d'un locataire")
        parser.add_argument("--depuis", help="Premier mois affiché, AAAA-MM (par défaut : janvier de l'an dernier)")

    def handle(self, *args, **options):
        t = options["texte"]
        if options["depuis"]:
            a, m = map(int, options["depuis"].split("-"))
            depuis = date(a, m, 1)
        else:
            depuis = date(date.today().year - 1, 1, 1)
        lots = Lot.objects.filter(Q(designation__icontains=t) | Q(bien__nom__icontains=t)
                                  | Q(baux__locataires__nom__icontains=t) | Q(baux__locataires__prenom__icontains=t)).distinct()
        if not lots:
            raise CommandError(f"Aucun logement trouvé pour « {t} ».")
        w = self.stdout.write
        for lot in lots.select_related("bien"):
            w(f"\n=== {lot.bien.nom} – {lot.designation} (lot {lot.pk}) ===")
            for bail in Bail.objects.filter(lot=lot).order_by("date_debut").prefetch_related("locataires"):
                noms = ", ".join(str(l) for l in bail.locataires.all())
                w(f"\nBail {bail.pk} : {noms} | du {bail.date_debut:%d/%m/%Y} au {bail.date_fin:%d/%m/%Y}" if bail.date_fin else
                  f"\nBail {bail.pk} : {noms} | depuis le {bail.date_debut:%d/%m/%Y}")
                w(f"  actif={bail.actif} | loyer {_e(bail.loyer_hc)} + charges {_e(bail.charges)} | échéance le {bail.jour_echeance}")
                for e in bail.echeances.filter(periode__gte=depuis).order_by("periode", "nature").prefetch_related("paiements__versement"):
                    remise = f" | remise {_e(e.remise)} « {e.motif_remise} »" if e.remise else ""
                    detail = f" (loyer {_e(e.loyer_hc)} + charges {_e(e.charges)})" if e.charges else ""
                    w(f"  Loyer {e.periode:%m/%Y} ({e.pk}) dû {_e(e.total)}{detail} payé {_e(e.montant_paye)} reste {_e(e.reste_du)} "
                      f"[{e.get_statut_display()}]{remise}")
                    for p in e.paiements.all():
                        v = p.versement
                        ligne = LigneReleve.objects.filter(versement=v).first()
                        releve = (f" | relevé {ligne.date:%d/%m/%Y} « {ligne.libelle[:40]} »"
                                  f"{' validée toute seule' if ligne.validee_auto else ''}") if ligne else ""
                        w(f"      {_e(p.montant)} le {p.date:%d/%m/%Y} ← paiement reçu {v.pk} du {v.date:%d/%m/%Y} "
                          f"({_e(v.montant)}, {v.get_mode_display()}) « {(p.notes or v.notes)[:60]} »{releve}")
                for v in bail.versements.filter(date__gte=depuis).order_by("date"):
                    av = v.avance
                    if v.annule or av:
                        etat = f"ANNULÉ « {v.motif_annulation} »" if v.annule else f"avance non utilisée {_e(av)}"
                        w(f"  Paiement reçu {v.pk} du {v.date:%d/%m/%Y} {_e(v.montant)} : {etat}")
            for h in EncaissementHistorique.objects.filter(lot=lot, mois__gte=depuis).order_by("mois"):
                w(f"  Historique pas repris : {h.mois:%m/%Y} {_e(h.montant)}")
