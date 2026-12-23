/* « Ajouter un bail » en cartes résumées : chaque étape devient une carte (icône, titre, résumé de ce qui est déjà saisi).
   Une carte se déplie au clic ; une étape facultative vide affiche « + Ajouter ». À droite (en haut sur téléphone),
   le panneau « Prêt à enregistrer ? » montre l'avancement des étapes obligatoires, ce qui manque et le récapitulatif du bail.
   Chaque formulaire déclare ses étapes ci-dessous : blocs (titres des fieldsets, "" = premier bloc sans titre, #id = sous-liste),
   `fait(f)` (l'étape est remplie) et `resume(f)` (texte court affiché sur la carte repliée, "" = rien de saisi). */
(function () {
  const champ = (f, nom) => f.elements[nom];
  const val = (f, nom) => { const el = champ(f, nom); if (!el) return "";
    if (el.type === "checkbox") return el.checked ? "1" : "";
    if (el.tagName === "SELECT" && el.multiple) return [...el.selectedOptions].length ? "1" : "";
    return (el.value || "").trim(); };
  const nonNul = (f, nom) => { const v = val(f, nom).replace(",", "."); return v !== "" && parseFloat(v) !== 0; };
  const nombre = (f, nom) => parseFloat(val(f, nom).replace(/\s/g, "").replace(",", ".")) || 0;
  const texte = (f, nom) => { const el = champ(f, nom); if (!el || el.tagName !== "SELECT") return val(f, nom);
    return [...el.selectedOptions].filter(o => o.value).map(o => o.textContent.trim()).join(", "); };
  const euros = n => n.toLocaleString("fr-FR", { maximumFractionDigits: 2 }) + " €";
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const lignes = (id) => document.querySelectorAll(`#${id} .dynamic-${id.replace(/-group$/, "")}`).length
    || [...document.querySelectorAll(`#${id} tr.form-row:not(.empty-form)`)].filter(tr => [...tr.querySelectorAll("input[type=text],select")].some(i => i.value && i.value !== "0")).length;
  // garants saisis dans la sous-liste : « Marie Martin »
  const garants = () => [...document.querySelectorAll("#garants-group .inline-related:not(.empty-form)")]
    .filter(g => !g.querySelector("input[name$='-DELETE']:checked"))
    .map(g => [g.querySelector("input[name$='-prenom']")?.value, g.querySelector("input[name$='-nom']")?.value].filter(Boolean).join(" ").trim())
    .filter(Boolean);
  const loyer = f => nombre(f, "loyer_hc") || nombre(f, "loyer_initial");

  const FORMULAIRES = {
    bail_form: {
      titre: "Nouveau bail",
      etapes: [
        { titre: "Logement et locataires", icone: "⌂", blocs: [""],
          fait: f => val(f, "lot") && val(f, "locataires") && val(f, "date_debut"),
          manque: "le lot, le locataire ou la date de début",
          resume: f => [texte(f, "lot") && `<b>${esc(texte(f, "lot"))}</b>`, esc(texte(f, "locataires")),
                        val(f, "date_debut") && "à partir du " + esc(val(f, "date_debut")), esc(texte(f, "type").replace(/\s*\(.*\)$/, ""))]
                        .filter(Boolean).join(" · ") },
        { titre: "Loyer et charges", icone: "€", blocs: ["Conditions financières", "Réduction temporaire"],
          fait: f => nonNul(f, "loyer_initial") || nonNul(f, "loyer_hc"),
          manque: "le loyer",
          resume: f => { if (!loyer(f)) return "";
            const ch = nombre(f, "charges"), forfait = val(f, "mode_charges") === "forfait";
            return [`<b>${euros(loyer(f))}${ch ? " + " + euros(ch) : ""}</b>${ch ? (forfait ? " de charges au forfait" : " de provisions") : " hors charges"}`,
                    val(f, "jour_echeance") && `le ${val(f, "jour_echeance") === "1" ? "1er" : esc(val(f, "jour_echeance"))} du mois`,
                    nonNul(f, "reduction_montant") && `réduction de ${euros(nombre(f, "reduction_montant"))}`].filter(Boolean).join(" · "); } },
        { titre: "Dépôt et garants", icone: "🛡", blocs: ["Garantie", "#garants-group"],
          fait: f => nonNul(f, "depot_garantie") || val(f, "type_garantie") || lignes("garants-group") > 0,
          manque: "le dépôt de garantie ou la garantie",
          resume: f => { const g = garants();
            return [nonNul(f, "depot_garantie") && `<b>Dépôt ${euros(nombre(f, "depot_garantie"))}</b>`,
                    val(f, "type_garantie") && val(f, "type_garantie") !== "garant" && esc(texte(f, "type_garantie").replace(/\s*\(.*\)$/, "")),
                    g.length && `${g.length} garant${g.length > 1 ? "s" : ""} : ${esc(g.join(", "))}`].filter(Boolean).join(" · "); } },
        { titre: "Compteurs", icone: "⚡", facultative: true, blocs: ["Relevés des compteurs"],
          fait: f => ["elec_hp_entree", "elec_hc_entree", "index_elec_entree", "index_gaz_entree", "index_eau_froide_entree", "index_eau_chaude_entree"].some(n => val(f, n)),
          vide: "Rien de saisi · vous pourrez le faire à l'état des lieux",
          resume: f => [["Électricité", ["elec_hp_entree", "elec_hc_entree", "index_elec_entree"]], ["gaz", ["index_gaz_entree"]],
                        ["eau", ["index_eau_froide_entree", "index_eau_chaude_entree"]]]
                        .filter(([, n]) => n.some(c => val(f, c))).map(([t]) => t).join(", ").replace(/^./, c => c.toUpperCase())
                        .replace(/(.+)/, "Index d'entrée : $1") },
        { titre: "Révision du loyer", icone: "↗", blocs: ["Révision annuelle et rappels", "Historique des révisions"],
          fait: f => !val(f, "revision_annuelle") || (val(f, "irl_trimestre") && val(f, "irl_valeur")),
          manque: "l'IRL de référence",
          resume: f => { if (!val(f, "revision_annuelle")) return "<b>Pas de révision annuelle</b>";
            const irl = val(f, "irl_trimestre") && val(f, "irl_valeur");
            return "<b>Révision chaque année</b> · " + (irl ? `IRL ${esc(texte(f, "irl_trimestre"))} (${esc(val(f, "irl_valeur"))})`
              : '<span class="carte-pastille orange">IRL de référence à saisir</span>'); } },
        { titre: "Zone tendue", icone: "📍", facultative: true, blocs: ["Zone tendue"],
          fait: f => ["loyer_reference", "loyer_reference_majore", "complement_loyer", "loyer_precedent"].some(n => nonNul(f, n)),
          vide: "Rien de saisi · seulement si le logement est en zone tendue",
          resume: f => [nonNul(f, "loyer_reference") && `Loyer de référence ${esc(val(f, "loyer_reference"))} €/m²`,
                        nonNul(f, "complement_loyer") && `complément ${euros(nombre(f, "complement_loyer"))}`,
                        nonNul(f, "loyer_precedent") && `loyer précédent ${euros(nombre(f, "loyer_precedent"))}`].filter(Boolean).join(" · ") },
        { titre: "Clauses et annexes", icone: "📎", facultative: true, blocs: ["Clauses particulières", "Pièces annexées", "Documents pré-remplis", "Envois automatiques"],
          fait: f => val(f, "notes"),
          toujours: true,  // résumé affiché même vide : annexes cochées et envois
          resume: f => { const annexes = document.querySelectorAll("#bail_form input[name=annexes]:checked").length;
            const envois = ["quittance_auto", "avis_auto", "relance_auto", "assurance_auto"].filter(n => champ(f, n) && champ(f, n).value && champ(f, n).value !== "eteint").length;
            return [val(f, "notes") ? "<b>Clause saisie</b>" : "aucune clause", `${annexes} annexe${annexes > 1 ? "s" : ""} cochée${annexes > 1 ? "s" : ""}`,
                    envois ? `${envois} envoi${envois > 1 ? "s" : ""} automatique${envois > 1 ? "s" : ""}` : "envois automatiques éteints"].join(" · "); } },
      ],
      recap: f => [["Loyer CC", loyer(f) ? euros(loyer(f) + nombre(f, "charges")) : ""],
                   ["Dépôt", nonNul(f, "depot_garantie") ? euros(nombre(f, "depot_garantie")) : ""],
                   ["Garants", garants().length ? String(garants().length) : ""],
                   ["Début", val(f, "date_debut")]],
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

    // une carte par étape, dans l'ordre des étapes
    const corps = document.createElement("div"); corps.className = "cartes-bail";
    const cartes = conf.etapes.map((e, i) => {
      const s = document.createElement("section"); s.className = "carte-etape"; s.id = "etape-" + (i + 1);
      s.innerHTML = `<button type="button" class="carte-tete" aria-expanded="false">
          <span class="carte-icone" aria-hidden="true">${e.icone}</span>
          <span class="carte-texte"><span class="carte-titre">${e.titre}${e.facultative ? ' <span class="carte-pastille">facultatif</span>' : ""}</span>
            <span class="carte-resume"></span></span>
          <span class="carte-action"></span></button><div class="carte-corps"></div>`;
      const dedans = s.querySelector(".carte-corps");
      blocs.filter(b => e.blocs.includes(titreDe(b))).forEach(b => dedans.appendChild(b));
      corps.appendChild(s); return s;
    });
    blocs.filter(b => !b.closest(".carte-etape")).forEach(b => cartes[0].querySelector(".carte-corps").appendChild(b));
    // le premier bloc de chaque carte porte le même nom que la carte : son titre disparaît et il reste ouvert
    cartes.forEach(c => { const b = c.querySelector(".carte-corps > *"); if (!b) return;
      b.classList.add("bloc-principal"); b.querySelectorAll(":scope > details").forEach(d => d.open = true); });

    const panneau = document.createElement("aside"); panneau.className = "panneau-bail"; panneau.setAttribute("aria-label", "Avancement du bail");
    const obligatoires = conf.etapes.filter(e => !e.facultative);
    panneau.innerHTML = `<p class="panneau-sur">Prêt à enregistrer ?</p>
      <div class="panneau-barres">${obligatoires.map(() => "<i></i>").join("")}</div>
      <p class="panneau-manque"></p><dl class="panneau-recap"></dl>
      <button type="button" class="panneau-enregistrer">Enregistrer le bail</button>`;
    panneau.querySelector(".panneau-enregistrer").addEventListener("click", () => form.querySelector("[name=_save]")?.click());

    const grille = document.createElement("div"); grille.className = "cartes-grille";
    grille.append(corps, panneau);
    conteneur.insertBefore(grille, conteneur.firstChild);

    function ouvrir(c, oui) { c.classList.toggle("ouverte", oui); c.querySelector(".carte-tete").setAttribute("aria-expanded", oui);
      if (oui) c.querySelectorAll(".bloc-principal > details").forEach(d => d.open = true); maj(); }
    cartes.forEach(c => c.querySelector(".carte-tete").addEventListener("click", () => ouvrir(c, !c.classList.contains("ouverte"))));

    function maj() {
      const faits = conf.etapes.map(e => !!e.fait(form));
      conf.etapes.forEach((e, i) => {
        const c = cartes[i], r = (e.resume && e.resume(form)) || "";
        const vide = e.facultative && !faits[i] && !e.toujours;
        c.classList.toggle("faite", faits[i]); c.classList.toggle("vide", vide);
        c.querySelector(".carte-resume").innerHTML = vide ? esc(e.vide || "Rien de saisi") : (r || (faits[i] ? "" : "À remplir"));
        c.querySelector(".carte-action").innerHTML = c.classList.contains("ouverte") ? '<span class="carte-chevron">▴</span>'
          : vide ? '<span class="carte-bouton">＋ Ajouter</span>' : '<span class="carte-lien">Modifier</span>';
      });
      const ok = obligatoires.map(e => faits[conf.etapes.indexOf(e)]);
      panneau.querySelectorAll(".panneau-barres i").forEach((b, i) => b.classList.toggle("ok", ok[i]));
      const manque = obligatoires.filter((e, i) => !ok[i]).map(e => e.manque);
      panneau.querySelector(".panneau-manque").innerHTML = manque.length
        ? `${ok.filter(Boolean).length} étape${ok.filter(Boolean).length > 1 ? "s" : ""} obligatoire${ok.filter(Boolean).length > 1 ? "s" : ""} sur ${ok.length} · il manque ${esc(manque.join(", "))}`
        : '<span class="carte-pastille vert">✓ Tout l\'obligatoire est rempli</span>';
      panneau.querySelector(".panneau-recap").innerHTML = conf.recap(form)
        .map(([t, v]) => `<div><dt>${t}</dt><dd>${v ? esc(v) : '<span class="a-saisir">à saisir</span>'}</dd></div>`).join("");
    }
    form.addEventListener("input", maj); form.addEventListener("change", maj);
    setInterval(maj, 1500);  // listes à recherche (locataires) et calendriers ne déclenchent pas toujours « change »
    blocs.filter(b => b.matches(".inline-group")).forEach(b => new MutationObserver(maj).observe(b, { childList: true, subtree: true }));

    // ouvertes au départ : la première étape obligatoire pas encore remplie, et toute carte qui contient une erreur
    const premiere = conf.etapes.findIndex(e => !e.facultative && !e.fait(form));
    cartes.forEach((c, i) => ouvrir(c, i === premiere || !!c.querySelector(".errorlist, .errors")));
    // l'admin place le curseur sur le premier élément du formulaire : on le remet sur le premier champ, pas sur l'en-tête d'une carte
    const recentrer = () => { if (document.activeElement?.closest?.(".carte-tete"))
      form.querySelector(".carte-etape.ouverte .carte-corps :is(input, select, textarea):not([type=hidden])")?.focus(); };
    recentrer(); window.addEventListener("load", () => setTimeout(recentrer, 0));
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer); else demarrer();
})();
