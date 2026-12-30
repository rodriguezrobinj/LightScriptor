"""Capa semántica de estructura de capítulos: numeración, huecos, roles y evidencias puntuadas."""

from dataclasses import dataclass
import re
import unicodedata

from .language import EN_NUMBER_WORDS, _EN_COMPOUND_TOKEN, _roman


# Pesos con nombre para puntuar y explicar decisiones estructurales.
BOOKMARK = 10
PRINTED_TOC = 7
CHAPTER_LABEL = 5
HEADING_STYLE = 4
TITLE_ART_OCR = 4
NUMBER_SEQUENCE = 3
SUBTITLE_BOOKMARK = -8
INDENTED_TOC = -6
SUBPART_STYLE = -5
FRAME_OR_SHOUT = -8
CHAPTER_THRESHOLD = 7  # puntuación mínima para promover o insertar un título como capítulo

EVIDENCE_LABELS = {
    "bookmark": "marcador del PDF",
    "printed_toc": "índice impreso",
    "chapter_label": "etiqueta de capítulo",
    "heading_style": "estilo de título",
    "title_art_ocr": "título leído por OCR",
    "number_sequence": "secuencia de capítulos",
    "subtitle_bookmark": "marcador secundario",
    "indented_toc": "entrada sangrada del índice",
    "subpart_style": "apartado interno",
    "frame_or_shout": "recuadro o grito",
}

# Adornos y palabras clave compartidos como fuente única sin importar pymupdf.
LABEL_DECOR = "»«-–—|·*~ "  # adornos alrededor de una etiqueta de capítulo: "» Capítulo 1 «", "«Prólogo»"
HEADING_DECOR = "◆◇♦■□●○◈❖✦✧★☆ "  # símbolos que adornan un título por delante o detrás: «◆Prólogo»
_DECOR = LABEL_DECOR + HEADING_DECOR
BACK_MATTER = re.compile(r"(ep[ií]logo|epilogue|palabras|afterword|posdata|postscript|notas?|cr[eé]ditos"
                         r"|agradecimientos|ilustraciones)\b", re.I)
SUBPART = re.compile(r"(parte|part|secci[oó]n|section|acto|act|arco|arc)(?:\s+[\w.]+|\d+\b)", re.I)
BARE_PART = re.compile(r"\d{1,2}")


def is_subpart(title):
    """Apartado sin nombre, como «Parte 2», «Acto 1», «Sección 3» o el número solo."""
    title = title.strip()
    return bool(SUBPART.fullmatch(title) or BARE_PART.fullmatch(title))


# Preliminares con texto que no son capítulos aunque lleven prosa debajo.
FRONT_MATTER = re.compile(
    r"\W*(personajes|characters|sinopsis|synopsis|cr[ée]ditos|credits|staff|glosario|glossary"
    r"|dramatis personae)\b",
    re.I,
)
# Títulos de secciones solo de láminas (Strongest Exorcist 1–6).
ART_SECTION = re.compile(
    r"(?:ilustraci[oó]n(?:es)?|illustrations?)(?:\s+(?:adicional(?:es)?|sin texto|extra|bonus))*\b",
    re.I,
)
# Una lámina a página completa con solo este rótulo es el contenido de su sección, no el fondo de un título
# («Presentación de Personajes» de 86)
ART_SHEET = re.compile(r"\W*(?:personajes|characters?|mapas?|maps?)\b|.*\b(?:personajes|characters?|mapas?|maps?)\W*$", re.I)
KEYWORDS = re.compile(
    r"(cap[ií]tulo|pr[oó]logo|ep[ií]logo|interludio|historia (?:paralela|corta|adicional)|palabras (?:de cierre|del autor)"
    r"|extra|parte|intermedio|chapter|prologue|epilogue|afterword|interlude|intermission)(?:\b|(?=\d+\b))",  # «Capítulo4» sin espacio
    re.I,
)

