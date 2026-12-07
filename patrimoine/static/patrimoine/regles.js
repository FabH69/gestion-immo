// Règles apprises : n'afficher dans chaque fiche que les champs utiles pour le choix « Alors ».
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
  document.addEventListener("change", function (e) {
    if (e.target.matches('#regles-group select[name$="-action"]')) maj(e.target.closest("tr"));
  });
  document.addEventListener("formset:added", tout);
  document.addEventListener("DOMContentLoaded", tout);
})();
