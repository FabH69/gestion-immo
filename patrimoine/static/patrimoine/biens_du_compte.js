// Fiche compte bancaire : n'affiche que les biens du titulaire choisi (+ ceux déjà cochés), « Tout cocher » par bloc.
document.addEventListener("DOMContentLoaded", function () {
  var boite = document.querySelector(".biens-du-compte");
  if (!boite) return;
  var titulaire = document.getElementById("id_proprietaire");
  var autres = boite.querySelector(".bc-autres");
  var toutVoir = false;

  function filtrer() {
    var choisi = titulaire && titulaire.value;
    var caches = 0;
    boite.querySelectorAll(".bc-groupe").forEach(function (g) {
      var visible = toutVoir || !choisi || g.dataset.proprietaire === choisi || g.querySelector("input:checked");
      g.hidden = !visible;
      if (!visible) caches++;
    });
    autres.hidden = caches === 0;
  }
  boite.addEventListener("click", function (e) {
    if (e.target.classList.contains("bc-tout")) {
      var cases = e.target.closest(".bc-groupe").querySelectorAll("input[type=checkbox]");
      var tous = Array.prototype.every.call(cases, function (c) { return c.checked; });
      cases.forEach(function (c) { c.checked = !tous; });
      e.target.textContent = tous ? "Tout cocher" : "Tout décocher";
    } else if (e.target.classList.contains("bc-voir-tout")) {
      toutVoir = true;
      filtrer();
    }
  });
  if (titulaire) titulaire.addEventListener("change", function () { toutVoir = false; filtrer(); });
  filtrer();
});
