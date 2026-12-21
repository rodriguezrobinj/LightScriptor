"""Plantillas de diseño: lo que se elige en «Diseñar plantilla…» (cabecera del capítulo, capitular, recuadros y notas)
pasado a CSS, sin que quien diseña escriba CSS. Va tras el estilo, los títulos y los recuadros: gana sobre ellos."""

import re

# Cada opción: lo que se ve en el diálogo -> su CSS. La primera de cada una es la que no cambia nada
ALIGN = {"Según el estilo": "", "Centrado": "center", "Izquierda": "left", "Derecha": "right"}
NUMBER = {"Según el estilo": "",
          "Pequeño": "h1 .num { font-size: 0.7em; font-weight: normal; font-variant: normal; letter-spacing: normal; }\n",
          "Grande": "h1 .num { font-size: 2.4em; font-weight: bold; line-height: 1.1; letter-spacing: normal; }\n",
          "Versalitas": "h1 .num { font-size: 0.8em; font-weight: normal; font-variant: small-caps; "
                        "letter-spacing: 0.15em; }\n",
          "Oculto": "h1 .num { display: none; }\n"}
ORNAMENT = {"Ninguno": "", "❖": "❖", "✦": "✦", "❧": "❧", "◆ ◆ ◆": "◆ ◆ ◆", "· · ·": "· · ·", "Línea": "line"}
BAND = {"Según el estilo": "",
        "Sin adorno": "border: 0; padding: 0; background-color: transparent;",
        "Línea abajo": "border: 0; border-bottom: 1px solid {ink}; padding: 0 0 0.5em; background-color: transparent;",
        "Doble línea": "border: 0; border-top: 1px solid {ink}; border-bottom: 1px solid {ink}; padding: 0.55em 0; "
                       "background-color: transparent;",
        "Recuadro": "border: 1px solid {ink}; padding: 0.65em 1em; background-color: transparent;",
        "Cinta": "border: 0; padding: 0.7em 0.9em; background-color: {band};",
        "Barra lateral": "border: 0; border-left: 4px solid {ink}; padding: 0.15em 0 0.15em 0.75em; "
                         "background-color: transparent;"}
SIZE = {"Según el estilo": "", "Normal": "1.3em", "Grande": "1.6em", "Muy grande": "2em"}
OPENING = {"Normal": "",
           "Capitular": "h1 + p::first-letter { float: left; font-size: 3.1em; line-height: 0.85; font-weight: bold; "
                        "margin: 0.06em 0.04em 0 0; color: {ink}; }\n",
           "Primera línea en versalitas": "h1 + p::first-line { font-variant: small-caps; letter-spacing: 0.05em; }\n",
           "Capitular y versalitas": "h1 + p::first-letter { float: left; font-size: 3.1em; line-height: 0.85; "
                                     "font-weight: bold; margin: 0.06em 0.04em 0 0; color: {ink}; }\n"
                                     "h1 + p::first-line { font-variant: small-caps; letter-spacing: 0.05em; }\n"}
# Recuadros (div.marco: estados de juego, mensajes) y notas (las de la página y el recuadro «nota»)
BOXES = {"Según el estilo": "",
         "Pantalla de juego": "div.marco { border: 0; border-radius: 5px; background-color: #000000; color: #ffffff; "
                              "box-shadow: 0 0 10px 1px #00219b; padding: 0.6em 1.2em; "
                              "text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }\n",
         "Ventana clara": "div.marco { border: 1px solid #5b7db8; border-radius: 6px; background-color: #eef3fb; "
                          "color: #1d2b44; padding: 0.6em 1.1em; box-shadow: none; text-shadow: none; }\n",
         "Pergamino": "div.marco { border: 1px solid #b9a77f; border-radius: 3px; background-color: #fbf6e9; "
                      "color: #3a3226; font-family: serif; padding: 0.6em 1.1em; box-shadow: none; text-shadow: none; }\n",
         "Línea simple": "div.marco { border: 1px solid {ink}; border-radius: 0; background-color: transparent; "
                         "color: inherit; box-shadow: none; text-shadow: none; }\n"}
NOTES = {"Según el estilo": "",
         "Barra gris": "div.marco.nota { border: 0; border-left: 4px solid #8a8a8a; background-color: #f2f2f2; "
                       "color: #333333; }\n",
         "Recuadro fino": "div.marco.nota { border: 1px solid #999999; border-left-width: 1px; background-color: "
                          "transparent; color: inherit; }\n.nota { border-top: 1px solid #999999; padding-top: 0.4em; }\n",
         "Discretas": "div.marco.nota { border: 0; background-color: transparent; color: #666666; font-style: italic; }\n"
                      ".nota { color: #666666; font-size: 0.8em; }\n"}
CHOICES = {"align": ALIGN, "number": NUMBER, "ornament": ORNAMENT, "band": BAND, "size": SIZE, "opening": OPENING,
           "box": BOXES, "note": NOTES}
TEMPLATE_DEFAULTS = {key: next(iter(options)) for key, options in CHOICES.items()} | {"color": ""}
COLOR = re.compile(r"#[0-9a-fA-F]{6}")

