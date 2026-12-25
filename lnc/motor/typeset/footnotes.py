"""Notas al pie: sacarlas del HTML de los capítulos y repartirlas al pie de cada página."""

import re
from dataclasses import dataclass

NOTE_SCALE = 0.82  # letra de la nota respecto de la del texto
RULE_SHARE = 0.35  # filete: parte del ancho de la caja
MAX_SHARE = 0.35   # parte del alto de la caja que se guarda para lo que queda de una nota larga
RULE_GAP = 1.1     # em entre el texto y la primera nota, con el filete en medio
NOTE_GAP = 0.25    # em entre notas
KEEP = 2           # líneas de una nota partida, como poco, en cada página: una nota corta no se parte

NOTE_CSS = (f"div.lnc-nota {{ font-size: {NOTE_SCALE}em; line-height: 1.35; margin: 0; padding: 0; border: 0; }}\n"
            "div.lnc-nota p { margin: 0; text-indent: 0; }\n")

_NOTE_KIND = re.compile(r"""epub:type\s*=\s*["'][^"']*\b(?:footnote|endnote|rearnote)\b|role\s*=\s*["']doc-(?:footnote|endnote)""")
_NOTE_CLASS = re.compile(r"""\bclass\s*=\s*["']nota["']""")
_NOTE_ID = re.compile(r"""(?:^|\s)id\s*=\s*["']([^"']+)["']""")
HIDDEN = re.compile(r"display\s*:\s*none")


def is_note(node):
    """¿El nodo (faithful.Node) es el cuerpo de una nota? Las de la app, class="nota"; las de otros EPUB, por su tipo."""
    return (node.tag in ("aside", "div", "li", "p") and bool(_NOTE_ID.search(node.attrs))
            and bool(_NOTE_KIND.search(node.attrs) or _NOTE_CLASS.search(node.attrs)))


def extract_notes(text, root):
    """Cuerpos y llamadas por separado para conservar las notas que no salen del flujo."""
    from lnc.motor.faithful.markup import _attr

    notes, links, stack = {}, set(), [root]
    while stack:
        node = stack.pop()
        if is_note(node):
            body = f'<div class="lnc-nota">{text[node.inner:node.inner_end]}</div>'
            notes[_NOTE_ID.search(node.attrs)[1]] = (node.start, node.end, body)
        elif not HIDDEN.search(_attr(node.attrs, "style")):  # la de un título oculto no se maqueta: su nota, en el texto
            if node.tag == "a" and (href := _attr(node.attrs, "href")):
                links.add(href)
            stack += node.children
    return notes, links


@dataclass
class NotePart:
    """Las líneas first..last de una nota maquetada, en una página."""
    key: tuple
    segment: object
    first: int
    last: int

    @property
    def height(self):
        return self.segment.atoms[self.last].y1 - self.segment.atoms[self.first].y0


def allot(waiting, room, em, keep=KEEP):
    """Reparte las notas en espera [(clave, segmento, primera línea)] en un hueco de room puntos. Devuelve
    ([NotePart], las que quedan, alto usado con el filete). keep: líneas que no se separan de una nota partida."""
    parts, used = [], RULE_GAP * em
    for n, (key, segment, first) in enumerate(waiting):
        top, last = segment.atoms[first].y0, None
        gap = NOTE_GAP * em if parts else 0
        for k in range(first, len(segment.atoms)):
            if used + gap + segment.atoms[k].y1 - top > room:
                break
            last = k
        left = len(segment.atoms) - 1
        if last is not None and last < left:
            last = min(last, left - keep)
            last = None if last - first + 1 < keep else last
        if last is None:
            return parts, list(waiting[n:]), used if parts else 0
        parts.append(NotePart(key, segment, first, last))
        used += gap + parts[-1].height
        if last < len(segment.atoms) - 1:
            return parts, [(key, segment, last + 1), *waiting[n + 1:]], used
    return parts, [], used if parts else 0
