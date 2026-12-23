/* Guide de première connexion : écrans de la fenêtre de bienvenue et visite rapide en bulles (patrimoine/premiers_pas.py). */
(function () {
  var fenetre = document.getElementById("pp-bienvenue");
  if (fenetre) {
    var ecrans = fenetre.querySelectorAll(".pp-ecran");
    var aller = function (n) {
      ecrans.forEach(function (e) {
        var actif = e.getAttribute("data-ecran") === String(n);
        e.hidden = !actif;
        e.classList.toggle("actif", actif);
      });
      var bouton = fenetre.querySelector('.pp-ecran[data-ecran="' + n + '"] .pp-bouton.principal');
      if (bouton) bouton.focus();
    };
    fenetre.addEventListener("click", function (e) {
      var b = e.target.closest("[data-aller]");
      if (b) { e.preventDefault(); aller(b.getAttribute("data-aller")); }
    });
    var info = function () {
      var choisi = fenetre.querySelector('input[name="profil"]:checked');
      var simple = !choisi || choisi.getAttribute("data-simple") === "1";
      fenetre.querySelector("[data-info-simple]").hidden = !simple;
      fenetre.querySelector("[data-info-complet]").hidden = simple;
    };
    fenetre.addEventListener("change", info);
    info();
    document.body.style.overflow = "hidden";
    var premier = fenetre.querySelector(".pp-ecran.actif .pp-bouton.principal");
    if (premier) premier.focus();
  }

  var donnees = document.getElementById("pp-visite");
  if (!donnees) return;
  var bulles = JSON.parse(donnees.textContent).map(function (b) {
    var entree = Array.prototype.find.call(document.querySelectorAll("#barre-laterale .menu-entree"), function (a) {
      var s = a.querySelector("span");
      return s && s.textContent.trim() === b.entree;
    });
    return entree ? { el: entree, titre: b.titre, texte: b.texte } : null;
  }).filter(Boolean);
  if (!bulles.length) return;
  var telephone = window.matchMedia("(max-width: 767px)").matches;
  if (telephone) document.body.classList.add("menu-ouvert");
  var bulle = document.createElement("div");
  bulle.className = "pp-bulle";
  bulle.setAttribute("role", "dialog");
  document.body.appendChild(bulle);
  var i = 0, spot = null;

  function finir() {
    if (spot) spot.classList.remove("pp-spot");
    bulle.remove();
    if (telephone) document.body.classList.remove("menu-ouvert");
    var url = new URL(window.location.href);
    url.searchParams.delete("visite");
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }

  function montrer() {
    var b = bulles[i];
    if (spot) spot.classList.remove("pp-spot");
    spot = b.el;
    spot.classList.add("pp-spot");
    spot.scrollIntoView({ block: "nearest" });
    var derniere = i === bulles.length - 1;
    bulle.innerHTML = '<div class="pp-sur">Visite rapide · ' + (i + 1) + " sur " + bulles.length + "</div><h3></h3><p></p>"
      + '<div class="pp-pied"><button type="button" class="pp-lien" data-fin>' + (derniere ? "" : "Passer la visite") + "</button>"
      + '<button type="button" class="pp-bouton" data-suivant>' + (derniere ? "Terminer" : "Suivant") + "</button></div>";
    bulle.querySelector("h3").textContent = b.titre;
    bulle.querySelector("p").textContent = b.texte;
    var r = spot.getBoundingClientRect(), h = bulle.getBoundingClientRect().height, marge = 12;
    if (telephone) {
      bulle.style.top = (r.bottom + marge + h < window.innerHeight ? r.bottom + marge : Math.max(marge, r.top - h - marge)) + "px";
    } else {
      bulle.style.left = (r.right + 16) + "px";
      bulle.style.top = Math.max(marge, Math.min(r.top - 10, window.innerHeight - h - marge)) + "px";
    }
    bulle.querySelector("[data-suivant]").focus();
  }

  bulle.addEventListener("click", function (e) {
    if (e.target.closest("[data-fin]")) return finir();
    if (e.target.closest("[data-suivant]")) {
      if (i === bulles.length - 1) return finir();
      i += 1;
      montrer();
    }
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && bulle.isConnected) finir(); });
  montrer();
})();
