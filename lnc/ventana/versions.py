"""Versiones del trabajo de un libro, como commits de git: oculta el zip junto al PDF (formato, escritura atómica y
copia del dañado), la comparación de estados y el diálogo «Versiones»."""
import difflib
import html
import json
import os
import shutil
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QSplitter, QStackedWidget, QVBoxLayout, QWidget

from lnc.motor import convert
from lnc.editor import editor
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.qt.qtk import messagebox

# Versiones del trabajo de un libro, como los commits de git: copias completas de la revisión en un zip junto al
# PDF. Restaurar una no borra las posteriores: así conviven alternativas del mismo tomo.
# No cuentan para saber si una versión automática repite la última
NOISE = ("problems", "pdf", "editor_at", "work", "faithful", "editor_history", "anchors", "threshold",
         "score", "epub_output")
COMPARE_LIMIT = 300  # párrafos cambiados que se muestran al comparar: más no se leen y la ventana tardaría
FIELD_LABELS = {"title": "Título", "author": "Autor", "series": "Serie", "volume": "Vol.", "publisher": "Grupo",
                "translator": "Traductor", "illustrator": "Ilustraciones", "proofreader": "Corrección",
                "editor": "Edición", "original_title": "Título original", "subjects": "Géneros", "date": "Fecha",
                "lang": "Idioma", "description": "Sinopsis", "cover": "Portada", "style": "Estilo",
                "epub_style": "Diseño de EPUB importados", "epub_looks": "Opciones y CSS del otro diseño de EPUB",
                "separator": "Separadores", "separator_icon": "Icono del separador",
                "separator_color": "Color de separadores", "font": "Fuente", "font_file": "Archivo de fuente", "profile": "Perfil",
                "typography": "Limpieza tipográfica", "gray": "Imágenes en gris", "shrink": "Reducir imágenes",
                "shrink_size": "Tamaño de las imágenes", "size_budget": "Peso máximo del EPUB", "trim": "Recortar márgenes blancos",
                "credits": "Página de título y créditos", "reading": "Minutos de lectura", "contents": "Índice",
                "toc_style": "Diseño del índice", "toc_subtitles": "Subtítulos en la página del índice",
                "toc_title": "Título de la página de índice", "toc_nav_subtitles": "Índice del lector",
                "toc_heading_align": "Alineación del encabezado del índice",
                "toc_sub_layout": "Disposición de subtítulos en el índice",
                "toc_sub_style": "Estilo de subtítulos en el índice",
                "toc_reading_format": "Formato de los minutos del índice",
                "toc_reading_total": "Tiempo total en el índice",
                "toc_inc_synopsis": "Sinopsis en la página del índice",
                "toc_inc_credits": "Página de título en el índice",
                "toc_inc_front_imgs": "Ilustraciones iniciales en el índice",
                "toc_inc_notes": "Notas en la página del índice", "epub2": "EPUB 2",
                "full_page": "Ilustraciones a página completa",
                "horizontal": "Texto en horizontal",
                "kepub": "Formato Kobo (KEPUB)", "hyphenate": "Partir palabras con guiones",
                "indent_all": "Sangría en todos los párrafos",
                "autocase": "Mayúsculas del español al abrir", "replacements": "Reemplazos",
                "words": "Diccionario de la serie", "glossary": "Glosario", "tr_glossary": "Glosario de traducción",
                "tr_notes": "Personajes y estilo de traducción", "tr_cards": "Fichas de términos y personajes",
                "snippets": "Fragmentos",
                "ignored": "Avisos ignorados", "comments": "Comentarios", "marks": "Marcadores",
                "alts": "Descripciones de ilustraciones", "art_recipes": "Limpieza de ilustraciones", "css_overrides": "CSS personalizado", "extra_files": "Archivos añadidos manualmente", "word_goal": "Meta de palabras",
                "stage": "Estado editorial", "timeline": "Cronología de la serie",
                "unused_removed": "Archivos y reglas sin uso retirados",
                "named_styles": "Estilos con nombre",
                "echoes": "Avisos de estilo", "quality_language": "Avisos de lengua",
                "whole_words": "No partir palabras en el PDF",
                "pdf_size": "Tamaño de PDF preferido",
                "pdf_headers": "Cabeceras en el PDF", "pdf_mirror": "Márgenes espejo en el PDF",
                "pdf_recto": "Capítulos en página impar en el PDF", "pdf_notes": "Notas en el PDF",
                "subtitle": "Subtítulo", "book_type": "Tipo", "franchise": "Franquicia",
                "rating": "Valoración (0-5)", "romaji_title": "Título romanizado",
                "author_native": "Autor en japonés", "illustrator_native": "Ilustrador en japonés",
                "relay": "Traducción intermedia", "epub_by": "Maquetación EPUB", "distributor": "Distribuye",
                "isbn": "ISBN", "asin": "ASIN", "source_url": "Enlace de la fuente",
                "revised": "Última corrección", "links": "Enlaces",
                "synopsis": "Página de sinopsis",
                "endnotes": "Notas al final del libro", "note_style": "Llamada de nota", "title_style": "Estilo de los títulos",
                "heading_font": "Letra de los títulos",
                "heading_font_file": "Archivo de fuente de títulos", "box_style": "Estilo de recuadros", "logo": "Logo",
                "template": "Plantilla de diseño",
                "title_image": "Ilustración de la página de título"}