# Familias de etiquetas reconocidas por chapter_number, ordenadas de más larga a más corta.
_FAMILY_PATTERNS = (
    ("chapter", re.compile(r"(?:cap[ií]tulo|chapter)(?:(?=\d+\b)|\b)", re.I), False),
    ("chapter", re.compile(r"cap\.", re.I), False),
    ("chapter", re.compile(r"cap\b", re.I), True),  # «Cap 7» sí; «Cap Ana» sin número no
    ("prologue", re.compile(r"(?:pr[oó]logo|prologue)(?:(?=\d+\b)|\b)", re.I), False),
    ("epilogue", re.compile(r"(?:ep[ií]logo|epilogue)(?:(?=\d+\b)|\b)", re.I), False),
    ("interlude", re.compile(r"(?:interludio|interlude)(?:(?=\d+\b)|\b)", re.I), False),
    (
        "extra",
        re.compile(
            r"(?:historia\s+(?:paralela|extra|corta|adicional)|bonus\s+story|side\s+story"
            r"|extra|especial)(?:(?=\d+\b)|\b)",
            re.I,
        ),
        False,
    ),
    ("act", re.compile(r"(?:acto|act)(?:\b|(?=\d+\b))", re.I), True),
    ("part", re.compile(r"(?:parte|part)(?:(?=\d+\b)|\b)", re.I), False),
)

_SPECIAL_NUMBER = re.compile(r"(?:final|extra|especial)\b", re.I)
_ARABIC = re.compile(r"(\d+(?:[.,]\d+)?)(?!\w)")
_ROMAN_TOKEN = re.compile(r"([A-Za-z]+)(?=$|[\s:.\-–—|»«])")

_ES_UNITS = {
    "cero": 0, "uno": 1, "un": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4,
    "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
    "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
    "dieciseis": 16, "diecisiete": 17, "dieciocho": 18, "diecinueve": 19,
    "veinte": 20, "veintiuno": 21, "veintiun": 21, "veintidos": 22, "veintitres": 23,
    "veinticuatro": 24, "veinticinco": 25, "veintiseis": 26, "veintisiete": 27,
    "veintiocho": 28, "veintinueve": 29,
}
_ES_TENS = {
    "treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60,
    "setenta": 70, "ochenta": 80, "noventa": 90,
}

_ES_COMPOUND = re.compile(
    rf"({'|'.join(_ES_TENS)})\s+y\s+(uno|un|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve)\b"
)
_EN_COMPOUND = re.compile(_EN_COMPOUND_TOKEN)
_SINGLE_WORD = re.compile(r"([a-z]+)\b")


@dataclass(frozen=True)
class Gap:
    """Hueco en la numeración entera de capítulos entre los títulos after y before."""

    after: int
    before: int
    missing: tuple[int, ...]


@dataclass(frozen=True)
class Evidence:
    """Señal puntuada que apoya o penaliza una decisión estructural."""

    code: str
    weight: int
    detail: str = ""


@dataclass(frozen=True)
class StructureDecision:
    """Resultado puntuado de clasificar un título a partir de sus evidencias."""

    role: str
    score: int
    evidence: tuple[Evidence, ...] = ()


