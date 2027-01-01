/* Fiches (bien, lot, bail, locataire) : rubriques pliables et menu en ligne, menus d'actions, modifications non enregistrées. */
(function () {
  "use strict";

  function rubriques() {
    var corps = document.querySelector(".fiche-corps.avec-rubriques");
    if (!corps) return;
    var donnees = document.getElementById("onglets-inlines");
    var sousListes = donnees ? JSON.parse(donnees.textContent) : {};
    Object.keys(sousListes).forEach(function (prefixe) {
      var groupe = document.getElementById(prefixe + "-group");
      if (groupe) groupe.classList.add("onglet", "onglet-" + sousListes[prefixe]);
    });
    var blocs = Array.prototype.slice.call(corps.querySelectorAll("details.rubrique"));
    var codes = blocs.map(function (d) { return d.dataset.onglet; });
    // chaque bloc (fieldset, sous-liste, contenu) rejoint sa rubrique, dans l'ordre de la page
    blocs.forEach(function (d) {
      var dedans = d.querySelector(".corps-rubrique");
      corps.querySelectorAll(".onglet-" + d.dataset.onglet).forEach(function (el) {
        if (!el.closest("details.rubrique")) { el.classList.remove("onglet"); dedans.appendChild(el); }
      });
      // un seul bloc : son titre ferait doublon avec celui de la rubrique
      if (dedans.children.length === 1) d.classList.add("un-seul-bloc");
      if (!dedans.children.length) d.hidden = true;
    });
    var nav = document.querySelector(".menu-rubriques");
    // le menu en ligne reste collé juste sous l'en-tête (barre de recherche), elle-même collée en haut
    function caler() {
      var entete = document.getElementById("header");
      var haut = entete && getComputedStyle(entete).position === "sticky" ? entete.getBoundingClientRect().height : 0;
      document.documentElement.style.setProperty("--haut-menu-rubriques", haut + "px");
    }
    caler();
    window.addEventListener("resize", caler);
    var liens = nav ? Array.prototype.slice.call(nav.querySelectorAll("a[data-onglet]")) : [];
    var cle = "rubriques:" + location.pathname;
    var ouvertes;
    try { ouvertes = JSON.parse(sessionStorage.getItem(cle) || "[]"); } catch (e) { ouvertes = []; }
    function memoriser() {
      var liste = blocs.filter(function (d) { return d.open; }).map(function (d) { return d.dataset.onglet; });
      try { sessionStorage.setItem(cle, JSON.stringify(liste)); } catch (e) { /* navigation privée */ }
    }
    function marquer(code) {
      liens.forEach(function (a) { a.classList.toggle("actif", a.dataset.onglet === code); });
    }
    function aller(code, defiler) {
      var d = document.getElementById("rubrique-" + code);
      if (!d) return;
      d.open = true;
      marquer(code);
      if (defiler) d.scrollIntoView({behavior: "smooth", block: "start"});
    }
    blocs.forEach(function (d) {
      if (ouvertes.indexOf(d.dataset.onglet) >= 0) d.open = true;
      if (d.querySelector(".errorlist, .errors")) d.open = true;  // une erreur : sa rubrique s'ouvre
      d.addEventListener("toggle", function () { memoriser(); if (d.open) marquer(d.dataset.onglet); });
    });
    liens.forEach(function (a) {
      a.addEventListener("click", function (e) {
        e.preventDefault();
        aller(a.dataset.onglet, true);
        history.replaceState(null, "", "#" + a.dataset.onglet);
      });
    });
    document.querySelectorAll(".tout-rubriques").forEach(function (b) {
      b.addEventListener("click", function () {
        var ouvrir = !!b.dataset.ouvrir;
        blocs.forEach(function (d) { if (!d.hidden) d.open = ouvrir; });
        memoriser();
      });
    });
    // adresse #argent, #garants… (liens venus d'autres écrans) : la rubrique s'ouvre
    function depuisAdresse() {
      var code = location.hash.slice(1);
      if (codes.indexOf(code) >= 0) aller(code, true);
    }
    depuisAdresse();
    window.addEventListener("hashchange", depuisAdresse);
    var erreur = corps.querySelector(".errorlist, .errors");
    if (erreur && erreur.scrollIntoView) erreur.scrollIntoView({block: "center"});
    corps.classList.add("rubriques-pretes");
  }

  function menus() {
    var menus = document.querySelectorAll(".barre-actions details.menu-action");
    menus.forEach(function (m) {
      m.addEventListener("toggle", function () {
        if (m.open) menus.forEach(function (autre) { if (autre !== m) autre.open = false; });
      });
    });
    document.addEventListener("click", function (e) {
      menus.forEach(function (m) { if (m.open && !m.contains(e.target)) m.open = false; });
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") menus.forEach(function (m) { m.open = false; });
    });
  }

  function modifications() {
    var barre = document.querySelector(".barre-enregistrer");
    var form = barre && barre.closest("form");
    if (!form) return;
    var etat = barre.querySelector(".etat-modif");
    function modifie() {
      if (barre.classList.contains("modifiee")) return;
      barre.classList.add("modifiee");
      if (etat) etat.textContent = "Modifications non enregistrées";
    }
    form.addEventListener("input", modifie);
    form.addEventListener("change", modifie);
    form.addEventListener("submit", function () { barre.classList.remove("modifiee"); window.onbeforeunload = null; });
    window.addEventListener("beforeunload", function (e) {
      if (barre.classList.contains("modifiee")) { e.preventDefault(); e.returnValue = ""; }
    });
  }

  function demarrer() { rubriques(); menus(); modifications(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer); else demarrer();
})();
