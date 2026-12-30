"""Las letras que el libro tomó de su modelo, dentro del .docx: Word no sabe dónde las guarda la app."""
import hashlib
import html
import re
import uuid

from lnc.motor.convert.docx_styles import R_NS, W_NS
from lnc.motor.convert.fonts import find_system_font, model_font_dir
from lnc.motor.design.model_fonts import obfuscate

from . import docx_parts as parts
from .files import escape

FACES = {("700", "normal"): "Bold", ("400", "italic"): "Italic", ("700", "italic"): "BoldItalic"}


def font_files(xml):
    """{archivo de word/: contenido} con la tabla de letras de un documento, o {} si todas son del equipo. xml: sus partes ya escritas."""
    table, rels, files = "", [], {}
    for name in sorted({html.unescape(m) for m in re.findall(r'w:ascii="([^"]+)"', xml)}):
        faces = ""
        for weight, slant, path, _ in find_system_font(name):
            if path.parent == model_font_dir() and path.suffix == ".ttf":  # Word no lleva dentro las .otf
                data = path.read_bytes()
                key = "{" + str(uuid.UUID(bytes=hashlib.sha1(data).digest()[:16])).upper() + "}"
                rels.append((f"rId{len(rels) + 1}", f"{parts.OFFICE}/font", f"fonts/font{len(rels) + 1}.odttf", False))
                files[rels[-1][2]] = obfuscate(data, key)
                faces += f'<w:embed{FACES.get((weight, slant), "Regular")} r:id="{rels[-1][0]}" w:fontKey="{key}"/>'
        if faces:
            table += f'<w:font w:name="{escape(name)}">{faces}</w:font>'
    if files:
        files["fontTable.xml"] = f'{parts.XML}<w:fonts xmlns:w="{W_NS}" xmlns:r="{R_NS}">{table}</w:fonts>'
        files["_rels/fontTable.xml.rels"] = parts.relationships(rels)
    return files
