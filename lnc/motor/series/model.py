"""Datos de una serie: sus tomos, el diseño que comparten, el canon de nombres y términos, y los avisos entre tomos."""

import dataclasses
import re
from dataclasses import dataclass, field

# Lo que da el aspecto al libro: lo que se compara entre tomos y lo que «Igualar el diseño» copia (no los datos del
# tomo ni los glosarios, que ya se heredan aparte)
DESIGN = {"style": "estilo", "separator": "separador", "separator_icon": "separador", "separator_color": "separador",
          "font": "letra", "font_file": "letra", "typography": "tipografía", "indent_all": "sangría",
          "hyphenate": "guiones", "title_style": "títulos", "heading_font": "letra de títulos",
          "heading_font_file": "letra de títulos", "box_style": "recuadros", "note_style": "notas",
          "toc_style": "índice", "toc_subtitles": "índice", "toc_title": "índice", "toc_nav_subtitles": "índice",
          "toc_heading_align": "índice", "toc_sub_layout": "índice", "toc_sub_style": "índice",
          "toc_reading_format": "índice", "toc_reading_total": "índice", "toc_inc_synopsis": "índice",
          "toc_inc_credits": "índice", "toc_inc_front_imgs": "índice", "toc_inc_notes": "índice",
          "full_page": "ilustraciones", "css_overrides": "CSS", "template": "plantilla",
          "named_styles": "estilos con nombre"}
# Lo que es de toda la serie aunque el tomo ya tenga revisión: glosarios, diccionario, personajes y fragmentos
VOCAB = ("words", "glossary", "tr_glossary", "tr_notes", "tr_cards", "snippets", "grammar_rules")
KINDS = {"personaje": "Personaje", "lugar": "Lugar", "habilidad": "Habilidad", "organizacion": "Organización",
         "termino": "Término"}
ISSUES = {"glosario_desviado": "Términos distintos al glosario", "nombre_inconsistente": "Nombres escritos distinto",
          "orden_volumen": "Numeración de los tomos", "metadato_serie": "Datos de la colección",
          "diseno_desfasado": "Diseño distinto", "estilo_faltante": "Estilos con nombre"}


def volume_number(text):
    """El número de un tomo («2.5», «2,5», «Vol. 3»), o None si no empieza por él: «Extra 1» no es el tomo 1."""
    found = re.match(r"\s*(?:vol(?:umen|\.)?|tomo)?\s*(\d+(?:[.,]\d+)?)", str(text or ""), re.I)
    return float(found[1].replace(",", ".")) if found else None


@dataclass(frozen=True)
class VolumeRef:
    """Un tomo de la serie y su estado. stamp: (fecha, tamaño, identidad) de su revisión, o None si no tiene."""
    path: str
    review_path: str = ""
    volume: str = ""
    title: str = ""
    stamp: tuple | None = None
    done: int = 0
    total: int = 0
    score: int | None = None
    epub_status: str = ""
    block_count: int = 0

    @property
    def number(self):
        return volume_number(self.volume)

    @property
    def label(self):
        """Cómo se nombra en los avisos: «tomo 3», o su título si no tiene número."""
        return f"tomo {self.volume}" if self.volume else self.title or re.split(r"[\\/]", self.path)[-1]

    @property
    def order(self):
        """Por número («2.5» entre 2 y 3); los que no lo tienen («Extra»), al final."""
        name = re.split(r"[\\/]", self.path)[-1]
        return (1, 0, self.volume, name) if self.number is None else (0, self.number, "", name)


@dataclass(frozen=True)
class CanonEntry:
    """Un nombre o término de la serie. term: el original si se tradujo (glosario de traducción); variants: las otras
    formas y en qué tomos salen; count: veces que sale en los tomos leídos; source: de dónde sale («detectado» en el
    texto, «glosario», «traduccion» o «notas» de personajes)."""
    term: str
    kind: str
    canonical: str
    variants: dict = field(default_factory=dict)
    notes: str = ""
    first_volume: str = ""
    source: str = "detectado"
    count: int = 0


@dataclass(frozen=True)
class Canon:
    entries: tuple = ()


@dataclass(frozen=True)
class SeriesIssue:
    """Un aviso entre tomos. severity: uno de quality.LEVELS; replace: (forma mala, forma buena) si se arregla con un
    reemplazo."""
    kind: str
    severity: str
    volume_path: str
    volume_label: str
    summary: str
    detail: str = ""
    suggested_fix: str = ""
    replace: tuple = ()


@dataclass(frozen=True)
class SeriesRecord:
    """Una serie en el índice. design_master: el diseño fijado al igualar la serie ({} si nunca se igualó: manda el
    del último tomo revisado). digests: lo leído de cada revisión (catalog.digest), por la clave de su ruta."""
    series_id: str
    name: str
    aliases: tuple = ()
    volumes: tuple = ()
    design_master: dict = field(default_factory=dict)
    canon: Canon = Canon()
    updated_at: str = ""
    digests: dict = field(default_factory=dict)

    def to_dict(self):
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data):
        """La serie de un .json del índice. Lanza TypeError, ValueError, KeyError o AttributeError si está dañado."""
        def known(kind, values):
            names = {f.name for f in dataclasses.fields(kind)}
            return {k: v for k, v in values.items() if k in names}  # de otra versión: lo que no se conoce se ignora

        volumes = tuple(VolumeRef(**{**known(VolumeRef, v), "stamp": tuple(v["stamp"]) if v.get("stamp") else None})
                        for v in data["volumes"])
        canon = Canon(tuple(CanonEntry(**known(CanonEntry, e)) for e in data["canon"]["entries"]))
        digests = {str(k): {**d, "stamp": tuple(d["stamp"]) if d.get("stamp") else None}
                   for k, d in data["digests"].items()}
        return cls(**{**known(cls, data), "aliases": tuple(data["aliases"]), "volumes": volumes, "canon": canon,
                      "design_master": dict(data["design_master"]), "digests": digests})
