/* Signature au doigt ou à la souris (bail signé dans l'appli) : cadre <canvas> dans un form.form-signature. */
(function () {
  function demarrer() {
    document.querySelectorAll("form.form-signature").forEach(function (f) {
      var toile = f.querySelector("canvas");
      if (!toile) return;
      var ctx = toile.getContext("2d");
      var trace = false, vide = true, dernier = null;
      function ajuster() {
        var r = toile.getBoundingClientRect(), d = window.devicePixelRatio || 1;
        toile.width = r.width * d; toile.height = r.height * d;
        ctx.setTransform(d, 0, 0, d, 0, 0);
        ctx.lineWidth = 2.2; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#111";
        vide = true;
      }
      ajuster();
      function point(e) { var r = toile.getBoundingClientRect(); return {x: e.clientX - r.left, y: e.clientY - r.top}; }
      toile.addEventListener("pointerdown", function (e) { trace = true; dernier = point(e); toile.setPointerCapture(e.pointerId); e.preventDefault(); });
      toile.addEventListener("pointermove", function (e) {
        if (!trace) return;
        var p = point(e);
        ctx.beginPath(); ctx.moveTo(dernier.x, dernier.y); ctx.lineTo(p.x, p.y); ctx.stroke();
        dernier = p; vide = false;
      });
      ["pointerup", "pointercancel", "pointerleave"].forEach(function (t) { toile.addEventListener(t, function () { trace = false; }); });
      var effacer = f.querySelector(".effacer");
      if (effacer) effacer.addEventListener("click", function () { ctx.clearRect(0, 0, toile.width, toile.height); vide = true; });
      f.addEventListener("submit", function (e) {
        if (vide) { e.preventDefault(); alert("Signez dans le cadre avant de valider."); return; }
        if (f.dataset.confirm && !confirm(f.dataset.confirm)) { e.preventDefault(); return; }
        var copie = document.createElement("canvas");  // fond blanc : signature lisible dans le PDF
        copie.width = toile.width; copie.height = toile.height;
        var c = copie.getContext("2d");
        c.fillStyle = "#fff"; c.fillRect(0, 0, copie.width, copie.height); c.drawImage(toile, 0, 0);
        f.querySelector("input[name=signature]").value = copie.toDataURL("image/png");
        var bouton = f.querySelector("button[type=submit]");
        if (bouton) { bouton.disabled = true; bouton.textContent = "Envoi…"; }
      });
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer); else demarrer();
})();
