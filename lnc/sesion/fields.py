"""Campos de la revisión: cuáles hay, cuáles hereda la serie y qué valores admiten."""
import re

from lnc.motor import convert

LANGUAGES = ["es", "en", "pt", "fr", "it", "ja"]     # idioma del EPUB: lo usan la partición de palabras y la voz
LANG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*")  # el idioma va tal cual en el XML del EPUB
TOC_TITLES = ("contents", "table of contents", "contenido", "contenidos", "índice", "indice")  # índice impreso
# Lo que comparten los tomos de una serie: al abrir un tomo sin revisión se toma de otro ya revisado
INHERITED = ("author", "publisher", "translator", "illustrator", "subjects", "lang", "style", "separator",
             "separator_icon", "separator_color",
             "typography", "shrink", "shrink_size", "gray", "trim", "font", "font_file", "epub2", "reading",
             "contents", "toc_style", "toc_subtitles", "toc_title", "toc_nav_subtitles", "toc_heading_align",
             "toc_sub_layout", "toc_sub_style", "toc_reading_format", "toc_reading_total", "toc_inc_synopsis",
             "toc_inc_credits", "toc_inc_front_imgs", "toc_inc_notes", "full_page", "credits", "profile", "replacements", "horizontal", "kepub", "words", "hyphenate", "indent_all", "glossary", "tr_glossary", "tr_notes", "snippets",
             "book_type", "franchise", "author_native", "illustrator_native", "relay", "epub_by", "distributor", "links",
             "synopsis", "endnotes", "note_style", "title_style", "heading_font", "heading_font_file", "box_style", "logo", "template")
# De INHERITED, lo que es de toda la serie aunque el tomo ya tenga revisión: glosarios, diccionario, personajes y fragmentos
SERIES_VOCAB = ("words", "glossary", "tr_glossary", "tr_notes", "snippets")
BOOK_FIELDS = ("title", "author", "series", "volume", "publisher", "translator", "description", "illustrator",
               "proofreader", "editor", "original_title", "subjects", "date")  # datos del libro en la revisión
# Los de «Más datos…» (página de título y catálogo): también son datos del libro, como convert.Book
MORE_FIELDS = (("subtitle", "Subtítulo"), ("book_type", "Tipo"), ("franchise", "Franquicia"),
               ("rating", "Valoración (0-5)"), ("romaji_title", "Título romanizado"),
               ("author_native", "Autor en japonés"), ("illustrator_native", "Ilustrador en japonés"),
               ("relay", "Traducción intermedia"), ("epub_by", "Maquetación EPUB"), ("distributor", "Distribuye"),
               ("isbn", "ISBN"), ("asin", "ASIN"), ("source_url", "Enlace de la fuente"),
               ("revised", "Última corrección"), ("links", "Enlaces"))
BOOK_FIELDS += tuple(name for name, _ in MORE_FIELDS)
FONT_CHOICES = ["Del lector"] + list(convert.FONTS) + ["Otra…"]  # «Otra…» pide un archivo
HEADING_OWN = "Archivo propio"  # fuente de títulos de un archivo (heading_font_file)
# Un EPUB abierto sale como es: su CSS, sus separadores y sus páginas; la limpieza tipográfica ya la tiene
EPUB_DEFAULTS = {"style": convert.ORIGINAL, "separator": "Icono del original", "typography": False, "contents": False,
                 "credits": False, "synopsis": False}
WORK_KEYS = ("minutes", "paragraphs", "reviewed")