def _strip_accents(text):
    """Quita tildes manteniendo espacios y puntuación para analizar números en palabras."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def _word_number(rest):
    """Número en palabras y longitud consumida, para conservar el nombre que le sigue."""
    folded = _strip_accents(rest).lower()
    m = _ES_COMPOUND.match(folded)
    if m:
        return float(_ES_TENS[m[1]] + _ES_UNITS[m[2]]), m.end()
    m = _EN_COMPOUND.match(folded)
    if m:
        return float(EN_NUMBER_WORDS[re.sub(r"[\s-]+", "-", m[0])]), m.end()
    m = _SINGLE_WORD.match(folded)
    if not m:
        return None
    word = m[1]
    if word in ("cien", "ciento", "hundred"):
        return 100.0, m.end()
    # «un»/«una» seguido de palabras normales es artículo indeterminado («Parte una galleta»), no el número 1.
    tail = folded[m.end():].lstrip()
    if word in ("un", "una") and tail and tail[0] not in ":.-–—|»«":
        return None
    for table in (_ES_UNITS, _ES_TENS, EN_NUMBER_WORDS):
        if word in table:
            return float(table[word]), m.end()
    return None


def chapter_number(text):
    """Extrae (familia, valor) de un título de capítulo o None si no lleva etiqueta conocida.
    familia en {'chapter', 'prologue', 'epilogue', 'interlude', 'extra', 'part', 'act'}.
    valor es float para arábigos, decimales, romanos o palabras (0–100) y None en «Final»/«Extra»/«Especial»."""
    parsed = _chapter_parts(text)
    return parsed[:2] if parsed else None


def _chapter_parts(text):
    """Familia, valor, etiqueta y resto del título tras leer el número completo."""
    clean = unicodedata.normalize("NFC", text or "").strip(_DECOR).strip()
    if not clean:
        return None
    for family, pattern, needs_number in _FAMILY_PATTERNS:
        m = pattern.match(clean)
        if not m:
            continue
        rest = clean[m.end():]
        # Sin espacio ni número pegado, una palabra distinta no es etiqueta.
        s = rest.lstrip()
        value = None
        if s and s[0] not in ":|»«":
            # «Capítulo - 3» permite un guion antes de cifras, pero no antes de un subtítulo.
            probe = s[1:].lstrip() if s[0] in "-–—" and s[1:].lstrip()[:1].isdigit() else s
            if (m_num := _ARABIC.match(probe)):
                value = float(m_num[1].replace(",", "."))
                rest = probe[m_num.end():]
            elif _SPECIAL_NUMBER.match(_strip_accents(s)):
                value = None
            elif (word_val := _word_number(s)) is not None:
                value, size = word_val
                rest = s[size:]
            elif (m_rom := _ROMAN_TOKEN.match(s)):
                token = m_rom[1]
                roman_val = _roman(token.upper())
                # En minúsculas solo cuenta si cierra la etiqueta (evita «Prólogo vi una luz»).
                if roman_val is not None and (token.isupper() or m_rom.end() == len(s) or s[m_rom.end()] in ":.-–—|»«"):
                    value = float(roman_val)
                    rest = s[m_rom.end():]
        if needs_number and value is None:
            return None
        return family, value, m[0], rest
    return None


def number_gaps(titles):
    """Detecta huecos de 1 a 3 capítulos enteros en titles = [(índice, texto)] en orden.
    Solo sigue la familia 'chapter' con valores enteros; bajar reinicia la serie y decimales/None no la rompen."""
    gaps = []
    last_idx = last_num = None
    for idx, text in titles:
        parsed = chapter_number(text)
        if not parsed:
            continue
        family, value = parsed
        if family != "chapter" or value is None or not value.is_integer():
            continue
        num = int(value)
        if last_num is not None and num > last_num + 1:
            missing_count = num - last_num - 1
            if 1 <= missing_count <= 3:
                gaps.append(Gap(last_idx, idx, tuple(range(last_num + 1, num))))
        last_idx, last_num = idx, num
    return gaps


def structure_why(evidence):
    """Resume una lista de Evidence o pares (código, peso) en texto legible en español."""
    parts = []
    for item in evidence:
        if isinstance(item, Evidence):
            code, weight, detail = item.code, item.weight, item.detail
        else:
            code, weight = item[0], item[1]
            detail = item[2] if len(item) > 2 else ""
        label = EVIDENCE_LABELS.get(code, detail or code)
        sign = f"{weight:+d}" if weight else "0"
        parts.append(f"{label} ({sign})")
    return " · ".join(parts)


def structure_decision(evidence, role="chapter"):
    """Calcula la puntuación de un conjunto de evidencias y decide si alcanza CHAPTER_THRESHOLD."""
    items = tuple(
        item if isinstance(item, Evidence) else Evidence(item[0], item[1], item[2] if len(item) > 2 else "")
        for item in evidence
    )
    score = sum(item.weight for item in items)
    return StructureDecision(role if score >= CHAPTER_THRESHOLD else "subpart", score, items)


def title_role(text):
    """Clasifica un título como 'chapter', 'subpart', 'front', 'back', 'art' o ''."""
    clean = unicodedata.normalize("NFC", text or "").strip(_DECOR).strip()
    if not clean:
        return ""
    if ART_SECTION.fullmatch(clean):
        return "art"
    if is_subpart(clean):
        return "subpart"
    if FRONT_MATTER.match(clean):
        return "front"
    if BACK_MATTER.match(clean):
        return "back"
    if KEYWORDS.match(clean) or chapter_number(clean) is not None:
        return "chapter"
    return ""
