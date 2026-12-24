/* Bulle « Une question ? » (patrimoine/faq.py) : recherche dans les questions-réponses, sur place, sans rien envoyer. */
(function () {
  var donnees = document.getElementById("qa-questions"), bouton = document.getElementById("qa-bouton"),
      panneau = document.getElementById("qa-panneau");
  if (!donnees || !bouton || !panneau) return;
  var questions = JSON.parse(donnees.textContent), champ = document.getElementById("qa-recherche"),
      liste = document.getElementById("qa-liste"), sous = document.getElementById("qa-sous"), rien = document.getElementById("qa-rien");
  var VIDES = ["le", "la", "les", "un", "une", "des", "de", "du", "d", "l", "a", "au", "aux", "et", "ou", "je", "j", "mon", "ma", "mes",
               "est", "comment", "ou", "quoi", "que", "qu", "on", "en", "pour", "faire", "trouver", "il", "y", "ce", "ca", "sur"];

  function normaliser(t) {
    return (t || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]+/g, " ").trim();
  }
  function mots(t) {
    return normaliser(t).split(" ").filter(function (m) { return m && VIDES.indexOf(m) < 0; });
  }
  // mot cherché retrouvé dans un mot du texte : début commun (dépôt / dépôts, quittance / quittances)
  function trouve(cherche, texte) {
    var racine = cherche.length > 4 ? cherche.slice(0, cherche.length - 1) : cherche;
    return texte.some(function (m) { return m.indexOf(racine) === 0 || (m.length > 3 && cherche.indexOf(m) === 0); });
  }
  questions.forEach(function (q) {
    q.mq = mots(q.q); q.mm = mots(q.m); q.mr = mots(q.r);
  });

  function score(q, cherches) {
    var total = 0, manquants = 0;
    cherches.forEach(function (c) {
      var s = (trouve(c, q.mq) ? 3 : 0) + (trouve(c, q.mm) ? 2 : 0) + (trouve(c, q.mr) ? 1 : 0);
      if (!s) manquants++;
      total += s;
    });
    return manquants === cherches.length ? 0 : total - manquants;
  }

  function element(q, ouvert) {
    var li = document.createElement("li"), titre = document.createElement("button"), corps = document.createElement("div");
    li.className = "qa-item" + (ouvert ? " ouvert" : "");
    titre.type = "button"; titre.className = "qa-question"; titre.textContent = q.q;
    titre.setAttribute("aria-expanded", ouvert ? "true" : "false");
    corps.className = "qa-reponse";
    var p = document.createElement("p"); p.textContent = q.r; corps.appendChild(p);
    if (q.u) {
      var a = document.createElement("a"); a.href = q.u; a.className = "qa-aller"; a.textContent = "Ouvrir « " + q.b + " » →";
      corps.appendChild(a);
    }
    titre.addEventListener("click", function () {
      var o = !li.classList.contains("ouvert");
      li.classList.toggle("ouvert", o); titre.setAttribute("aria-expanded", o ? "true" : "false");
    });
    li.appendChild(titre); li.appendChild(corps);
    return li;
  }

  function afficher() {
    var cherches = mots(champ.value), resultats;
    if (!cherches.length) {
      resultats = questions.filter(function (q) { return q.f; });
      sous.textContent = "Questions fréquentes";
    } else {
      resultats = questions.map(function (q) { return [score(q, cherches), q]; })
        .filter(function (x) { return x[0] > 0; })
        .sort(function (a, b) { return b[0] - a[0]; }).slice(0, 6).map(function (x) { return x[1]; });
      sous.textContent = resultats.length ? "Réponses" : "";
    }
    liste.innerHTML = "";
    resultats.forEach(function (q, i) { liste.appendChild(element(q, cherches.length > 0 && i === 0)); });
    rien.hidden = resultats.length > 0;
  }

  function ouvrir() {
    panneau.hidden = false; bouton.setAttribute("aria-expanded", "true"); document.body.classList.add("qa-ouvert");
    afficher();
    setTimeout(function () { champ.focus(); }, 30);
  }
  function fermer() {
    panneau.hidden = true; bouton.setAttribute("aria-expanded", "false"); document.body.classList.remove("qa-ouvert");
    bouton.focus();
  }
  bouton.addEventListener("click", function () { if (panneau.hidden) ouvrir(); else fermer(); });
  panneau.querySelector(".qa-fermer").addEventListener("click", fermer);
  champ.addEventListener("input", afficher);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !panneau.hidden) fermer(); });
  document.addEventListener("click", function (e) {
    if (!panneau.hidden && !panneau.contains(e.target) && !bouton.contains(e.target)) fermer();
  });
})();
