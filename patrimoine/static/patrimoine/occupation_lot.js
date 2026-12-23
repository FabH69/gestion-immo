// Formulaire du bail : alerte « logement déjà loué » dès le choix du lot (ou des dates), avec le locataire en place et
// ses dates. Même règle que l'enregistrement (BailForm.verifier_occupation) : un bail qui commence après la fin de
// l'autre ne déclenche rien ; la colocation se fait dans un seul bail. La case « Enregistrer quand même » n'apparaît
// que lorsqu'il y a un chevauchement (ou une erreur sur le lot après enregistrement).
document.addEventListener("DOMContentLoaded", () => {
  const lot = document.getElementById("id_lot");
  if (!lot || !lot.dataset.occupation) return;
  const occupation = JSON.parse(lot.dataset.occupation);
  const debut = document.getElementById("id_date_debut");
  const fin = document.getElementById("id_date_fin");
  const actif = document.getElementById("id_actif");
  const confirmer = document.getElementById("id_confirmer_occupation");
  const ligneConfirmer = confirmer && confirmer.closest(".form-row");
  const erreurLot = lot.closest(".form-row")?.querySelector(".errorlist");

  const versIso = v => {
    v = (v || "").trim();
    let m = v.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (m) return v;
    m = v.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
    return m ? `${m[3]}-${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}` : null;
  };
  const fr = iso => iso.split("-").reverse().join("/");

  const alerte = document.createElement("div");
  alerte.className = "alerte-occupation";
  alerte.setAttribute("role", "alert");
  alerte.style.cssText = "margin:8px 0;padding:8px 12px;border-radius:6px;background:#fde3e3;color:#a12020;border:1px solid #f3b5b5;";
  alerte.style.display = "none";
  (lot.closest(".related-widget-wrapper") || lot).insertAdjacentElement("afterend", alerte);

  let touche = false;
  const maj = evenement => {
    if (evenement) touche = true;
    const baux = occupation[lot.value] || [];
    const d = versIso(debut && debut.value);
    const f = versIso(fin && fin.value);
    let conflits, texte;
    if (!d) {
      // pas encore de date de début : on signale le bail en cours, s'il y en a un
      const auj = new Date().toISOString().slice(0, 10);
      conflits = baux.filter(([bd, bf]) => bd <= auj && (bf === null || bf >= auj));
      texte = "Ce logement est actuellement loué à ";
    } else if (!f && actif && !actif.checked) {
      conflits = [];
    } else {
      conflits = baux.filter(([bd, bf]) => (bf === null || bf >= d) && (!f || bd <= f));
      texte = "Ce logement est déjà loué sur ces dates à ";
    }
    if (conflits.length) {
      alerte.textContent = texte + conflits.map(([bd, bf, noms]) =>
        bf === null ? `${noms} depuis le ${fr(bd)} (bail sans date de fin)` : `${noms} du ${fr(bd)} au ${fr(bf)}`).join(" ; ") + ". ";
      const fins = conflits.map(([, bf]) => bf);
      if (fins.every(bf => bf !== null)) {
        // le départ est déjà connu (date de fin du bail, mise aussi par le changement de locataire) : rien à faire avant
        const derniere = fins.sort().at(-1);
        const lendemain = new Date(derniere + "T12:00:00");
        lendemain.setDate(lendemain.getDate() + 1);
        alerte.textContent += `Le locataire en place part le ${fr(derniere)} : choisissez une date d'entrée à partir du ` +
          `${fr(lendemain.toISOString().slice(0, 10))}. Colocation : ajoutez le locataire dans le bail existant.`;
      } else {
        alerte.textContent += "Colocation : ajoutez le locataire dans le bail existant. Départ du locataire en place : " +
          "déclarez son départ (Changement de locataire), la date de fin de son bail suivra.";
      }
    }
    alerte.style.display = !conflits.length || (erreurLot && !touche) ? "none" : "";  // après enregistrement refusé, le message du serveur suffit
    const montrer = (conflits.length && d) || erreurLot || confirmer?.checked;
    if (ligneConfirmer) ligneConfirmer.style.display = montrer ? "" : "none";
  };
  // « focus »/« blur » en plus : le calendrier de l'admin remplit la date sans toujours signaler le changement
  [lot, debut, fin, actif].filter(Boolean).forEach(e => ["change", "input", "blur", "focus"].forEach(t => e.addEventListener(t, maj)));
  maj();
});
