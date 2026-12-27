"""Colores de los tipos de fila de la lista de capítulos, en claro y en oscuro, sin importar Qt."""

# Colores de los tipos de fila de la lista ("" = el del texto normal). Todo texto llega a 4,5:1 (WCAG AA).
# Ilustración en violeta y separador en pardo: el verde es «correcto» y el naranja «Revisar» en el resto de la app
KINDS = {False: {"chapter": "", "subtitle": "#555555", "cut": "#737373", "image": "#6a4fb3", "dropped": "#6a6a6a",
                 "separator": "#6d5c46", "hidden": "#6a6a6a"},
         True: {"chapter": "", "subtitle": "#b0b0b8", "cut": "#96969e", "image": "#b39ddb", "dropped": "#a2a2aa",
                "separator": "#c9b79c", "hidden": "#a2a2aa"}}
