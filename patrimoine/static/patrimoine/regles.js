// Règles apprises : n'afficher dans chaque fiche que les champs utiles pour le choix « Alors » ;
// « Dupliquer » demande confirmation puis enregistre la fiche (la copie arrive juste sous la règle, surlignée).
(function () {
  const UTILES = {
    loyer: ["bail"], depot: ["bail"], depense: ["bien", "rubrique", "fournisseur"], pret: ["pret"],
    tresorerie: ["associe"], virement: ["compte_lie"], ignorer: [],
  };
  const VARIABLES = ["bien", "rubrique", "fournisseur", "bail", "pret", "associe", "compte_lie"];
  function maj(ligne) {
    const choix = ligne.querySelector('select[name$="-action"]');
    if (!choix) return;
    const utiles = UTILES[choix.value] || VARIABLES;
    VARIABLES.forEach(function (champ) {
      const td = ligne.querySelector("td.field-" + champ);
      if (td) td.classList.toggle("regle-inutile", !utiles.includes(champ) && !td.querySelector(".errorlist"));
    });
  }
  function tout() { document.querySelectorAll("#regles-group tr.form-row").forEach(maj); }

  function dupliquer(caseDup) {
    const ligne = caseDup.closest("tr");
    const motif = (ligne.querySelector('input[name$="-motif"]') || {}).value || "";
    const ok = window.confirm("Dupliquer la règle « " + motif + " » ?\n\nLa fiche est enregistrée (avec vos autres "
      + "modifications éventuelles) et la copie apparaît juste en dessous, prête à modifier.");
    if (!ok) { caseDup.checked = false; return; }
    const form = caseDup.form;
    const continuer = form.querySelector('[name="_continue"]');
    if (continuer) { continuer.click(); return; }
    const cache = document.createElement("input");
    cache.type = "hidden"; cache.name = "_continue"; cache.value = "1";
    form.appendChild(cache); form.submit();
  }

  function montrerCopie() {
    const m = /^#regle-(\d+)$/.exec(window.location.hash);
    if (!m) return;
    const id = document.querySelector('#regles-group input[name$="-id"][value="' + m[1] + '"]');
    const ligne = id && id.closest("tr");
    if (!ligne) return;
    ligne.classList.add("regle-copie");
    ligne.scrollIntoView({ block: "center" });
    const motif = ligne.querySelector('input[name$="-motif"]');
    if (motif) motif.focus({ preventScroll: true });
  }

  document.addEventListener("change", function (e) {
    if (e.target.matches('#regles-group select[name$="-action"]')) maj(e.target.closest("tr"));
    if (e.target.matches('#regles-group input[name$="-dupliquer"]') && e.target.checked) dupliquer(e.target);
  });
  document.addEventListener("click", function (e) {  // toute la pastille Dupliquer / Supprimer est cliquable
    const td = e.target.closest("#regles-group td.field-dupliquer, #regles-group td.delete");
    if (td && e.target.tagName !== "INPUT") { const c = td.querySelector('input[type="checkbox"]'); if (c) c.click(); }
  });
  document.addEventListener("formset:added", tout);
  document.addEventListener("DOMContentLoaded", function () { tout(); montrerCopie(); });
})();
