"""Lectura de texto plano (.txt), Markdown (.md), HTML (.html) y carpetas de capítulos como libros editables."""

import base64
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from .images import load_cover, to_jpeg
from .markup import SCENE_BREAK, _plain, table_align
from .model import Block, Book, BookError, _series_volume
from .pdf_headings import CHAPTER_LABEL, HEADING_DECOR, KEYWORDS, LABEL_DECOR, printed_contents
from .pdf_paragraphs import DIALOGUE_OPEN
from .structure import FRONT_MATTER, chapter_number

TEXT_EXTS = (".txt", ".md", ".markdown", ".html", ".htm")

_CHAPTER_LINE = re.compile(
    r"^(?:cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude|"
    r"parte|part|acto|act|ep[ií]grafe|palabras del autor|afterword|extra|historia extra)(?:\b|(?=\d+\b)).*",
    re.I,
)
_TXT_AMBIGUOUS = re.compile(r"^(?:parte|part|acto|act|extra)\b", re.I)


def _is_txt_chapter(line):
    """¿Línea de apertura de capítulo en texto plano? Rechaza prosa que empieza por «Parte de…»."""
    if not line or len(line) > 100 or line.lstrip().startswith(DIALOGUE_OPEN):
        return False
    clean = line.strip(LABEL_DECOR + HEADING_DECOR).strip()
    if not clean or not _CHAPTER_LINE.match(clean):
        return False
    bare = clean.rstrip(":").strip()
    if clean.endswith(".") and not CHAPTER_LABEL.fullmatch(bare.rstrip(".")):
        parsed = chapter_number(clean)
        if not (parsed and parsed[0] == "chapter" and parsed[1] is not None and ":" in clean):
            return False
    if _TXT_AMBIGUOUS.match(clean):
        parsed = chapter_number(clean)
        rest = _TXT_AMBIGUOUS.sub("", bare).strip()
        return (not rest or clean.rstrip().endswith(":")
                or bool(parsed and parsed[1] is not None)
                or bool(re.match(r"^(?:final|extra|especial)\b|[:\-–—]", rest, re.I)))
    return True
_MD_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*$")
_MD_RULE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_MD_IMAGE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
_MD_BOLD_ITALIC = re.compile(r"\*\*\*([^*]+?)\*\*\*")
_MD_BOLD = re.compile(r"\*\*([^*]+?)\*\*|__([^_]+?)__")
_MD_ITALIC = re.compile(r"(?<!\*)\*([^*]+?)\*(?!\*)|(?<!\w)_([^_]+?)_(?!\w)")
_MD_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
_MD_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_MD_STRIKE = re.compile(r"~~(\S(?:.*?\S)?)~~")
_MD_LINK = re.compile(r"(?<!!)\[([^\[\]]+)\]\(&lt;(https?://.+?)&gt;\)|(?<!!)\[([^\[\]]+)\]\((https?://[^\s()]+)\)")
_MD_ANCHOR = re.compile(r"(?<!!)\[([^\[\]]+)\]\(#[^\s()]*\)")  # a otro capítulo: aquí no hay a dónde ir
_MD_TAG = re.compile(r"&lt;(u|sup|sub|mark|ruby|rt)&gt;(.*?)&lt;/\1&gt;", re.S)
_MD_NOTE = re.compile(r"^\[\^([^\]\s]+)\]:\s*(.+)$", re.M)
_MD_CALL = re.compile(r"\[\^([^\]\s]+)\]")
_MD_ITEM = re.compile(r"(-|\d{1,9}\.)\s+(?=\S)")
_MD_RULE_ROW = re.compile(r"\|(?:\s*:?-+:?\s*\|)+")
_HIDDEN = 0xE000  # zona privada de Unicode: ahí esperan los caracteres escapados mientras se busca el formato
_NATURAL = re.compile(r"(\d+)")


def _natural_key(path):
    return [int(p) if p.isdigit() else p.casefold() for p in _NATURAL.split(path.stem)]


