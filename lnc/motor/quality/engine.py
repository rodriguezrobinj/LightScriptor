"""Orquestador del informe de calidad, cálculo de rangos en el editor y cachés compartidas."""

import os
import re

from lnc.motor.convert.language import CJK, _block_names, _honorific_forms, _honorific_key
from lnc.motor.convert.elements import cells_text
from lnc.motor.convert.markup import (
    ICON, _letters, _line, _plain, _unhtml, _words_around, is_raw_table, line_text, shown_text,
)
from lnc.util import registro

from .coherence import (
    _draft_scan,
    check_draft,
    check_duplicate_far,
    check_orphan_notes,
    check_scene_breaks,
    check_scene_text,
)
from .chapters import check_doubtful_chapters
from .confusions import check_confusions
from .lemma import _verb_root
from .links import broken_links
from .model import KIND_LAYER
from .names import _name_variants, check_glossary, check_honorific
from .lexicon import words
from .ocr import _foreign, _ocr_spanish_scan, _ocr_unicode_scan, check_ocr
from .spelling import _spell_tokens, check_spelling
from .structure import (
    active_chapters,
    build_context,
    check_book_confidence,
    check_broken,
    check_capital,
    check_chapter_confidence,
    check_chapter_gaps,
    check_echo,
    check_end,
    check_english,
    check_icon,
    check_joined,
    check_link,
    check_long,
    check_lower,
    check_merged,
    check_repeated_or_number,
    check_short_chapter,
    check_skipped,
    check_title_case,
    check_twice,
    check_typos,
    check_unpaired,
    filter_unpaired_style,
)
from .style import (
    _crutch_scan,
    _long_sentence_scan,
    _mente_scan,
    check_crutch,
    check_long_sentence,
    check_mente,
    check_style_book,
)
from .typos import MOJIBAKE, _echo, _englishy, _facts, _find_echo, _typos, _unpaired
from .usage import _english_left_scan, _usage_scan, check_usage

REPORT_MEMOS = (
    _unhtml, _letters, _honorific_key, _honorific_forms, _facts, _typos, _unpaired, _echo, _find_echo,
    _englishy, _spell_tokens, _ocr_unicode_scan, _ocr_spanish_scan, _draft_scan,
    _usage_scan, _english_left_scan, _crutch_scan, _mente_scan, _long_sentence_scan, _verb_root,
    _foreign, _block_names,
)
_MEMO_LEXICON = None  # diccionario con el que se llenaron las cachés de REPORT_MEMOS


def report_memos():
    """Lo que quality_report recuerda de cada párrafo. El primer informe de un libro se hace en el proceso de
    trabajo: la ventana recibe esto con él, y su primera edición no lo recalcula entero (2–3 s parada)."""
    return {f.__name__: f.cache for f in REPORT_MEMOS}


def seed_report_memos(memos):
    """Añade a la ventana lo que el proceso de trabajo recordó (report_memos)."""
    for f in REPORT_MEMOS:
        f.cache.update(memos.get(f.__name__, {}))


def _fresh_memos():
    """Vacía las cachés si cambió el diccionario (Opciones o su archivo): recuerdan avisos que dependen de él."""
    global _MEMO_LEXICON
    lex = words()
    if lex is not _MEMO_LEXICON and lex != _MEMO_LEXICON:
        if _MEMO_LEXICON is not None:
            for f in REPORT_MEMOS:
                f.cache.clear()
        _MEMO_LEXICON = lex