def path(pdf):
    return sidefiles.path(pdf, ".lnepub.versiones.zip")


def load(pdf):
    """Versiones guardadas de este PDF, de la más antigua a la más nueva, y el .bak donde se apartó el archivo si
    estaba dañado (si no, None): así la versión siguiente no lo pisa. OSError si no se puede leer."""
    file_path = path(pdf)
    try:
        with zipfile.ZipFile(file_path) as z:
            versions = [json.loads(z.read(name)) for name in sorted(z.namelist())]
        if all(isinstance(v, dict) and isinstance(v.get("state"), dict) and "name" in v for v in versions):
            return versions, None
    except FileNotFoundError:
        return [], None
    except (zipfile.BadZipFile, zlib.error, ValueError, KeyError):
        pass
    backup = sidefiles.backup(file_path)
    os.replace(file_path, backup)
    return [], backup


def write(pdf, versions):
    """Escribe todas las versiones o ninguna, como _write_json; sin versiones, borra el archivo."""
    file_path = path(pdf)
    if not versions:
        file_path.unlink(missing_ok=True)
        return
    tmp = file_path.with_name(f"{file_path.name}.{os.getpid()}.tmp")  # propio: dos ventanas renombraban el mismo a medias
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for n, version in enumerate(versions):
                z.writestr(f"{n:04}.json", json.dumps(version, ensure_ascii=False))
        os.replace(tmp, file_path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def append(pdf, version):
    """Añade una versión al final del zip sin reescribir las de antes: con muchas, rehacerlo entero en cada EPUB
    generado tardaba más y más. Borrar y renombrar sí lo reescriben entero (write). Se añade sobre una
    copia y luego se cambia por el original: un corte a medias no deja el zip roto con todas las versiones dentro."""
    file_path = path(pdf)
    tmp = file_path.with_name(f"{file_path.name}.{os.getpid()}.tmp")  # propio: dos ventanas renombraban el mismo a medias
    try:
        if file_path.exists():
            shutil.copyfile(file_path, tmp)  # copia de bytes, sin recomprimir: sigue siendo rápido
        with zipfile.ZipFile(tmp, "a", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            names = set(z.namelist())
            n = len(names)
            while f"{n:04}.json" in names:  # nombres por orden: load las lee así
                n += 1
            z.writestr(f"{n:04}.json", json.dumps(version, ensure_ascii=False))
        os.replace(tmp, file_path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _shown(key, value):
    """Valor de un dato al comparar versiones, como lo entiende quien lo eligió en la ventana."""
    if key == "cover":
        kind, choice = value if isinstance(value, list) and len(value) == 2 else (None, None)
        names = {"page": lambda: f"página {choice + 1}", "image": lambda: "una ilustración",
                 "file": lambda: Path(str(choice)).name, "text": lambda: "con título"}
        return names[kind]() if kind in names else "la del PDF"
    if key == "separator_color":
        return str(value).upper() if str(value or "").strip() else "automático (del texto)"
    if isinstance(value, bool):
        return "sí" if value else "no"
    if isinstance(value, list):
        return str(len(value))
    return f"«{value}»" if str(value if value is not None else "").strip() else "(vacío)"


def _data_changes(old, new):
    """Líneas [(texto, tag)] de los datos del libro y las opciones que cambian de old a new."""
    lines = []
    for key, label in FIELD_LABELS.items():
        a, b = old.get(key), new.get(key)
        if a == b or (not a and not b):  # sin valor y vacío son lo mismo para quien lo lee
            continue
        if key in ("description", "separator_icon", "template"):  # texto largo, SVG o plantilla: no se leen enteros
            lines.append([(f"{label}: {'quitado' if not b else 'puesto' if not a else 'cambiado'}"
                           if key == "separator_icon" else f"{label}: cambiada", None)])
        else:
            lines.append([(f"{label}: ", None), (_shown(key, a), "old"), (" → ", None), (_shown(key, b), "new")])
    images = [sum(1 for e in s.get("edits", []) if e[:1] == ["image"]) for s in (old, new)]
    if images[0] != images[1]:
        lines.append([("Ilustraciones cambiadas por otra imagen: ", None), (str(images[0]), "old"), (" → ", None),
                      (str(images[1]), "new")])
    return lines


def _rows_of(state):
    """(tipo, título) de las filas de la lista, en su orden."""
    rows = state.get("rows", {})
    return [tuple(rows[k][:2]) for k in sorted(rows, key=int)]


def _row_changes(old, new):
    """Líneas [(texto, tag)] de las filas de la lista añadidas, quitadas, renombradas o con otro tipo."""
    a, b, lines = _rows_of(old), _rows_of(new), []
    ops = difflib.SequenceMatcher(None, [t for _, t in a], [t for _, t in b], autojunk=False).get_opcodes()
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            lines += [[(f"«{t}»: ", None), (ka, "old"), (" → ", None), (kb, "new")]
                      for (ka, t), (kb, _) in zip(a[i1:i2], b[j1:j2]) if ka != kb]
            continue
        pairs = list(zip(a[i1:i2], b[j1:j2])) if op == "replace" else []
        for (ka, ta), (kb, tb) in pairs:
            kind = [(f" ({ka} → {kb})", None)] if ka != kb else []
            lines.append([("«", None), (ta, "old"), ("» → «", None), (tb, "new"), ("»", None)] + kind)
        lines += [[("Ya no está: ", None), (f"«{t}» ({k})", "old")] for k, t in a[i1 + len(pairs):i2]]
        lines += [[("Nueva: ", None), (f"«{t}» ({k})", "new")] for k, t in b[j1 + len(pairs):j2]]
    return lines


def _plain_lines(blocks):
    """(página, texto) de los párrafos, títulos y separadores: lo que se compara del texto entre versiones."""
    return [(b.page, ("# " if b.kind == "heading" else "") + html.unescape(convert.TAGS.sub("", b.html)))
            for b in blocks if b.kind in ("p", "heading", "break")]


def word_diff(before, after):
    """Un párrafo con lo quitado ("old") y lo puesto ("new") palabra a palabra (en japonés, letra a letra: no lleva
    espacios), como el control de cambios de Word."""
    x, y = editor.WORDS.findall(before), editor.WORDS.findall(after)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(("".join(x[i1:i2]), None))
            continue
        if i2 > i1:
            out.append(("".join(x[i1:i2]), "old"))
        if j2 > j1:
            out.append(("".join(y[j1:j2]), "new"))
    return out


def _text_changes(old_blocks, new_blocks):
    """Líneas [(texto, tag)] de los COMPARE_LIMIT primeros párrafos que cambian, con su página, y cuántos más hay."""
    a, b, lines, more = _plain_lines(old_blocks), _plain_lines(new_blocks), [], 0
    ops = difflib.SequenceMatcher(None, [t for _, t in a], [t for _, t in b], autojunk=False).get_opcodes()
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            continue
        olds, news = a[i1:i2], b[j1:j2]
        count = max(len(olds), len(news))
        shown = min(count, COMPARE_LIMIT - len(lines))  # comparar palabra a palabra es lo caro: un libro, un minuto
        more += count - shown
        for n in range(shown):
            o, w = olds[n] if n < len(olds) else None, news[n] if n < len(news) else None
            lines.append([(f"pág. {(w or o)[0]} · ", "note")] + word_diff(o[1] if o else "", w[1] if w else ""))
    return lines, more


def compare(old, new, old_blocks=None, new_blocks=None):
    """Qué cambia de la revisión old a new, como [(texto, tag)] para un TextBox: "head" en los apartados, "old" y
    "new" en lo quitado y lo puesto. Sin los bloques de las dos (otro análisis), el texto no se compara."""
    parts = [("Datos del libro y opciones", _data_changes(old, new)), ("Lista", _row_changes(old, new))]
    if old_blocks is None or new_blocks is None:
        parts.append(("Texto", [[("No se compara el texto: la versión es de otro análisis del PDF.", "note")]]))
    else:
        lines, more = _text_changes(old_blocks, new_blocks)
        if more:
            lines.append([(f"… y {convert.counted(more, 'párrafo cambiado más', 'párrafos cambiados más')}", "note")])
        parts.append(("Texto", lines))
    out = []
    for title, lines in parts:
        if lines:
            out.append((f"{title}\n", "head"))
            for line in lines:
                out += line + [("\n", None)]
            out.append(("\n", None))
    return out or [("Sin cambios.", "note")]


def changes(prev, cur):
    """Resumen de una versión respecto a la anterior: «2 datos · 3 filas · 1 edición de texto»."""
    if prev is None:
        return "Primera versión"
    old, new = prev.get("edits", []), cur.get("edits", [])
    common = next((n for n, (x, y) in enumerate(zip(old, new)) if x != y), min(len(old), len(new)))
    counts = ((len(_data_changes(prev, cur)), "dato", "datos"), (len(_row_changes(prev, cur)), "fila", "filas"),
              (len(new) - common, "edición de texto", "ediciones de texto"))
    return " · ".join(convert.counted(n, one, many) for n, one, many in counts if n) or "Sin cambios"


def _date_text(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return str(iso)


def show(owner):
    """Versiones del libro, como los commits de git: guardar, comparar (con lo de ahora, o dos entre sí),
    restaurar, renombrar y borrar."""
    if not (owner.book and owner.pdf) or owner.raise_tool("versions_window"):
        return
    win, column = owner.dialog("Versiones")
    win.resize(*theme.DIALOG["l"])
    name = QLineEdit()
    name.setPlaceholderText("Nombre de la versión, p. ej. «Antes de corregir»")
    save_btn = qtk.button("Guardar versión", lambda: save(), "primary")
    column.addLayout(qtk.row(QLabel("Nombre:"), name, save_btn))
    body = QStackedWidget()
    column.addWidget(body, 1)
    panes = QSplitter(Qt.Orientation.Vertical)
    body.addWidget(panes)
    empty = QFrame(objectName="card")
    empty_col = QVBoxLayout(empty)
    empty_col.addStretch(1)
    empty_title = qtk.label("Aún no hay versiones guardadas", "title")
    empty_hint = qtk.label("«Guardar versión» guarda una copia de todo lo revisado hasta ahora; cada EPUB que generas "
                           "también se guarda automáticamente.", "muted")
    empty_hint.setWordWrap(True)
    empty_hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    empty_col.addWidget(empty_title, 0, Qt.AlignmentFlag.AlignHCenter)
    empty_col.addWidget(empty_hint)
    empty_col.addStretch(1)
    body.addWidget(empty)
    table = qtk.RowList(("name", "date", "changes"), {"name": "Versión", "date": "Fecha", "changes": "Cambios"},
                        {"date": 130, "changes": 300}, stretch="name")
    table.setSelectionMode(table.SelectionMode.ExtendedSelection)  # dos con Ctrl+clic: se comparan entre sí
    panes.addWidget(table)
    bottom = QWidget()
    lower = QVBoxLayout(bottom)
    lower.setContentsMargins(0, 6, 0, 0)
    heading = qtk.label("", "muted")
    heading.setWordWrap(True)
    lower.addWidget(heading)
    box = qtk.TextBox()
    box.setReadOnly(True)
    for tag, look in theme.diff_tags(owner.dark).items():
        box.tag_configure(tag, **look)
    lower.addWidget(box, 1)
    panes.addWidget(bottom)
    panes.setSizes([220, 400])
    qtk.lock(panes)  # las listas tienen su tamaño
    restore_btn = qtk.button("Restaurar", lambda: restore())
    rename_btn = qtk.button("Renombrar…", lambda: rename())
    delete_btn = qtk.button("Borrar", lambda: delete(), "warn")
    column.addLayout(qtk.row(restore_btn, rename_btn, delete_btn, 1, qtk.button("Cerrar", win.close)))
    state = {"versions": []}

    def fill(select=None):
        try:
            versions, backup = load(owner.pdf)
        except OSError as e:
            versions, backup = [], None
            messagebox.showerror("Versiones", f"No se pudo leer el archivo de versiones: {e.strerror or e}", parent=win)
        if backup:
            messagebox.showwarning("Versiones", f"El archivo de versiones estaba dañado. Se apartó como {backup.name} "
                                                "y se empieza uno nuevo.", parent=win)
        state["versions"] = versions
        body.setCurrentWidget(panes if versions else empty)
        table.delete(*table.get_children())
        for n in reversed(range(len(versions))):  # la más nueva arriba, como git log
            v = versions[n]
            table.insert("", "end", iid=str(n), values=(
                v["name"] + (" (automática)" if v.get("auto") else ""), _date_text(v.get("date")),
                changes(versions[n - 1]["state"] if n else None, v["state"])))
        win.setWindowTitle("Versiones")
        if versions:  # elegir la fila ya llama a pick: comparar dos veces eran segundos
            table.selection_set(str(len(versions) - 1 if select is None else min(select, len(versions) - 1)))
        else:
            pick()

    def chosen():
        return sorted(int(i) for i in table.selection())

    def pick():
        picked, versions = chosen(), state["versions"]
        restore_btn.setEnabled(len(picked) == 1)
        rename_btn.setEnabled(len(picked) == 1)
        delete_btn.setEnabled(bool(picked))
        for tag in ("old", "new", "note", "head"):
            box.tag_remove(tag, "1.0", "end")
        box.delete("1.0", "end")
        if not picked:
            heading.setText("Elige una versión para ver qué cambió desde entonces, o dos (Ctrl+clic) para "
                            "compararlas." if versions else
                            "Sin versiones todavía. «Guardar versión» guarda todo lo revisado hasta ahora; cada "
                            "EPUB que generas también se guarda como versión, automáticamente.")
            return
        old = versions[picked[0]]
        if len(picked) == 1:
            heading.setText(f"De «{old['name']}» a lo de ahora")
            segments = owner.compare(old["state"])
        else:
            new = versions[picked[-1]]
            heading.setText(f"De «{old['name']}» a «{new['name']}»")
            segments = owner.compare(old["state"], new["state"])
        box.insert("1.0", "".join(text for text, _ in segments))
        at = 0
        for text, tag in segments:
            if tag:
                box.tag_add(tag, f"1.0+{at}c", f"1.0+{at + len(text)}c")
            at += len(text)

    def save():
        if owner.add_version(name.text().strip() or f"Versión del {datetime.now():%d/%m/%Y %H:%M}"):
            owner.status.setText("Versión guardada")
        name.clear()
        fill()

    def change(edit):
        """Cambia las versiones elegidas con edit(versions, sus sitios) y las vuelve a escribir. Sobre el archivo de
        ahora: generar el EPUB o traducir añaden otra con esta ventana abierta, y la lista de antes la borraba."""
        try:
            versions, _ = load(owner.pdf)
            edit(versions, [versions.index(state["versions"][n]) for n in chosen()])
            write(owner.pdf, versions)
        except OSError as e:
            messagebox.showerror("Versiones", f"No se pudieron guardar las versiones: {e.strerror or e}", parent=win)
        except ValueError:  # la borró otra ventana, o el archivo se dañó y load lo apartó
            messagebox.showerror("Versiones", "Esa versión ya no está en el archivo.", parent=win)

    def rename(new_name=None):
        picked = chosen()
        if len(picked) != 1:
            return
        if new_name is None:
            new_name = qtk.ask_line(win, "Renombrar versión", "Nuevo nombre:", state["versions"][picked[0]]["name"])
        if new_name and new_name.strip():
            change(lambda versions, at: versions[at[0]].update(name=new_name.strip()))
            fill(picked[0])

    def recolor(dark):
        for tag, look in theme.diff_tags(dark).items():
            box.tag_configure(tag, **look)
        pick()

    win.recolor = recolor

    def delete():
        picked = chosen()
        names = ", ".join(f"«{state['versions'][n]['name']}»" for n in picked)
        if messagebox.askyesno("Borrar versiones", f"¿Borrar {names}? No se puede deshacer.", parent=win):
            change(lambda versions, at: [versions.pop(n) for n in sorted(at, reverse=True)])
            fill(picked[0] - 1 if picked[0] else 0)

    def restore():
        picked = chosen()
        if owner.restore_version(picked[0]):
            fill()

    table.selected.connect(pick)
    name.returnPressed.connect(save)
    fill()
    win.show()
    name.setFocus()
    win.parts = {"name": name, "save": save_btn, "table": table, "box": box, "heading": heading,
                 "restore": restore_btn, "rename": rename_btn, "delete": delete_btn, "fill": fill}
    owner.versions_window = win
