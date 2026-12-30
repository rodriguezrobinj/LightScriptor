"""Capítulos que quizá no lo son: qué dice a favor y en contra de cada título, para que la persona decida."""

import re

from lnc.motor.convert.markup import _letters, _plain
from lnc.motor.convert.structure import ART_SECTION, ART_SHEET, KEYWORDS, chapter_number

from .model import Issue, _cut
from .structure import TOC_TITLE, active_chapters

# Páginas de un libro que nunca llevan etiqueta de capítulo
KNOWN = re.compile(r"\W*(?:sinopsis|cr[eé]ditos|notas?|agradecimientos|dedicatoria|glosario|portada|contraportada|introducci[oó]n"
                   r"|prefacio|conclusi[oó]n|final|palabras|sobre|acerca|t[ií]tulo|synopsis|credits|contents)\b", re.I)
ENOUGH, FEW = 1500, 600  # letras: con más, hay capítulo debajo; con menos, casi nada


def chapter_signals(book, titles):
    """{bloque: (a favor, en contra)} de cada capítulo; titles: {bloque: su título}, en el orden del libro."""
    order, blocks = list(titles), book.blocks
    label = {k: bool(chapter_number(t) or KEYWORDS.match(t) or KNOWN.match(t) or ART_SECTION.match(t) or ART_SHEET.match(t)
                     or TOC_TITLE.fullmatch(t)) for k, t in titles.items()}
    before = {k: next((b for b in reversed(blocks[:k]) if b.keep), None) for k in order}
    opens = {k: before[k] is None or before[k].kind == "image" or before[k].page != blocks[k].page for k in order}
    found, last, seen = {}, None, set()
    for k, nxt in zip(order, [*order[1:], len(blocks)]):
        good, bad, title, others = [], [], titles[k], [o for o in order if o != k]
        parsed = chapter_number(title)
        number = parsed[1] if parsed and parsed[0] == "chapter" else None
        if label[k]:
            good.append("lleva etiqueta o número de capítulo")
        elif len(others) >= 4 and sum(label[o] for o in others) >= 0.7 * len(others):
            bad.append("los demás llevan etiqueta o número y este no")
        if number is not None and last is not None and number == last + 1:
            good.append("sigue la numeración")
        last = number if number is not None else last
        if opens[k]:
            good.append("abre página")
        elif len(others) >= 4 and sum(opens[o] for o in others) >= 0.8 * len(others):
            bad.append("está a media página y los demás la abren")
        letters = sum(_letters(_plain(b)) for b in blocks[k + 1:nxt] if b.kind == "p" and b.keep)
        if letters >= ENOUGH:
            good.append("tiene texto de capítulo debajo")
        elif letters < FEW:
            bad.append("apenas tiene texto debajo")
        if not label[k] and (title[:1] in "—«“\"" or title[:1].islower() or title.rstrip("»”\"")[-1:] in ".,;:!"):
            bad.append("está escrito como una frase")
        if not label[k] and title.casefold() in seen:
            bad.append("ya hay otro con el mismo título")
        seen.add(title.casefold())
        found[k] = good, bad
    return found


def check_doubtful_chapters(ctx, titles, chapters):
    """Aviso por cada título sin etiqueta con más señales en contra que a favor. El índice de un EPUB no se discute."""
    if ctx.book.origin:
        return []
    given = list(ctx.book.candidates if chapters is None else chapters)
    names = dict(zip(given, titles)) if isinstance(titles, (tuple, list)) and len(titles) == len(given) else {}
    shown = {k: names.get(k) or _plain(ctx.blocks[k]).strip() for k in active_chapters(ctx.book, chapters)}
    return [Issue("chapter-doubt", k, ctx.blocks[k].page, "Revisar", "Título que quizá no abre capítulo",
                  f"«{shown[k]}»: {'; '.join(bad)}." + (f" A favor: {'; '.join(good)}." if good else ""),
                  "Si no es un capítulo, cámbialo a Subtítulo (tecla S) o quítalo (tecla Q) en la lista. Si lo es, ignora el aviso.",
                  _cut(shown[k]), text=shown[k])
            for k, (good, bad) in chapter_signals(ctx.book, shown).items() if len(bad) >= 2 and len(bad) > len(good)]