def _issue_span(issue, blocks):
    """(inicio, fin) del problema del aviso en el texto del párrafo como lo muestra el editor (sin etiquetas, con
    «[Nota: …]»): el editor lo subraya ahí, como Word, y no el párrafo entero. None si no se sabe."""
    b = blocks[issue.block]
    shown = shown_text(b, issue.block)
    if issue.kind == "icon":
        return shown.find("\ufffc"), shown.find("\ufffc") + 1
    text, lead = shown.strip(), len(shown) - len(shown.lstrip())
    edit = issue.edit
    if edit and edit[2] and edit[:2] == (issue.block, issue.block + 1):  # arreglo de este párrafo: lo que cambia
        after = line_text(edit[2])
        if b.kind == "heading" and after.startswith("# "):
            after = after[2:]
        start = len(os.path.commonprefix([shown, after]))
        tail = len(os.path.commonprefix([shown[start:][::-1], after[start:][::-1]]))
        return _words_around(shown, start, max(start, len(shown) - tail))
    if issue.kind == "unknown-word" and issue.text:
        m = re.search(rf"(?<![\w-]){re.escape(issue.text)}(?![\w-])", shown)
        if m:
            return m.span()
    if (issue.kind in ("draft", "orphan-note", "paronym-check", "imperative",
                       "english-left", "cjk-mark", "false-friend",
                       "crutch", "mente", "same-start", "long-sentence", "address", "variant",
                       "ocr", "glued", "split-word", "hyphen-break", "homoglyph", "invisible") and issue.text):
        pos = shown.find(issue.text)
        if pos < 0:
            pos = shown.lower().find(issue.text.lower())
        if pos >= 0:
            return pos, pos + len(issue.text)
    if b.kind != "p" or text != _plain(b).strip():  # con notas, las posiciones de _plain no valen aquí
        return (lead, lead + len(text)) if text else None
    if issue.kind == "capital":
        start, end = _facts(text)[4]
        return _words_around(shown, lead + start, lead + end)
    if issue.kind == "broken":
        m = MOJIBAKE.search(text) or re.search("\ufffd", text)
        return _words_around(shown, lead + m.start(), lead + m.end()) if m else None
    if issue.kind == "unpaired" and _unpaired(text):
        pos = _unpaired(text)[0]
        return lead + pos, lead + pos + 1
    if issue.kind == "echo" and _echo(text):
        return tuple(lead + p for p in _echo(text))
    if issue.kind == "lower":
        return lead, lead + len(text.split()[0])
    if issue.kind == "end":
        return lead + len(text) - len(text.split()[-1]), lead + len(text)
    return lead, lead + len(text)


