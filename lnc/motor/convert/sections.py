"""Convenciones de títulos, créditos y selección de secciones del libro."""

import html
import re

from .markup import TAGS
from .structure import (BACK_MATTER as BACK_MATTER, BARE_PART as BARE_PART, KEYWORDS, LABEL_DECOR,
                        SUBPART as SUBPART, is_subpart as is_subpart)


TOC_SKIPPED = "se omitió como índice del PDF"  # motivo en Book.skipped de una página de índice
WORD_DRAWING = "es un gráfico o un SmartArt de Word"  # motivo en Book.skipped: no lleva imagen, solo sus datos

END_PUNCT = (".", "!", "?", "…", '"', "'", "»", "”", "’", ":", ")", "]")  # "]": notas del traductor

# palabras completas: «discordia» o «twitteros» no son publicidad del grupo
# «Patreons» (Nageki 1) sí; «@Dierch» sí, un correo no; y la última página de los repositorios, sin enlace a la vista
# («Download all your fav Light Novels at Just Light Novels»)
LINKS = re.compile(r"https?://|www\.|\b(?:facebook|twitter|discord|patreon|ko-fi|paypal|instagram|tiktok|wixsite"
                   r"|blogspot)s?\b|(?<![\w.@])@[^\W\d_]\w{2,}"
                   r"|\b(?:download all your|descarga todas tus)\b.{0,20}\bnovel", re.I)


def link_sections(book):
    """Títulos cuya sección es publicidad del grupo (redes, Patreon, enlaces): corta, de menos de 2000
    letras, y con algún enlace. La sección llega hasta donde la quitaría write_epub. En los
    preliminares cuenta también la página: en una página de créditos con enlaces (Re Zero) se quitan
    todos sus títulos, no solo el último. Un EPUB de entrada sale como es: nada que proponer."""
    if book.origin:
        return []
    heads = [k for k, b in enumerate(book.blocks) if b.kind == "heading"]
    first = book.blocks[book.candidates[0]].page if book.candidates else 0
    linked = {b.page for b in book.blocks if b.page < first and b.kind in ("p", "heading") and LINKS.search(b.html)}
    found = [k for k in heads if book.blocks[k].page in linked]
    for k in heads:
        chapter = k in book.candidates
        end = next((j for j in heads if j > k and (j in book.candidates or not chapter)), len(book.blocks))
        text = " ".join(TAGS.sub("", b.html) for b in book.blocks[k:end] if b.kind in ("p", "heading"))
        if len(text) < 2000 and LINKS.search(text) and k not in found:
            # Mitsuha 1: «Epílogo 1» (prosa del autor con una URL a una revista) no es publicidad del grupo
            title = html.unescape(TAGS.sub("", book.blocks[k].html)).strip(LABEL_DECOR)
            paras = [TAGS.sub("", b.html) for b in book.blocks[k + 1:end] if b.kind == "p"]
            if (KEYWORDS.match(title) and len(paras) >= 3
                    and sum(bool(LINKS.search(p)) for p in paras) * 3 < len(paras)):
                continue
            found.append(k)
    # Un título sin nada debajo justo antes de la publicidad («¡Gracias por Leer!», Mitsuha 6) va con ella
    for at in range(len(heads) - 2, -1, -1):
        k, nxt = heads[at], heads[at + 1]
        if nxt in found and k not in found and all(b.kind == "heading" for b in book.blocks[k:nxt]):
            found.append(k)
    # Y lo que la sigue sin texto hasta el final del libro («Ilustraciones por RicMo90» y el logo, Easygoing 3)
    # Roku de Nashi 2: el marcador «Fecha de elaboración del PDF» abre capítulo bajo las palabras del traductor
    if found:
        last = max(found)
        tail = [k for k in heads if k > last]
        if tail and not any(b.kind == "p" for b in book.blocks[tail[0]:]):
            found.extend(tail)
    return sorted(found)



CREDIT = re.compile(r"(autor|author|escrito por|historia|traducci[oó]n|traductor(?:es)?|translation|ilustraci[oó]n(?:es)?"
                    r"|ilustrador(?:a|es)?|illustrations?|correcci[oó]n|corrector(?:a|es)?|edici[oó]n|editor(?:a|es)?)"
                    r"([^:]{0,40}):\s*(.+)", re.I)


def _credits(blocks):
    """Autor y traductor desde la página de créditos de los preliminares ("Autor: Tappei Nagatsuki",
    "Traducción al español: …"). Una línea que acaba en guion sigue en la siguiente. La traducción a
    otro idioma ("Traducción al inglés") no cuenta: es la de la edición de la que se tradujo."""
    lines, found = [], {}
    for b in blocks:
        if b.kind == "p":
            text = html.unescape(TAGS.sub("", b.html)).strip()
            if lines and re.search(r"[-–]$", lines[-1]):
                lines[-1] += " " + text
            else:
                lines.append(text)
    for line in lines:
        m = CREDIT.match(line)
        if not m:
            continue
        what, detail, value = m.group(1).lower(), m.group(2).lower(), m.group(3).strip(" -–")
        if what.startswith(("autor", "author", "escrito", "historia")):
            found.setdefault("author", value)
        elif what.startswith(("ilustr", "illustr")):
            found.setdefault("illustrator", value)
        elif what.startswith("correc"):
            found.setdefault("proofreader", value)
        elif what.startswith(("edici", "editor")):  # "Edición de las ilustraciones en español: …"
            found.setdefault("editor", value)
        elif not re.search(r"ingl[eé]s|japon[eé]s|english|japanese", detail) or "español" in detail:
            found.setdefault("translator", value)
    return found



def skipped(book, chapters, removed):
    """Índices de los bloques de las secciones quitadas: un capítulo se lleva todo hasta el siguiente capítulo; un
    subtítulo, hasta el siguiente título."""
    starts, skip = dict(chapters), set()
    for k in removed:
        chapter = k in book.candidates or k in starts
        end = next((j for j in range(k + 1, len(book.blocks))
                    if book.blocks[j].kind == "heading" and (j in starts or not chapter)), len(book.blocks))
        skip.update(range(k, end))
    return skip



PART_TITLE = re.compile(r"(parte|volumen|libro|part|book)\b", re.I)  # portadillas: sin texto a propósito
# Portadilla de capítulo sin texto (Farming Life 1): en el índice agrupa los capítulos que la siguen, hasta la
# siguiente portadilla o el final del libro (epílogo, palabras del autor…)
CARD_TITLE = re.compile(r"(cap[ií]tulo|chapter|parte|part|acto|act|arco|arc|libro|book|volumen|volume)(?:\b|(?=\d+\b))", re.I)

# Tamaños del PDF: (ancho, alto en puntos, letra). A5 para leer o imprimir; 6″ para lectores que leen mal el EPUB
