// Bloc « Garants (cautions) » du bail : « Locataire garanti » ne sert qu'en colocation. Avec un seul locataire choisi
// en haut du bail, le champ est masqué et vaut ce locataire (vide, il est rempli à l'enregistrement).
document.addEventListener("DOMContentLoaded", () => {
  const locataires = document.getElementById("id_locataires");
  const champs = () => document.querySelectorAll("select[data-locataire-garanti]:not([name*='__prefix__'])");
  const choisis = () => locataires ? Array.from(locataires.selectedOptions).map(o => o.value).filter(Boolean) : null;

  const maj = () => {
    const ids = choisis();
    champs().forEach(champ => {
      const ligne = champ.closest(".form-row") || champ.closest(".fieldBox") || champ.parentElement;
      // fiche ouverte sans champ « Locataires » modifiable : on garde le champ tel quel
      if (ids === null) return;
      const id = document.querySelector(`input[name='${champ.name.replace(/locataire$/, "id")}']`);
      const existant = id && id.value;
      let masquer = ids.length <= 1;
      if (masquer && !existant) {
        // nouveau garant : il se porte caution du seul locataire du bail
        const option = ids.length && Array.from(champ.options).find(o => o.value === ids[0]);
        champ.value = option ? ids[0] : "";
      } else if (masquer && champ.value && champ.value !== ids[0]) {
        masquer = false;  // garant déjà enregistré pour un autre locataire (ancien locataire) : on le montre
      }
      ligne.style.display = masquer ? "none" : "";
    });
  };
  if (locataires) {
    locataires.addEventListener("change", maj);
    if (window.django && window.django.jQuery) window.django.jQuery(locataires).on("change", maj);  // liste avec recherche
  }
  document.addEventListener("formset:added", maj);
  maj();
});
