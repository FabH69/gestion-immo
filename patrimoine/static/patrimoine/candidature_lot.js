// Nouveau bail (bouton « Ajouter un bail ») : dès qu'on choisit un logement qui a une candidature retenue sans bail,
// un bandeau propose de reprendre ses informations. Le bouton fait comme « Créer le bail » de la candidature :
// fiche locataire créée (avec garants et pièces) puis formulaire rouvert pré-rempli (locataire, loyer, dates, garant).
document.addEventListener("DOMContentLoaded", () => {
  const lot = document.getElementById("id_lot");
  if (!lot || !lot.dataset.candidatures) return;
  const candidatures = JSON.parse(lot.dataset.candidatures);
  const jeton = document.querySelector("[name=csrfmiddlewaretoken]");

  const bandeau = document.createElement("div");
  bandeau.className = "bandeau-candidature";
  bandeau.style.cssText = "margin:8px 0;padding:8px 12px;border-radius:6px;background:#e3eefd;color:#1d4f91;border:1px solid #b5cdf3;";
  bandeau.style.display = "none";
  (lot.closest(".related-widget-wrapper") || lot).insertAdjacentElement("afterend", bandeau);

  const reprendre = url => {
    // le bandeau est dans le formulaire du bail : on envoie un petit formulaire à part
    const f = document.createElement("form");
    f.method = "post";
    f.action = url;
    const champ = document.createElement("input");
    champ.type = "hidden";
    champ.name = "csrfmiddlewaretoken";
    champ.value = jeton ? jeton.value : "";
    f.appendChild(champ);
    document.body.appendChild(f);
    f.submit();
  };

  const maj = () => {
    const liste = candidatures[lot.value] || [];
    bandeau.replaceChildren();
    liste.forEach(([nom, url]) => {
      const ligne = document.createElement("div");
      ligne.style.cssText = "display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:2px 0;";
      const texte = document.createElement("span");
      texte.textContent = `Une candidature retenue existe pour ce logement : ${nom}.`;
      const bouton = document.createElement("button");
      bouton.type = "button";
      bouton.className = "button";
      bouton.textContent = "Reprendre ses informations";
      bouton.addEventListener("click", () => reprendre(url));
      ligne.append(texte, bouton);
      bandeau.appendChild(ligne);
    });
    bandeau.style.display = liste.length ? "" : "none";
  };
  lot.addEventListener("change", maj);
  maj();
});
