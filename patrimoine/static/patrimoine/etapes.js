/* Fil d'étapes d'un long formulaire de création (ex. « Ajouter un bail ») : liste des étapes à gauche (en haut sur téléphone),
   pastille cochée en vert dès que l'étape est remplie, l'étape en cours de lecture surlignée, clic = aller à l'étape.
   Chaque formulaire déclare ses étapes ci-dessous : blocs (titres des fieldsets, "" = premier bloc sans titre, #id = sous-liste)
   et `fait(f)` qui dit si l'étape est remplie. Une étape `facultative` affiche « facultatif » tant qu'elle est vide. */
(function () {
  const val = (f, nom) => { const el = f.elements[nom]; if (!el) return "";
    if (el.type === "checkbox") return el.checked ? "1" : "";
    if (el.tagName === "SELECT" && el.multiple) return [...el.selectedOptions].length ? "1" : "";
    return (el.value || "").trim(); };
  const nonNul = (f, nom) => { const v = val(f, nom).replace(",", "."); return v !== "" && parseFloat(v) !== 0; };
  const lignes = (id) => document.querySelectorAll(`#${id} .dynamic-${id.replace(/-group$/, "")}`).length
    || [...document.querySelectorAll(`#${id} tr.form-row:not(.empty-form)`)].filter(tr => [...tr.querySelectorAll("input[type=text],select")].some(i => i.value && i.value !== "0")).length;

  const FORMULAIRES = {
    bail_form: {
      titre: "Nouveau bail",
      etapes: [
        { titre: "Logement et locataires", aide: "Lot, locataires, dates", blocs: [""],
          fait: f => val(f, "lot") && val(f, "locataires") && val(f, "date_debut") },
        { titre: "Loyer et charges", aide: "Loyer, provisions, échéance", blocs: ["Conditions financières", "Réduction temporaire"],
          fait: f => nonNul(f, "loyer_initial") || nonNul(f, "loyer_hc") },
        { titre: "Dépôt et garants", aide: "Dépôt de garantie, cautions", blocs: ["Garantie", "#garants-group"],
          fait: f => nonNul(f, "depot_garantie") || val(f, "type_garantie") || lignes("garants-group") > 0 },
        { titre: "Compteurs", aide: "Index d'entrée", facultative: true, blocs: ["Relevés des compteurs"],
          fait: f => ["elec_hp_entree", "elec_hc_entree", "index_elec_entree", "index_gaz_entree", "index_eau_froide_entree", "index_eau_chaude_entree"].some(n => val(f, n)) },
        { titre: "Révision du loyer", aide: "IRL de référence, rappels", blocs: ["Révision annuelle et rappels", "Historique des révisions"],
          fait: f => !val(f, "revision_annuelle") || (val(f, "irl_trimestre") && val(f, "irl_valeur")) },
        { titre: "Zone tendue", aide: "Loyer de référence, complément", facultative: true, blocs: ["Zone tendue"],
          fait: f => ["loyer_reference", "loyer_reference_majore", "complement_loyer", "loyer_precedent"].some(n => nonNul(f, n)) },
        { titre: "Clauses et annexes", aide: "Texte libre, pièces annexées, envois", facultative: true, blocs: ["Clauses particulières", "Pièces annexées", "Documents pré-remplis", "Envois automatiques"],
          fait: f => val(f, "notes") },
      ],
    },
  };

  function demarrer() {
    const form = Object.keys(FORMULAIRES).map(id => document.getElementById(id)).find(Boolean);
    if (!form) return;
    const conf = FORMULAIRES[form.id];
    // rubrique repliée qui contient une erreur : dépliée (Django ne le fait pas pour les champs sur une même ligne)
    form.querySelectorAll("fieldset.collapse details").forEach(d => { if (d.querySelector(".errorlist, .errors")) d.open = true; });
    const conteneur = form.querySelector(":scope > div");
    const blocs = [...conteneur.children].filter(c => c.matches("fieldset, .inline-group"));
    const titreDe = b => b.id ? "#" + b.id : (b.querySelector("h2")?.textContent || "").trim().replace(/^[▸▶►]\s*/, "");

    // range les blocs dans des sections d'étape, dans l'ordre des étapes
    const corps = document.createElement("div"); corps.className = "etapes-corps";
    const sections = conf.etapes.map((e, i) => {
      const s = document.createElement("section"); s.className = "etape-section"; s.id = "etape-" + (i + 1);
      s.innerHTML = `<h2 class="etape-titre"><span class="etape-num">${i + 1}</span>${e.titre}${e.facultative ? ' <small>facultatif</small>' : ""}</h2>`;
      blocs.filter(b => e.blocs.includes(titreDe(b))).forEach(b => s.appendChild(b));
      corps.appendChild(s); return s;
    });
    blocs.filter(b => !b.parentElement.classList.contains("etape-section")).forEach(b => sections[0].appendChild(b));

    const rail = document.createElement("aside"); rail.className = "etapes-rail"; rail.setAttribute("aria-label", "Étapes");
    rail.innerHTML = `<p class="etapes-entete"><b>${conf.titre}</b><span class="etapes-compte"></span></p>
      <div class="etapes-barre"><span></span></div>
      <ol>${conf.etapes.map((e, i) => `<li data-etape="${i + 1}"><a href="#etape-${i + 1}">
        <span class="etape-point"></span><span class="etape-texte"><b>${e.titre}</b><small>${e.aide}</small></span>
        <span class="etape-coche" aria-hidden="true">${i + 1}</span></a></li>`).join("")}</ol>`;

    const grille = document.createElement("div"); grille.className = "etapes-grille";
    grille.append(rail, corps);
    conteneur.insertBefore(grille, conteneur.firstChild);

    const items = [...rail.querySelectorAll("li")];
    function maj() {
      let n = 0;
      conf.etapes.forEach((e, i) => {
        const ok = !!e.fait(form); n += ok;
        items[i].classList.toggle("faite", ok);
        items[i].classList.toggle("facultative", !!e.facultative && !ok);
        sections[i].classList.toggle("faite", ok);
      });
      rail.querySelector(".etapes-compte").textContent = `${n} / ${conf.etapes.length}`;
      rail.querySelector(".etapes-barre span").style.width = (100 * n / conf.etapes.length) + "%";
    }
    form.addEventListener("input", maj); form.addEventListener("change", maj);
    setInterval(maj, 1500);  // listes à recherche (locataires) et calendriers ne déclenchent pas toujours « change »
    blocs.filter(b => b.matches(".inline-group")).forEach(b => new MutationObserver(maj).observe(b, { childList: true, subtree: true }));
    maj();

    // étape en cours de lecture
    const obs = new IntersectionObserver(entrees => {
      const vis = sections.filter(s => s._visible = (entrees.find(e => e.target === s)?.isIntersecting ?? s._visible));
      const cour = vis[0]; if (!cour) return;
      items.forEach(li => li.classList.toggle("courante", li.dataset.etape === cour.id.slice(6)));
      const li = items[+cour.id.slice(6) - 1];
      if (window.matchMedia("(max-width: 767px)").matches) { const ol = li.parentElement; ol.scrollTo({ left: li.offsetLeft - (ol.clientWidth - li.offsetWidth) / 2, behavior: "smooth" }); }
    }, { rootMargin: "-30% 0px -60% 0px" });
    sections.forEach(s => obs.observe(s));
    rail.addEventListener("click", ev => { const a = ev.target.closest("a"); if (!a) return; ev.preventDefault();
      const cible = document.querySelector(a.getAttribute("href"));
      cible.querySelectorAll("details").forEach(d => d.open = true);  // rubriques repliées de l'étape : dépliées au clic
      cible.scrollIntoView({ behavior: "smooth", block: "start" }); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer); else demarrer();
})();
