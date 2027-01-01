/* État des lieux sur téléphone : envoi des photos dès qu'elles sont prises, saut d'étape, signature au doigt. */
(function () {
  "use strict";

  // Réduction des photos sur le téléphone avant l'envoi : une photo d'appareil fait 3 à 12 Mo, le serveur n'en garde que
  // 1600 px de côté (~300 Ko). L'envoyer déjà réduite évite de faire monter des mégaoctets en 4G. La date de prise de vue
  // (EXIF), perdue par la réduction, est lue dans l'original et envoyée à part. En cas d'échec, la photo part telle quelle.
  var TAILLE = 1600, QUALITE = 0.85, SEUIL = 700 * 1024;

  function dateExif(octets) {
    // DateTimeOriginal (0x9003), sinon DateTime (0x0132), dans le bloc EXIF d'un JPEG
    var v = new DataView(octets);
    if (v.byteLength < 4 || v.getUint16(0) !== 0xFFD8) return "";
    var pos = 2;
    while (pos + 4 < v.byteLength) {
      var marque = v.getUint16(pos), longueur = v.getUint16(pos + 2);
      if (marque === 0xFFE1 && v.getUint32(pos + 4) === 0x45786966) {
        var tiff = pos + 10, petit = v.getUint16(tiff) === 0x4949;
        var u16 = function (o) { return v.getUint16(o, petit); }, u32 = function (o) { return v.getUint32(o, petit); };
        var lire = function (ifd, tag) {
          if (ifd + 2 > v.byteLength) return null;
          var n = u16(ifd);
          for (var i = 0; i < n; i++) {
            var e = ifd + 2 + i * 12;
            if (e + 12 > v.byteLength) return null;
            if (u16(e) === tag) return e;
          }
          return null;
        };
        var texte = function (e) {
          if (e === null) return "";
          var debut = tiff + u32(e + 8), t = "";
          for (var i = 0; i < 19 && debut + i < v.byteLength; i++) t += String.fromCharCode(v.getUint8(debut + i));
          return /^\d{4}:\d\d:\d\d \d\d:\d\d:\d\d$/.test(t) ? t : "";
        };
        var ifd0 = tiff + u32(tiff + 4), pointeur = lire(ifd0, 0x8769), d = "";
        if (pointeur !== null) d = texte(lire(tiff + u32(pointeur + 8), 0x9003));
        return d || texte(lire(ifd0, 0x0132));
      }
      if ((marque & 0xFF00) !== 0xFF00 || marque === 0xFFDA) break;
      pos += 2 + longueur;
    }
    return "";
  }

  function reduire(fichier) {
    return new Promise(function (resoudre) {
      var original = {fichier: fichier, date: ""};
      if (!/^image\//.test(fichier.type) || !window.Promise || !HTMLCanvasElement.prototype.toBlob) return resoudre(original);
      var lecture = fichier.slice(0, 256 * 1024).arrayBuffer ? fichier.slice(0, 256 * 1024).arrayBuffer() : Promise.resolve(new ArrayBuffer(0));
      lecture.then(function (octets) {
        try { original.date = dateExif(octets); } catch (e) { original.date = ""; }
        if (fichier.size <= SEUIL) return resoudre(original);
        var url = URL.createObjectURL(fichier), img = new Image();
        img.onerror = function () { URL.revokeObjectURL(url); resoudre(original); };
        img.onload = function () {
          // les navigateurs récents redressent l'image selon son orientation EXIF à l'affichage et dans le canvas
          var l = img.naturalWidth, h = img.naturalHeight, r = Math.min(1, TAILLE / Math.max(l, h));
          var toile = document.createElement("canvas");
          toile.width = Math.round(l * r); toile.height = Math.round(h * r);
          toile.getContext("2d").drawImage(img, 0, 0, toile.width, toile.height);
          URL.revokeObjectURL(url);
          toile.toBlob(function (blob) {
            if (!blob || blob.size >= fichier.size) return resoudre(original);
            var nom = (fichier.name || "photo").replace(/\.[^.]*$/, "") + ".jpg";
            resoudre({fichier: new File([blob], nom, {type: "image/jpeg", lastModified: fichier.lastModified}), date: original.date});
          }, "image/jpeg", QUALITE);
        };
        img.src = url;
      }, function () { resoudre(original); });
    });
  }

  function preparerPhotos(champ, form) {
    // remplace les fichiers du champ par leur version réduite et ajoute les dates « prise_le-<nom du champ> » dans le même ordre
    var fichiers = Array.prototype.slice.call(champ.files);
    return Promise.all(fichiers.map(reduire)).then(function (photos) {
      try {
        var dt = new DataTransfer();
        photos.forEach(function (p) { dt.items.add(p.fichier); });
        champ.files = dt.files;
      } catch (e) { /* navigateur ancien : on garde les originaux */ }
      form.querySelectorAll("input[data-prise-le]").forEach(function (i) { i.remove(); });
      photos.forEach(function (p) {
        var cache = document.createElement("input");
        cache.type = "hidden"; cache.name = "prise_le-" + champ.name; cache.value = p.date; cache.setAttribute("data-prise-le", "");
        form.appendChild(cache);
      });
    }).catch(function () {});
  }

  // « + Ajouter un meuble / un élément » : en haut ou en bas de la pièce, ouvre le champ du bas et y place le curseur.
  // Entrée dans ce champ ajoute l'élément (sans cela, le bouton par défaut du formulaire passerait à l'étape suivante).
  function boutonsAjout() {
    var edl = document.querySelector(".edl"), champ = document.getElementById("ajout-element"), bas = document.getElementById("bas");
    if (!edl || !champ || !bas) return;
    edl.classList.add("js-ajout");
    var saisie = champ.querySelector("input"), valider = champ.querySelector("button");
    document.querySelectorAll(".edl .plus-ajout").forEach(function (b) {
      b.addEventListener("click", function () {
        champ.classList.add("ouvert"); bas.classList.add("ouvert");
        champ.scrollIntoView({ block: "center", behavior: "smooth" });
        saisie.focus({ preventScroll: true });
      });
    });
    saisie.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); if (saisie.value.trim()) valider.click(); }
    });
  }

  function demarrer() {
    boutonsAjout();
    var form = document.getElementById("form-edl");
    var envoi = document.querySelector(".edl .envoi");
    if (form) {
      var action = form.querySelector("input[name=action]");
      var ancre = form.querySelector("input[name=ancre]");
      // requestSubmit déclenche l'événement « submit » : pas d'alerte « modifications non enregistrées » en quittant la page
      function envoyer() { if (form.requestSubmit) form.requestSubmit(); else form.submit(); }
      form.querySelectorAll("input[type=file]").forEach(function (champ) {
        champ.addEventListener("change", function () {
          if (!champ.files.length) return;
          action.value = "photos";
          ancre.value = champ.dataset.element || "";
          if (envoi) { envoi.textContent = "Préparation de la photo…"; envoi.classList.add("actif"); }
          preparerPhotos(champ, form).then(function () {
            if (envoi) envoi.textContent = "Envoi des photos…";
            envoyer();
          });
        });
      });
      // Ordinateur : glisser-déposer des photos sur un élément les envoie comme le bouton « Importer des photos »
      form.querySelectorAll(".carte").forEach(function (carte) {
        var champ = carte.querySelector(".bouton-photo.importer input[type=file]");
        if (!champ) return;
        carte.addEventListener("dragover", function (e) {
          if (!e.dataTransfer || Array.prototype.indexOf.call(e.dataTransfer.types, "Files") < 0) return;
          e.preventDefault(); carte.classList.add("depot-actif");
        });
        carte.addEventListener("dragleave", function (e) { if (!carte.contains(e.relatedTarget)) carte.classList.remove("depot-actif"); });
        carte.addEventListener("drop", function (e) {
          carte.classList.remove("depot-actif");
          if (!e.dataTransfer || !e.dataTransfer.files.length) return;
          e.preventDefault();
          var images = new DataTransfer();
          Array.prototype.forEach.call(e.dataTransfer.files, function (f) { if (/^image\//.test(f.type)) images.items.add(f); });
          if (!images.files.length) { alert("Déposez des photos (fichiers image)."); return; }
          champ.files = images.files;
          champ.dispatchEvent(new Event("change"));
        });
      });
      var saut = document.getElementById("saut-etape");
      if (saut) saut.addEventListener("change", function () {
        var aller = form.querySelector("input[name=aller]");
        aller.value = saut.value;
        envoyer();
      });
      form.addEventListener("submit", function (e) {
        var bouton = e.submitter;
        if (bouton && bouton.dataset.confirm && !confirm(bouton.dataset.confirm)) { e.preventDefault(); return; }
        if (bouton && bouton.name === "action") action.value = bouton.value;
        if (bouton && bouton.name === "aller") form.querySelector("input[name=aller]").value = bouton.value;
        if (envoi && form.querySelector("input[type=file]") && Array.prototype.some.call(form.querySelectorAll("input[type=file]"), function (f) { return f.files.length; })) envoi.classList.add("actif");
      });
    }

    document.querySelectorAll("form.form-signature").forEach(function (f) {
      var toile = f.querySelector("canvas");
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
      f.querySelector(".effacer").addEventListener("click", function () { ctx.clearRect(0, 0, toile.width, toile.height); vide = true; });
      f.addEventListener("submit", function (e) {
        if (vide) { e.preventDefault(); alert("Signez dans le cadre avant de valider."); return; }
        if (f.dataset.confirm && !confirm(f.dataset.confirm)) { e.preventDefault(); return; }
        // fond blanc pour que la signature reste lisible dans le PDF
        var copie = document.createElement("canvas");
        copie.width = toile.width; copie.height = toile.height;
        var c = copie.getContext("2d");
        c.fillStyle = "#fff"; c.fillRect(0, 0, copie.width, copie.height); c.drawImage(toile, 0, 0);
        f.querySelector("input[name=signature]").value = copie.toDataURL("image/png");
      });
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer); else demarrer();
})();
