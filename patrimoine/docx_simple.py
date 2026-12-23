"""Documents Word (.docx) écrits par l'appli, sans modèle : titres, paragraphes, listes, tableaux et blocs de signature.

Sert aux actes juridiques des sociétés (rapport de gestion, convocation, feuille de présence, procès-verbaux) : un
fichier Word que l'on relit et modifie avant de le signer."""
import io
import zipfile
from html import escape

_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""
_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""
_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:lang w:val="fr-FR"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/><w:jc w:val="both"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Titre"><w:name w:val="Title"/><w:pPr><w:jc w:val="center"/><w:spacing w:before="120" w:after="240"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/><w:color w:val="1F3A5F"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Titre1"><w:name w:val="heading 1"/><w:pPr><w:keepNext/><w:spacing w:before="280" w:after="120"/><w:jc w:val="left"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/><w:color w:val="1F3A5F"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Centre"><w:name w:val="Centre"/><w:pPr><w:jc w:val="center"/><w:spacing w:after="60"/></w:pPr></w:style>
</w:styles>"""
_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _runs(texte, gras=False, italique=False):
    """Texte → runs ; **gras** à l'intérieur du texte, sauts de ligne gardés."""
    out = []
    morceaux = str(texte).split("**")
    for i, m in enumerate(morceaux):
        if not m:
            continue
        b = gras or i % 2 == 1
        rpr = ("<w:b/>" if b else "") + ("<w:i/>" if italique else "")
        lignes = m.split("\n")
        for k, l in enumerate(lignes):
            if k:
                out.append("<w:r><w:br/></w:r>")
            out.append(f'<w:r>{"<w:rPr>" + rpr + "</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{escape(l, quote=False)}</w:t></w:r>')
    return "".join(out)


def _p(texte, style=None, gras=False, italique=False, centre=False, retrait=False):
    ppr = ""
    if style or centre or retrait:
        ppr = "<w:pPr>" + (f'<w:pStyle w:val="{style}"/>' if style else "") + ('<w:jc w:val="center"/>' if centre else "") \
              + ('<w:ind w:left="567" w:hanging="283"/>' if retrait else "") + "</w:pPr>"
    return f"<w:p>{ppr}{_runs(texte, gras, italique)}</w:p>"


def _tableau(lignes, entete=True, largeurs=None):
    n = max(len(l) for l in lignes)
    largeurs = largeurs or [9000 // n] * n
    grille = "".join(f'<w:gridCol w:w="{w}"/>' for w in largeurs)
    bord = '<w:top w:val="single" w:sz="4" w:color="999999"/><w:left w:val="single" w:sz="4" w:color="999999"/>' \
           '<w:bottom w:val="single" w:sz="4" w:color="999999"/><w:right w:val="single" w:sz="4" w:color="999999"/>' \
           '<w:insideH w:val="single" w:sz="4" w:color="999999"/><w:insideV w:val="single" w:sz="4" w:color="999999"/>'
    rows = []
    for i, l in enumerate(lignes):
        cells = []
        for j, c in enumerate(list(l) + [""] * (n - len(l))):
            fond = '<w:shd w:val="clear" w:color="auto" w:fill="E9EEF5"/>' if entete and i == 0 else ""
            droite = j > 0 and isinstance(c, str) and c[:1].isdigit() or (isinstance(c, str) and c[:1] in "−-" and c[1:2].isdigit())
            jc = '<w:jc w:val="right"/>' if droite else '<w:jc w:val="left"/>'
            cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{largeurs[j]}" w:type="dxa"/>{fond}</w:tcPr>'
                         f'<w:p><w:pPr><w:spacing w:after="0"/>{jc}</w:pPr>{_runs(c, gras=entete and i == 0)}</w:p></w:tc>')
        rows.append("<w:tr>" + "".join(cells) + "</w:tr>")
    return f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>{bord}</w:tblBorders></w:tblPr>' \
           f'<w:tblGrid>{grille}</w:tblGrid>{"".join(rows)}</w:tbl><w:p/>'


def document(blocs):
    """blocs : [(genre, contenu)] ; genres : titre, sous_titre, h1, p, gras, italique, liste, tableau, saut, signatures."""
    corps = []
    for genre, contenu in blocs:
        if genre == "titre":
            corps.append(_p(contenu, "Titre"))
        elif genre == "sous_titre":
            corps.append(_p(contenu, "Centre"))
        elif genre == "h1":
            corps.append(_p(contenu, "Titre1"))
        elif genre == "p":
            corps.append(_p(contenu))
        elif genre == "gras":
            corps.append(_p(contenu, gras=True))
        elif genre == "italique":
            corps.append(_p(contenu, italique=True))
        elif genre == "liste":
            corps += [_p("–  " + x, retrait=True) for x in contenu]
        elif genre == "tableau":
            corps.append(_tableau(contenu))
        elif genre == "saut":
            corps.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        elif genre == "signatures":
            corps.append(_tableau([[n for n in contenu], ["\n\n\n" for _ in contenu]], entete=True))
    xml = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {_NS}><w:body>{"".join(corps)}' \
          '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" ' \
          'w:header="567" w:footer="567" w:gutter="0"/></w:sectPr></w:body></w:document>'
    sortie = io.BytesIO()
    with zipfile.ZipFile(sortie, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/styles.xml", _STYLES)
        z.writestr("word/document.xml", xml)
    return sortie.getvalue()