# Las letras se guardan junto a la plantilla, fuera del CSS de estas opciones.
GALLERY = {
    "Clásica": {
        "description": "Versalitas, adorno floral y capitular.",
        "template": {"align": "Centrado", "number": "Versalitas", "ornament": "❧", "band": "Sin adorno",
                     "size": "Grande", "opening": "Capitular", "box": "Línea simple", "note": "Discretas",
                     "color": "#743928"},
        "font": "Literata", "heading_font": "La del texto",
    },
    "Moderna": {
        "description": "Número grande y barra lateral en azul.",
        "template": {"align": "Izquierda", "number": "Grande", "band": "Barra lateral", "size": "Normal",
                     "box": "Ventana clara", "note": "Barra gris", "color": "#234b77"},
        "font": "Bitter", "heading_font": "La del texto",
    },
    "Pantalla de juego": {
        "description": "Cinta violeta y recuadros de estado con brillo.",
        "template": {"align": "Centrado", "number": "Pequeño", "ornament": "◆ ◆ ◆", "band": "Cinta",
                     "size": "Grande", "box": "Pantalla de juego", "note": "Recuadro fino", "color": "#4a3688"},
        "font": "Bitter", "heading_font": "La del texto",
    },
    "Pergamino": {
        "description": "Doble línea, letra caligráfica y recuadros de fantasía.",
        "template": {"align": "Centrado", "number": "Pequeño", "ornament": "❖", "band": "Doble línea",
                     "size": "Normal", "opening": "Capitular y versalitas", "box": "Pergamino", "note": "Discretas",
                     "color": "#705322"},
        "font": "Literata", "heading_font": "Eagle Lake",
    },
    "Minimalista": {
        "description": "Título limpio y notas discretas.",
        "template": {"align": "Izquierda", "number": "Oculto", "band": "Sin adorno", "size": "Normal",
                     "box": "Línea simple", "note": "Discretas", "color": "#333333"},
        "font": "Del lector", "heading_font": "La del texto",
    },
    "Romántica": {
        "description": "Cinta rosa, capitular y estrellas.",
        "template": {"align": "Centrado", "number": "Versalitas", "ornament": "✦", "band": "Cinta",
                     "size": "Grande", "opening": "Capitular", "box": "Línea simple", "note": "Discretas",
                     "color": "#973858"},
        "font": "Liberation Serif", "heading_font": "La del texto",
    },
    "Misterio": {
        "description": "Título a la derecha, con filete y tres puntos.",
        "template": {"align": "Derecha", "number": "Pequeño", "ornament": "· · ·", "band": "Línea abajo",
                     "size": "Grande", "opening": "Primera línea en versalitas", "box": "Línea simple",
                     "note": "Barra gris", "color": "#3d4540"},
        "font": "Liberation Serif", "heading_font": "La del texto",
    },
    "Ciencia ficción": {
        "description": "Marco turquesa y recuadros de interfaz.",
        "template": {"align": "Izquierda", "number": "Versalitas", "ornament": "Línea", "band": "Recuadro",
                     "size": "Grande", "box": "Ventana clara", "note": "Recuadro fino", "color": "#12666c"},
        "font": "Bitter", "heading_font": "La del texto",
    },
}


def clean_template(raw):
    """La plantilla guardada (revisión o ajustes) con solo lo que se conoce y cambia algo: lo escrito a mano mal y lo
    que deja el estilo como está, fuera (una plantilla neutra es {}, igual en todos los tomos)."""
    raw = raw if isinstance(raw, dict) else {}
    out = {key: value for key, value in raw.items()
           if key in CHOICES and value in CHOICES[key] and value != TEMPLATE_DEFAULTS[key]}
    if isinstance(raw.get("color"), str) and COLOR.fullmatch(raw["color"]):
        out["color"] = raw["color"].lower()
    return out


# la línea bajo el título sigue su alineación; sin alineación propia, centrada como hasta ahora
LINE_MARGIN = {"": "0.55em auto 0", "center": "0.55em auto 0", "left": "0.55em 0 0", "right": "0.55em 0 0 auto"}


def template_css(template):
    """CSS de una plantilla (clean_template). Vacía o con todo «Según el estilo»: "" (el libro sale igual)."""
    t = {**TEMPLATE_DEFAULTS, **clean_template(template)}
    ink = t["color"] or "#888888"
    # el color, muy claro, de fondo; rgba y no #rrggbbaa, que EPUB 2, RMSDK y los Kindle viejos ignoran
    band = "rgba({}, {}, {}, 0.13)".format(*bytes.fromhex(t["color"][1:])) if t["color"] else "rgba(128, 128, 128, 0.12)"
    head = []
    if ALIGN[t["align"]]:
        head.append(f"text-align: {ALIGN[t['align']]};")
    if SIZE[t["size"]]:
        head.append(f"font-size: {SIZE[t['size']]};")
    if t["color"]:
        head.append(f"color: {t['color']};")
    if BAND[t["band"]]:
        head.append(BAND[t["band"]].format(ink=ink, band=band))
    css = f"h1 {{ {' '.join(head)} }}\n" if head else ""
    css += NUMBER[t["number"]]
    mark = ORNAMENT[t["ornament"]]
    if mark == "line":
        css += f'h1::after {{ content: ""; display: block; width: 32%; margin: {LINE_MARGIN[ALIGN[t["align"]]]}; border-bottom: 1px solid {ink}; }}\n'
    elif mark:
        css += (f'h1::after {{ content: "{mark}"; display: block; font-size: 0.7em; font-weight: normal; '
                f'letter-spacing: 0.2em; margin-top: 0.4em; color: {ink}; }}\n')
    if mark:  # ni en los títulos dibujados, ni en la portadilla, ni en «Contenido»
        css += "h1.imagen::after, h1.tp-title::after, h1.toc::after { content: none; }\n"
    css += OPENING[t["opening"]].replace("{ink}", t["color"] or "inherit")
    css += BOXES[t["box"]].replace("{ink}", ink) + NOTES[t["note"]]
    return css
