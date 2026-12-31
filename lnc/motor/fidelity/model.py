"""Lo que se cuenta de una comparación: páginas, diferencias y su gravedad según el modo."""
from dataclasses import dataclass, field

LEVELS = ("Grave", "Revisar", "Menor", "Igual")
STATUS = {"same": "Igual", "changed": "Con diferencias", "missing": "Falta en el resultado", "added": "Página añadida",
          "blank-missing": "Hoja vacía retirada", "blank-added": "Hoja vacía añadida", "split": "Dividida", "joined": "Unida",
          "spread": "Repaginada"}
TOLERANT, STRICT = "Tolerante", "Estricta"
MODES = (TOLERANT, STRICT)
TEXT, PICTURES, TYPE, SPACE, EDGES, PAGING, ASPECT = (
    "Texto", "Imágenes", "Tipografía", "Márgenes y espacio", "Encabezados y pies", "Paginación", "Aspecto")
CATEGORIES = (TEXT, PICTURES, TYPE, SPACE, EDGES, PAGING, ASPECT)


@dataclass
class Finding:
    """Una diferencia. sure: comprobada en el PDF; si no, estimada de la imagen. loss: contenido perdido o alterado, no
    aspecto. only: el modo en que cuenta ("" en los dos). boxes: dónde está, en puntos de la página del original."""
    category: str
    level: str
    text: str
    sure: bool = True
    loss: bool = False
    only: str = ""
    boxes: tuple = ()


@dataclass
class Page:
    """Una fila del informe. left y right: páginas desde 1, o None; more_left y more_right: las demás con las que se reparte
    su texto. strict y tolerant: coincidencia de aspecto de cada modo (0-100), o None si no se puede medir."""
    left: int | None
    right: int | None
    status: str
    level: str = "Igual"
    more_left: tuple = ()
    more_right: tuple = ()
    strict: float | None = None
    tolerant: float | None = None
    shift: tuple = (0, 0)      # puntos que se desplazó la mancha
    scale: float = 1.0         # tamaño del resultado respecto del original
    shared: float = 0.0        # parte de su texto que está en la página pareja
    by_sight: bool = False     # emparejadas por la imagen: solo una de las dos tiene texto
    size: float = 0.0          # puntos del lado mayor de la página del original
    checks: dict = field(default_factory=dict)  # comprobaciones de espacio: {nombre: ¿se conserva?}
    findings: list = field(default_factory=list)
    mode: str = TOLERANT

    @property
    def label(self):
        def side(first, more):
            pages = sorted(filter(None, (first, *more)))
            return "—" if not pages else str(pages[0]) if len(pages) == 1 else f"{pages[0]}–{pages[-1]}"
        return f"{side(self.left, self.more_left)} → {side(self.right, self.more_right)}"

    @property
    def score(self):
        return self.strict if self.mode == STRICT else self.tolerant

    @property
    def seen(self):
        """Las diferencias que cuentan en el modo de ahora, primero las graves."""
        return sorted((f for f in self.findings if f.only in ("", self.mode)), key=lambda f: LEVELS.index(f.level))

    @property
    def facts(self):
        return [f.text for f in self.seen if f.sure]

    @property
    def estimates(self):
        return [f.text for f in self.seen if not f.sure]


@dataclass
class Report:
    pages: list
    missing: list    # [(página del original, texto)]
    added: list      # [(página del resultado, texto)]
    moved: list      # [(página del original, página del resultado, texto)]
    words: tuple     # palabras de cada lado
    pairs: list      # avisos del libro entero
    repeated: int = 0     # palabras añadidas que ya estaban en el original
    readable: float = 1.0  # parte de las páginas del original cuyo texto se puede leer
    scanned: tuple = (False, False)
    styles: dict = field(default_factory=dict)    # palabras que conservan familia, cuerpo y énfasis, y total
    pictures: dict = field(default_factory=dict)  # ilustraciones conservadas, en orden, con menos resolución, y total
    mode: str = TOLERANT

    @property
    def text_score(self):
        """Porcentaje de palabras del original que están en el resultado, o None sin texto que leer."""
        if not self.words[0] or not self.words[1]:
            return None
        return 100 * (1 - min(1, sum(len(t.split()) for _, t in self.missing) / self.words[0]))


def grade(report, mode=TOLERANT):
    """Pone la gravedad de cada página según el modo. No vuelve a mirar los PDF: cambiar de modo es inmediato."""
    report.mode = mode
    for page in report.pages:
        page.mode = mode
        page.level = page.seen[0].level if page.seen else "Igual"
        if page.status in ("same", "changed"):
            page.status = "same" if page.level == "Igual" else "changed"
    return report


def by_severity(pages):
    return sorted(pages, key=lambda p: (LEVELS.index(p.level), 100 if p.score is None else p.score))
