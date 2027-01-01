"""Las letras del modelo, las empaquetadas (OFL) y las propias elegidas, dentro del .docx para que Word las vea igual que el PDF."""
import hashlib
import html
import re
import uuid
from pathlib import Path

from lnc.motor.convert.docx_styles import R_NS, W_NS
from lnc.motor.convert.fonts import FONT_DIR, _sfnt_family_name, find_system_font, model_font_dir, screen_epub_fonts
from lnc.motor.design.model_fonts import obfuscate

from . import docx_parts as parts
from .files import escape

FACES = {("700", "normal"): "Bold", ("400", "italic"): "Italic", ("700", "italic"): "BoldItalic"}


def _custom_faces(extra_paths):
    """{familia_casefold: [(weight, slant, Path)]} para fuentes .ttf elegidas desde archivo."""
    out = {}
    for raw in extra_paths or ():
        path = Path(raw)
        if not path.is_file() or path.suffix.lower() != ".ttf":
            continue
        _, denied, _ = screen_epub_fonts({path.name: (path, 0)}, "")
        if denied:
            continue
        try:
            family = _sfnt_family_name(path.read_bytes()) or path.stem
        except OSError:
            continue
        out.setdefault(family.casefold(), []).append((None, None, path))
    return out


def font_files(xml, extra_paths=()):
    """{archivo de word/: contenido} con la tabla de letras de un documento, o {} si todas son del equipo.
    Incrusta las letras del modelo, las OFL empaquetadas en la app (Literata, Bitter, Liberation Serif, Eagle Lake)
    y cualquier .ttf propio elegido en las opciones del libro."""
    table, rels, files = "", [], {}
    custom = _custom_faces(extra_paths)
    allowed_dirs = (model_font_dir(), FONT_DIR)
    for name in sorted({html.unescape(m) for m in re.findall(r'w:ascii="([^"]+)"', xml)}):
        candidates = [(w, s, p) for w, s, p, _ in find_system_font(name)
                      if p.parent in allowed_dirs and p.suffix.lower() == ".ttf"]
        if not candidates:
            candidates = custom.get(name.casefold(), [])
        faces, seen = "", set()
        for weight, slant, path in candidates:
            slot = FACES.get((weight, slant), "Regular")
            if slot in seen:
                continue
            seen.add(slot)
            data = path.read_bytes()
            key = "{" + str(uuid.UUID(bytes=hashlib.sha1(data).digest()[:16])).upper() + "}"
            rels.append((f"rId{len(rels) + 1}", f"{parts.OFFICE}/font", f"fonts/font{len(rels) + 1}.odttf", False))
            files[rels[-1][2]] = obfuscate(data, key)
            faces += f'<w:embed{slot} r:id="{rels[-1][0]}" w:fontKey="{key}"/>'
        if faces:
            table += f'<w:font w:name="{escape(name)}">{faces}</w:font>'
    if files:
        files["fontTable.xml"] = f'{parts.XML}<w:fonts xmlns:w="{W_NS}" xmlns:r="{R_NS}">{table}</w:fonts>'
        files["_rels/fontTable.xml.rels"] = parts.relationships(rels)
    return files