@registro.timed
def quality_report(book, echoes=False, glossary=(), lang="es", titles=None, chapters=None, layers=None, known=(), pace=None):
    """Lo sospechoso del libro, para revisarlo: [Issue], por página. Cada aviso dice el problema, la
    solución y, si se puede arreglar solo, el cambio para edit_section y su vista previa. Con echoes, también
    las palabras repetidas cerca (muchos avisos de estilo); glossary, los nombres de la serie como deben ir.
    lang: idioma del libro; las erratas, calcos y ecos son del español, y «sin traducir» busca inglés.
    titles: los títulos de capítulo de la lista de la ventana, a los que llegan los enlaces «lnc:cap:».
    chapters: índices activos de capítulo en la lista de la ventana: lo que saldrá en el libro. None, sin lista: todos los
    títulos que encontró el análisis (book.candidates). Una lista vacía es un libro sin capítulos, no lo mismo que None.
    layers: capas activas ("core", "language", "style"); None aplica core+language y style solo con echoes.
    known: palabras adicionales que la ortografía del informe da por buenas (diccionarios de serie y personal).
    pace: función sin argumentos que se llama a cada párrafo; desde un hilo, sirve para ceder el paso o, con una excepción, dejarlo."""
    pace = pace or (lambda: None)
    pace()
    _fresh_memos()
    active = ({"core", "language"} | ({"style"} if echoes else set())) if layers is None else set(layers)
    core, language, style = "core" in active, "language" in active, "style" in active
    ctx = build_context(book, glossary, lang, active, known=known)
    blocks = ctx.blocks
    report = check_skipped(ctx) if core else []

    if core or language or style:
        for k, b in enumerate(blocks):
            pace()
            if b.kind != "p":
                ctx.prev_text = None if b.kind in ("heading", "break") else ctx.prev_text
                ctx.prev_crutch = None
                continue
            text = cells_text(b).strip()
            prose = not is_raw_table(b)  # de una tabla, solo las palabras: sus celdas no son frases
            if core or language:
                number, link, broken, english, capital, letter_end = _facts(text)
                english = english and not ctx.in_english
                japanese = bool(CJK.search(text))  # aún sin traducir: las reglas del español no le valen
                # un EPUB no tiene números de página ni encabezados: «１» es el número de sección (Re Zero 1, Kadokawa)
                number = number and not book.origin
            else:
                number = link = broken = english = capital = letter_end = japanese = False
            nxt = _plain(blocks[k + 1]).strip() if core and k + 1 < len(blocks) and blocks[k + 1].kind == "p" else ""
            if core and prose:
                report.extend(check_twice(ctx, k, b, text))
                report.extend(check_lower(ctx, k, b, text))
                report.extend(check_long(ctx, k, b, text))
                merged_issues, has_merged = check_merged(ctx, k, b, text)
                report.extend(merged_issues)
                report.extend(check_joined(ctx, k, b, text, has_merged))
                report.extend(check_repeated_or_number(ctx, k, b, text, number))
                report.extend(check_link(ctx, k, b, text, link))
                report.extend(check_broken(ctx, k, b, text, broken))
            if language:
                report.extend(check_english(ctx, k, b, text, english))
            if core and prose:
                report.extend(check_unpaired(ctx, k, b, text, nxt, link))
            if style and prose:
                report.extend(check_echo(ctx, k, b, text))
                report.extend(check_crutch(ctx, k, b, text))
                report.extend(check_mente(ctx, k, b, text))
                report.extend(check_long_sentence(ctx, k, b, text))
            line = _line(b, k) if core or language else ""
            if core:
                report.extend(check_icon(ctx, k, b, line, text))
            if language:
                report.extend(check_typos(ctx, k, b, line, text, link, japanese))
                report.extend(check_usage(ctx, k, b, line, text, link=link, broken=broken,
                                          english=english, japanese=japanese))
                if prose and ctx.spanish and not (link or broken or english):
                    report.extend(check_confusions(ctx, k, b, line, text))
                report.extend(check_spelling(ctx, k, b, text, link=link, broken=broken,
                                             english=english, japanese=japanese, line=line))
                bare = ICON.sub("\ufffc", line)  # honoríficos y nombres, no en las letras del PNG de un icono
                report.extend(check_honorific(ctx, k, b, line, bare, text))
                report.extend(check_glossary(ctx, k, b, line, bare, text))
            if core and prose:
                report.extend(check_capital(ctx, k, b, text, capital, link))
                report.extend(check_end(ctx, k, b, text, nxt, letter_end, link))
                report.extend(check_ocr(ctx, k, b, text, line=line, link=link, broken=broken,
                                        english=english, japanese=japanese))
                report.extend(check_draft(ctx, k, b, text))
                report.extend(check_scene_text(ctx, k, b, text))
            ctx.prev_text = text

    if core:
        report = filter_unpaired_style(ctx, report)
        limits = active_chapters(book, chapters)
        whole_issues, whole = check_book_confidence(ctx, limits)
        report.extend(whole_issues)
        for k in ctx.heads[:-1]:
            report.extend(check_title_case(ctx, k, _plain(blocks[k]).strip()))
        for k, nxt in zip(limits, [*limits[1:], len(blocks)]):  # hasta el siguiente que sale, no el siguiente título
            if blocks[k].kind == "heading":
                title = _plain(blocks[k]).strip()
                report.extend(check_short_chapter(ctx, k, nxt, title))
                report.extend(check_chapter_confidence(ctx, k, nxt, title, whole))
        report.extend(check_chapter_gaps(ctx, titles, chapters))
        report.extend(check_doubtful_chapters(ctx, titles, chapters))
        report.extend(check_duplicate_far(ctx, chapters))
        report.extend(check_orphan_notes(ctx, chapters))
        report.extend(check_scene_breaks(ctx, chapters))
    if language and ctx.spanish:
        report += _name_variants(blocks)
    if style:
        report.extend(check_style_book(ctx))
    if core:
        report += broken_links(book, titles, chapters)
    for issue in report:
        pace()
        issue.layer = KIND_LAYER[issue.kind]  # la capa sale de KINDS: un detector nuevo no puede olvidarla
        if issue.block is not None:
            issue.span = _issue_span(issue, blocks)
    return sorted(report, key=lambda r: (r.page, r.block if r.block is not None else -1))
