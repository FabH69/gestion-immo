"""Version PDF d'un document Word rempli (bail, acte de cautionnement…), avec la mise en page du modèle.

LibreOffice (soffice) fait la conversion quand il est installé sur le serveur : rendu identique au Word.
Sinon, repli sur mammoth (Word → HTML) + WeasyPrint : textes, gras, titres et tableaux conservés, mise en page simplifiée."""
import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

STYLE_REPLI = """
@page { size: A4; margin: 18mm 16mm; }
body { font-family: "DejaVu Sans", Arial, sans-serif; font-size: 9.5pt; line-height: 1.35; color: #111; }
h1, h2, h3, h4 { margin: 10pt 0 4pt; } h1 { font-size: 14pt; text-align: center; } h2 { font-size: 11.5pt; } h3 { font-size: 10.5pt; }
p { margin: 0 0 5pt; text-align: justify; }
table { width: 100%; border-collapse: collapse; margin: 4pt 0 8pt; }
td, th { border: 1px solid #999; padding: 3pt 5pt; vertical-align: top; }
"""


def _soffice():
    return shutil.which("soffice") or shutil.which("libreoffice")


def _par_libreoffice(contenu, programme):
    with tempfile.TemporaryDirectory() as dossier:
        source = Path(dossier) / "document.docx"
        source.write_bytes(contenu)
        profil = Path(dossier) / "profil"
        try:
            subprocess.run([programme, "--headless", "--norestore", f"-env:UserInstallation=file://{profil}",
                            "--convert-to", "pdf", "--outdir", dossier, str(source)],
                           check=True, timeout=120, capture_output=True, env={**os.environ, "HOME": dossier})
        except (subprocess.SubprocessError, OSError):
            return None
        pdf = Path(dossier) / "document.pdf"
        return pdf.read_bytes() if pdf.exists() else None


def _par_html(contenu):
    import mammoth
    from weasyprint import HTML

    html = mammoth.convert_to_html(io.BytesIO(contenu)).value
    return HTML(string=f"<!doctype html><html lang='fr'><head><meta charset='utf-8'><style>{STYLE_REPLI}</style></head>"
                       f"<body>{html}</body></html>").write_pdf()


def docx_en_pdf(contenu):
    """Contenu PDF (bytes) du .docx donné (bytes)."""
    programme = _soffice()
    if programme:
        pdf = _par_libreoffice(contenu, programme)
        if pdf:
            return pdf
    return _par_html(contenu)
