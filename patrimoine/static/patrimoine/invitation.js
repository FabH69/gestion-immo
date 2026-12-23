// Paramètres › Utilisateurs › Ajouter : avec « Envoyer une invitation par mail » coché, les champs mot de passe sont masqués.
document.addEventListener("DOMContentLoaded", () => {
  const case_ = document.getElementById("id_invitation");
  if (!case_) return;
  const lignes = [".field-password1", ".field-password2"].map((s) => document.querySelector(s)).filter(Boolean);
  const maj = () => lignes.forEach((l) => { l.hidden = case_.checked; });
  case_.addEventListener("change", maj);
  maj();
});