def _read_decoded(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _md_inline(text):
    """Convierte el formato en línea de Markdown (énfasis, código, tachado, enlaces y las etiquetas <u>, <sup>,
    <ruby>… con las que exporta la app) a HTML escapado de LightScriptor."""
    def hide(literal):
        return "".join(chr(_HIDDEN + ord(c)) if c.isascii() and not c.isalnum() and c != " " else c for c in literal)

    text = _MD_ESCAPE.sub(lambda m: hide(m[1]), text)
    text = _MD_CODE.sub(lambda m: f"{chr(_HIDDEN + 1)}{hide(m[2].strip(' '))}{chr(_HIDDEN + 2)}", text)
    escaped = html.escape(text, quote=False)
    escaped = _MD_LINK.sub(lambda m: f'<a href="{hide(html.unescape(m[2] or m[4]).replace(chr(34), "%22"))}">{m[1] or m[3]}</a>', escaped)
    escaped = _MD_ANCHOR.sub(r"\1", escaped)
    escaped = _MD_STRIKE.sub(r"<s>\1</s>", escaped)
    escaped = _MD_BOLD_ITALIC.sub(r"<b><i>\1</i></b>", escaped)
    escaped = _MD_BOLD.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", escaped)
    escaped = _MD_ITALIC.sub(lambda m: f"<i>{m.group(1) or m.group(2)}</i>", escaped)
    while (tagged := _MD_TAG.sub(r"<\1>\2</\1>", escaped)) != escaped:  # de fuera adentro
        escaped = tagged
    escaped = re.sub(r"&lt;br\s*/?&gt;", "<br/>", escaped)
    escaped = escaped.replace(chr(_HIDDEN + 1), "<code>").replace(chr(_HIDDEN + 2), "</code>")
    return re.sub("[\ue020-\ue07e]", lambda m: html.escape(chr(ord(m[0]) - _HIDDEN), quote=False), escaped)


def _md_table(rows, page):
    """Filas «| a | b |» de una tabla GFM como bloques de <tabla>; con la cabecera vacía, sin ella."""
    blocks = []
    for n, row in enumerate(rows):
        if n == 1:
            continue
        cells = [_md_inline(cell.strip().replace("\\|", "|")).replace("|", "&#124;")
                 for cell in re.split(r"(?<!\\)\|", row.strip())[1:-1]]
        if n or any(cells):
            blocks.append(Block("p", page, " | ".join(cells), align=table_align(n == 0)))
    return blocks


def _parse_frontmatter(text):
    """Extrae metadatos YAML simples al principio de un .md (--- ... ---) y devuelve (meta, resto)."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if lines[0].strip() != "---":
        return {}, text
    end = next((i for i in range(1, min(len(lines), 40)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, text
    meta = {}
    for line in lines[1:end]:
        if ":" in line:
            k, v = line.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            try:  # entre comillas dobles, con sus escapes: como lo escribe la app
                v = json.loads(v) if v.startswith('"') else v
            except ValueError:
                pass
            v = str(v).strip().strip("\"'")
            if k and v:
                meta[k] = v
    return meta, "\n".join(lines[end + 1:])


def _try_image(base_dir, ref):
    if ref.lstrip().startswith("data:"):  # página web de un solo archivo
        kind, _, data = ref.partition(",")
        try:
            return to_jpeg(base64.b64decode(data)) if "base64" in kind else b""
        except (ValueError, BookError):
            return b""
    target = (Path(base_dir) / ref.strip()).resolve()
    if "%" in ref and not target.is_file():
        target = (Path(base_dir) / unquote(ref.strip())).resolve()
    try:
        target.relative_to(Path(base_dir).resolve())
    except ValueError:
        return b""
    if not target.is_file():
        return b""
    try:
        return load_cover(target)
    except Exception:
        return b""


def _blocks_from_markdown(text, base_dir, page_start=1):
    blocks, candidates, page = [], [], page_start
    buf = []
    notes = dict(_MD_NOTE.findall(text))
    if notes:
        text = _MD_NOTE.sub("", text)

    def flush():
        if not buf:
            return
        lines = [s.strip() for s in buf if s.strip()]
        buf.clear()
        if len(lines) > 1 and lines[0].startswith("|") and _MD_RULE_ROW.fullmatch(lines[1]):
            blocks.extend(_md_table(lines, page))
            return
        # dos o más seguidas: una sola puede ser un diálogo con guion o un año al empezar el párrafo
        if len(lines) > 1 and all(map(_MD_ITEM.match, lines)):
            kind = "list-disc" if lines[0].startswith("-") else "list-decimal"
            blocks.extend(Block("p", page, _md_inline(_MD_ITEM.sub("", line, count=1)), align=kind) for line in lines)
            return
        # la barra al final de una línea es un salto dentro del párrafo
        joined = " ".join(re.sub(r"(?<!\\)\\$", "<br/>", line) for line in lines).replace("<br/> ", "<br/>")
        if joined:
            blocks.append(Block("p", page, _md_inline(joined)))

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        m_img = _MD_IMAGE.match(line)
        if m_img:
            flush()
            data = _try_image(base_dir, m_img.group(2))
            if data:
                blocks.append(Block("image", page, image=data))
                page += 1
                continue
        m_head = _MD_HEADING.match(line)
        if m_head:
            flush()
            level, title = len(m_head.group(1)), m_head.group(2).strip()
            idx = len(blocks)
            opening = f"<h{level}>" if level >= 2 else ""
            blocks.append(Block("heading", page, _md_inline(title), opening=opening))
            if level == 1:
                candidates.append(idx)
            page += 1
            continue
        if _MD_RULE.match(line) or SCENE_BREAK.fullmatch(line):
            flush()
            blocks.append(Block("break", page))
            continue
        if line.startswith(">"):
            flush()
            quoted = line.lstrip(">").strip()
            if quoted:
                blocks.append(Block("p", page, _md_inline(quoted), opening='<p class="cita">'))
            continue
        buf.append(line)
    flush()
    if notes:
        for b in blocks:
            b.html = _MD_CALL.sub(lambda m: f'<span class="nota">{_md_inline(notes[m[1]])}</span>' if m[1] in notes
                                  else m[0], b.html)
    return blocks, candidates, page


def _blocks_from_txt(text, page_start=1):
    blocks, candidates, page = [], [], page_start
    chunks = re.split(r"\n\s*\n+", text.strip())
    for chunk in chunks:
        lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        if not lines:
            continue
        if len(lines) == 1:
            one = lines[0]
            if SCENE_BREAK.fullmatch(one) or _MD_RULE.match(one):
                blocks.append(Block("break", page))
                continue
            m_head = _MD_HEADING.match(one)
            if m_head:
                idx = len(blocks)
                blocks.append(Block("heading", page, html.escape(m_head.group(2).strip(), quote=False)))
                if len(m_head.group(1)) == 1:
                    candidates.append(idx)
                page += 1
                continue
            if _is_txt_chapter(one):
                idx = len(blocks)
                blocks.append(Block("heading", page, html.escape(one, quote=False)))
                candidates.append(idx)
                page += 1
                continue
            blocks.append(Block("p", page, html.escape(one, quote=False)))
        else:
            # Si hay múltiples líneas sin línea en blanco, cada línea que parece párrafo entero va separada;
            # una etiqueta de capítulo sola («CAPÍTULO UNO:») se une con el nombre de la línea siguiente.
            pos = 0
            while pos < len(lines):
                ln = lines[pos]
                if SCENE_BREAK.fullmatch(ln) or _MD_RULE.match(ln):
                    blocks.append(Block("break", page))
                    pos += 1
                elif _is_txt_chapter(ln):
                    idx = len(blocks)
                    title_text = ln
                    bare = ln.strip(LABEL_DECOR + HEADING_DECOR).rstrip(":").strip()
                    # Una línea intermedia puede ser el inicio de un párrafo partido.
                    if (pos + 2 == len(lines) and CHAPTER_LABEL.fullmatch(bare)
                            and not (SCENE_BREAK.fullmatch(lines[pos + 1]) or _MD_RULE.match(lines[pos + 1])
                                     or _is_txt_chapter(lines[pos + 1]))
                            and len(lines[pos + 1]) <= 100 and not lines[pos + 1].startswith(DIALOGUE_OPEN)
                            and not lines[pos + 1].endswith((".", ",", ";", "!", "?", "…"))):
                        title_text = f"{bare}: {lines[pos + 1]}"
                        pos += 1
                    blocks.append(Block("heading", page, html.escape(title_text, quote=False)))
                    candidates.append(idx)
                    page += 1
                    pos += 1
                else:
                    blocks.append(Block("p", page, html.escape(ln, quote=False)))
                    pos += 1
    return blocks, candidates, page


_HTML_SKIP = ("script", "style", "head", "nav", "label")  # ni el índice ni los botones de la página son texto del libro


class _HtmlBookParser(HTMLParser):
    def __init__(self, base_dir, page_start=1):
        super().__init__(convert_charrefs=True)
        self.base_dir = base_dir
        self.page = page_start
        self.title = ""
        self.blocks = []
        self.candidates = []
        self._heading_levels = {}
        self._in_title = False
        self._skip = 0
        self._tag = ""
        self._buf = []
        self._inline = []

    def _flush(self):
        text = "".join(self._buf).strip()
        self._buf.clear()
        if not text:
            return
        if self._tag in ("h1", "h2", "h3", "h4"):
            idx = len(self.blocks)
            opening = f"<{self._tag}>" if self._tag != "h1" else ""
            self.blocks.append(Block("heading", self.page, text, opening=opening))
            self._heading_levels[idx] = int(self._tag[1])
            self.page += 1
        else:
            opening = '<p class="cita">' if self._tag == "blockquote" else ""
            self.blocks.append(Block("p", self.page, text, opening=opening))

    def finalize(self):
        """Los preliminares y las partes en h1 pueden preceder a capítulos numerados en h2."""
        self._flush()
        levels = sorted(self._heading_levels.items())
        h1 = [k for k, lvl in levels if lvl == 1]
        main = [k for k in h1 if not FRONT_MATTER.match(_plain(self.blocks[k]))]
        parsed = {k: chapter_number(_plain(self.blocks[k])) for k, lvl in levels if lvl <= 2}

        def numbered(k):
            return parsed[k] and parsed[k][0] == "chapter" and parsed[k][1] is not None

        if any(numbered(k) for k in main):
            self.candidates = h1
        elif len(main) <= 1:
            self.candidates = [k for k, lvl in levels if lvl <= 2]
        elif all(parsed[k] and parsed[k][0] == "part" for k in main):
            self.candidates = [k for k, lvl in levels if lvl == 1 or lvl == 2 and numbered(k)]
        else:
            self.candidates = h1

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _HTML_SKIP:
            self._skip += 1
            if tag == "head":
                return
        if tag == "title":
            self._in_title = True
            return
        if self._skip and tag != "title":
            return
        if tag in ("h1", "h2", "h3", "h4", "p", "blockquote", "li", "div", "td", "th", "caption"):
            if self._buf:
                self._flush()
            self._tag = tag
        elif tag == "hr":
            self._flush()
            self.blocks.append(Block("break", self.page))
        elif tag == "br" and self._buf:
            self._buf.append("<br/>")
        elif tag in ("i", "em"):
            self._inline.append("i")
            self._buf.append("<i>")
        elif tag in ("b", "strong"):
            self._inline.append("b")
            self._buf.append("<b>")
        elif tag == "img":
            self._flush()
            src = dict(attrs).get("src") or ""
            if src:
                data = _try_image(self.base_dir, src)
                if data:
                    self.blocks.append(Block("image", self.page, image=data))
                    self.page += 1

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
            return
        if tag in _HTML_SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in ("i", "em") and self._inline and self._inline[-1] == "i":
            self._inline.pop()
            self._buf.append("</i>")
        elif tag in ("b", "strong") and self._inline and self._inline[-1] == "b":
            self._inline.pop()
            self._buf.append("</b>")
        elif tag in ("h1", "h2", "h3", "h4", "p", "blockquote", "li", "div", "td", "th", "caption"):
            self._flush()
            self._tag = ""

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        clean = re.sub(r"\s+", " ", data)
        if clean.strip() or self._buf:
            self._buf.append(html.escape(clean, quote=False))


def _read_single(path, page_start=1):
    path = Path(path)
    raw = _read_decoded(path)
    suffix = path.suffix.lower()
    meta = {}
    if suffix in (".md", ".markdown"):
        meta, body = _parse_frontmatter(raw)
        blocks, candidates, page = _blocks_from_markdown(body, path.parent, page_start)
    elif suffix in (".html", ".htm"):
        parser = _HtmlBookParser(path.parent, page_start)
        parser.feed(raw)
        parser.finalize()
        blocks, candidates, page = parser.blocks, parser.candidates, parser.page
        if parser.title.strip():
            meta["title"] = parser.title.strip()
    else:
        blocks, candidates, page = _blocks_from_txt(raw, page_start)
    return meta, blocks, candidates, page


def read_text(path, progress=None):
    """Lee un archivo .txt, .md, .html o una carpeta de capítulos y devuelve un Book."""
    p = Path(path)
    if not p.exists():
        raise BookError(f"No se encuentra «{p.name}».")
    if p.is_dir():
        files = sorted((f for f in p.iterdir() if f.is_file() and f.suffix.lower() in TEXT_EXTS), key=_natural_key)
        if not files:
            raise BookError("La carpeta no contiene archivos .txt, .md ni .html.")
        blocks, candidates, meta, page = [], [], {}, 1
        for n, f in enumerate(files):
            m, b_list, c_list, page = _read_single(f, page)
            if not meta and m:
                meta = m
            offset = len(blocks)
            if not c_list and (not b_list or b_list[0].kind != "heading"):
                blocks.append(Block("heading", page, html.escape(f.stem, quote=False)))
                candidates.append(offset)
                offset += 1
                page += 1
            blocks.extend(b_list)
            candidates.extend(c + offset for c in c_list)
            if progress:
                progress(n + 1, len(files))
        stem = p.name
    else:
        meta, blocks, candidates, _ = _read_single(p, 1)
        if progress:
            progress(1, 1)
        stem = p.stem
    if not blocks:
        raise BookError(f"«{p.name}» no contiene texto para convertir.")
    listed = printed_contents(blocks)
    candidates = [k for k in candidates if k not in listed]
    if not candidates:
        first_h = next((i for i, b in enumerate(blocks) if b.kind == "heading"), None)
        if first_h is not None:
            candidates = [first_h]
    # Preliminares («Sinopsis», «Personajes», «Créditos») antes del primer capítulo con palabra clave quedan
    # como subtítulos, igual que en PDF y Word.
    if candidates:
        first_kw = next(
            (k for k in candidates if KEYWORDS.match(_plain(blocks[k]).strip(LABEL_DECOR + HEADING_DECOR).strip())),
            None,
        )
        if first_kw is not None:
            candidates = [k for k in candidates if not (k < first_kw and FRONT_MATTER.match(_plain(blocks[k]).strip()))]
    series, volume = _series_volume(stem, meta.get("title", ""))
    title = meta.get("title") or stem
    cover = b""
    if blocks and blocks[0].kind == "image" and blocks[0].image:
        cover = blocks[0].image
    return Book(
        title=title,
        author=meta.get("author", ""),
        cover=cover,
        blocks=blocks,
        candidates=candidates,
        series=meta.get("series") or series,
        volume=meta.get("volume") or volume,
        translator=meta.get("translator", ""),
        publisher=meta.get("publisher", ""),
        description=meta.get("description", ""),
    )


def new_blank_book(title="Libro nuevo", author="", chapters=("Prólogo", "Capítulo 1")):
    """Crea un Book en blanco con capítulos iniciales listo para editar desde cero."""
    blocks, candidates = [], []
    for n, name in enumerate(chapters, 1):
        candidates.append(len(blocks))
        blocks.append(Block("heading", n, html.escape(name, quote=False)))
        blocks.append(Block("p", n, "Escribe aquí el texto del capítulo."))
    return Book(title=title, author=author, cover=b"", blocks=blocks, candidates=candidates)


def create_blank_file(path, title="Libro nuevo", author="", chapters=("Prólogo", "Capítulo 1")):
    """Escribe un archivo Markdown inicial para crear un libro desde cero con soporte completo de revisiones."""
    p = Path(path)
    lines = ["---", f"title: {title}"]
    if author:
        lines.append(f"author: {author}")
    lines.append("---")
    lines.append("")
    for name in chapters:
        lines.append(f"# {name}")
        lines.append("")
        lines.append("Escribe aquí el texto del capítulo.")
        lines.append("")
    p.write_text("\n".join(lines), encoding="utf-8")
    return p
