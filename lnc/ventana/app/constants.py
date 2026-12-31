"""Reúne los valores que comparten las herramientas de la ventana."""

import logging
import os
import re
from lnc import ROOT
from lnc.ventana.options_table import FULL
from lnc.motor import convert
from lnc.qt import theme
from lnc.sesion.fields import (BOOK_FIELDS, EPUB_DEFAULTS, EPUB_STYLE_APP, EPUB_STYLE_CHOICES, EPUB_STYLE_ORIGINAL,
                               FONT_CHOICES, HEADING_OWN, INHERITED, LANG, LANGUAGES, MORE_FIELDS, SERIES_VOCAB, TOC_TITLES)
from lnc.sesion.rows import (BREAK_NEXT, CUT, DROPPED, IMAGE_NEXT, IMG, INDEX, KEYS, NEXT, OFF, ON, ROTATED, SEP,
                             SEP_SUB, SPLIT, WIDE_NEXT)
from lnc.util.system import EXPLORER  # noqa: F401 (se reexporta)
from pathlib import Path



COVER = "cover"  # fila fija de la portada, arriba de la lista: no es un bloque del libro
CONTENTS = "contents"  # fila fija de la página «Contenido» del EPUB, bajo la portada
KIND_TAG = {ON: "chapter", OFF: "subtitle", CUT: "cut", IMG: "image", DROPPED: "dropped", INDEX: "chapter",
            SPLIT: "image", ROTATED: "image", SEP: "separator", SEP_SUB: "subtitle"}  # estilo por tipo
LOG = logging.getLogger("app")  # registro.log: lo que hace la ventana (registro.py)


RECENT = 8  # PDF recientes que recuerda el menú
OUT_NAMES = ["Como el PDF", "Título del libro", "Serie - Volumen N"]  # Opciones → Salida → Nombre del EPUB
# Lo de «La aplicación» en Opciones que no es del editor: sus valores de fábrica
APP_DEFAULTS = {"level": FULL, "accent": "Azul", "ui_font": "9 pt", "reopen_last": False, "recent_max": RECENT, "check_updates": True,
                "out_name": OUT_NAMES[0],
                "out_folder": "", "spell_caps": False, "spell_dict": "", "spell_personal": [],
                "quality_language": True, "quality_off": [], "quality_levels": {},
                "grammar": {"engine": "local", "url": "", "user": "", "key": ""},  # key: cifrada (translate.protect)
                "books_key": "",  # clave de Google Books, cifrada
                "web_software": False}  # la lee webview.software() antes de la primera ventana
# Perfil de salida -> opciones que fija (los demás perfiles dejan las opciones como estén)
PROFILES = {"Personalizado": {}, **convert.OUTPUT_PROFILES}
KIND_COLOR = theme.kind_colors(False)  # colores de cada tipo de fila; en oscuro, theme.kind_colors(True)
PREVIEW_BOX = (480, 640)  # ancho y alto máximos de cada vista previa, en píxeles
PREVIEW_CHROME = 40       # alto de la fila ◀ leyenda ▶ de cada vista previa
PROFILE_DEVICES = {"Móvil": "Móvil", "Tablet": "Tablet", "E-reader de tinta": 'E-reader 6"', "Kindle": 'E-reader 6"',
                   "Kobo": 'E-reader 6"', "Lector antiguo (EPUB 2)": 'E-reader 6"'}  # perfil -> vista previa
THUMB_HEIGHT = 64         # alto de las miniaturas del PDF, en píxeles


MARK_TIPS = {"title": "empieza un capítulo (borde azul)", "image": "ilustración (borde violeta)"}
ICON = ROOT / "icon.ico"  # en el .exe, junto a los módulos (--add-data icon.ico;.)
LEVEL_NAMES = {"Grave": ("grave", "graves"), "Revisar": ("por revisar", "por revisar"),
               "Menor": ("menor", "menores")}  # singular y plural: «1 grave», «2 graves»
LEVEL_PLURAL = {level: names[1] for level, names in LEVEL_NAMES.items()}
# Herramientas con índices de bloques del libro: se cierran al restaurar una versión y al abrir otro libro
BLOCK_TOOLS = ("spelling_window", "page_window", "quality_window", "images_window", "weight_window", "cover_window", "goto_window",
               "more_window")
# Las que guardan en el libro abierto lo que leyeron del anterior: se cierran al abrir otro libro
BOOK_TOOLS = ("audio_window", "translate_window", "versions_window", "replacements_window", "glossary_window", "online_window",
              "characters_window")
