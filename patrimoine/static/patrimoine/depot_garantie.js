// Dépôt de garantie proposé automatiquement : 1 mois de loyer HC (nu), 2 mois (meublé, étudiant), 0 (bail mobilité).
// Si le nombre de mois est saisi (« dépôt de garantie en mois de loyer »), c'est lui qui compte, pour tous les types de bail.
// Le bloc « Préavis (garage / parking) » n'apparaît que pour une location de garage / parking.
document.addEventListener("DOMContentLoaded", () => {
  const depot = document.getElementById("id_depot_garantie");
  const type = document.getElementById("id_type");
  const nbMois = document.getElementById("id_depot_mois");
  const loyers = ["id_loyer_initial", "id_loyer_hc"].map(id => document.getElementById(id)).filter(Boolean);
  const blocGarage = document.querySelector("fieldset.bail-garage");
  if (type && blocGarage) {
    const montrer = () => { blocGarage.style.display = type.value === "parking" ? "" : "none"; };
    montrer();
    type.addEventListener("change", montrer);
  }
  if (!depot || !type || !loyers.length) return;
  const mois = { nu: 1, meuble: 2, etudiant: 2, mobilite: 0 };
  const nombre = v => parseFloat(String(v).replace(/\s/g, "").replace(",", "."));
  const moisSaisis = () => (nbMois && nbMois.value !== "" ? nombre(nbMois.value) : NaN);
  const calcul = () => {
    const loyer = loyers.map(e => nombre(e.value)).find(v => !isNaN(v));
    const m = isNaN(moisSaisis()) ? mois[type.value] : moisSaisis();
    return loyer === undefined || m === undefined ? null : (loyer * m).toFixed(2);
  };
  // on ne remplace que si le champ est vide, à zéro, encore égal au dernier calcul, ou si le nombre de mois est saisi
  let dernier = location.pathname.endsWith("/add/") && nombre(depot.value) ? calcul() : null;
  const maj = () => {
    const v = calcul();
    if (v === null) return;
    if (!isNaN(moisSaisis()) || !nombre(depot.value) || (dernier !== null && nombre(depot.value) === nombre(dernier))) {
      depot.value = v;
      dernier = v;
    }
  };
  [...loyers, type, nbMois].filter(Boolean).forEach(e => { e.addEventListener("input", maj); e.addEventListener("change", maj); });
});
