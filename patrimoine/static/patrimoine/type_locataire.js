// Fiche locataire : « Particulier » ou « Société ». Société : le bloc Société s'affiche (dénomination, SIREN, RCS, siège)
// et le bloc Identité devient celui du représentant légal.
document.addEventListener("DOMContentLoaded", function () {
  var choix = document.querySelectorAll("input[name='type_personne']");
  var societe = document.querySelector("fieldset.bloc-societe");
  if (!choix.length || !societe) return;
  var identite = Array.prototype.find.call(document.querySelectorAll("fieldset"), function (f) {
    var h = f.querySelector("h2"); return h && /^(Identité|Représentant légal)/.test(h.textContent.trim());
  });
  var titre = identite && identite.querySelector("h2");
  function valeur() { var c = document.querySelector("input[name='type_personne']:checked"); return c ? c.value : "particulier"; }
  function maj() {
    var estSociete = valeur() === "societe";
    societe.style.display = estSociete ? "" : "none";
    if (titre) titre.textContent = estSociete ? "Représentant légal de la société" : "Identité";
    ["date_naissance", "lieu_naissance", "nationalite", "adresse_actuelle"].forEach(function (nom) {
      var champ = document.getElementById("id_" + nom);
      var bloc = champ && (champ.closest(".fieldBox") || champ.closest(".form-row"));
      if (bloc) bloc.style.display = estSociete ? "none" : "";
    });
  }
  Array.prototype.forEach.call(choix, function (c) { c.addEventListener("change", maj); });
  maj();
});
