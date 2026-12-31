"""Reglas de arquitectura de lnc/: qué área puede importar a cuál y que los mixins no lean atributos que nadie crea.
Las reglas son las de CLAUDE.md; sin esta prueba se rompían en silencio (el editor llegó a importar de app)."""
import ast
import inspect
import sys
import textwrap
from pathlib import Path

import lnc

TMP = None

PACKAGE = Path(lnc.__file__).parent

# Área -> áreas de lnc que puede importar (además de sí misma y de lnc a secas, por lnc.ROOT)
ALLOWED = {
    "util": set(),
    "motor": {"util"},  # sin interfaz: corre en el proceso de trabajo
    "sesion": {"util", "motor"},  # el libro abierto sin interfaz: nunca importa Qt
    "qt": {"util"},
    "editor": {"util", "qt", "motor", "ventana", "sesion"},
    "ventana": {"util", "qt", "motor", "editor", "sesion"},
}
# Excepciones a sabiendas: (módulo que importa, módulo importado) -> por qué
EXCEPTIONS = {
    ("lnc.qt.qtk.application", "lnc.editor.webview"): "Chromium se prepara antes de crear la QApplication",
}
# Un archivo de lnc/ no pasa de MAX_LINES. Los que ya pasaban, con su tope: solo puede bajar, y al partirlos se quitan
MAX_LINES = 900
BIG_FILES = {
    "editor/editor/document.py": 1019,
    "editor/editor/sheet_tables.py": 966,
    "editor/texteditor/reviews.py": 936,
    "editor/texteditor/separators.py": 1025,
    "editor/texteditor/tables.py": 994,
    "editor/texteditor/window.py": 996,
    "motor/convert/markup.py": 1054,
    "ventana/app/quality.py": 979,
}


def _modules():
    """{nombre del módulo: ruta} de todo lnc/."""
    found = {}
    for path in PACKAGE.rglob("*.py"):
        parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
        found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


def _imports(name, path, modules):
    """Los módulos de lnc que importa name, también los de dentro de funciones."""
    package = name if path.name == "__init__.py" else name.rsplit(".", 1)[0]
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = ".".join(package.split(".")[:len(package.split(".")) - node.level + 1] + ([base] if base else []))
            targets = [f"{base}.{a.name}" if f"{base}.{a.name}" in modules else base for a in node.names]
        elif isinstance(node, ast.Import):
            targets = [a.name for a in node.names]
        else:
            continue
        for target in targets:
            yield target


def test_pillow_imagemath_is_not_used():
    """CVE-2026-137940: ImageMath está excluido del ejecutable y no se debe usar al ejecutar desde Python."""
    excluded = {"PIL.ImageMath", "PIL._imagingmath"}
    for name, path in _modules().items():
        for target in _imports(name, path, excluded):
            assert target not in excluded, f"{name} importa {target}"
    # La excepción de la auditoría vale solo para ese fallo y mientras no haya versión corregida
    sys.path.insert(0, str(PACKAGE.parent / "installer"))
    import auditar
    for names, fixes, passes in ((["CVE-2026-137940"], [], True), (["CVE-2026-137940"], ["13.0.1"], False), (["CVE-2027-1"], [], False)):
        found = {"id": "GHSA-x", "aliases": names, "fix_versions": fixes}
        said, bad = auditar.judge({"dependencies": [{"name": "pillow", "version": "13.0.0", "vulns": [found]}]})
        assert bool(said) == passes and bool(bad) != passes, (names, fixes, said, bad)


def test_each_area_imports_only_the_areas_below_it():
    """motor y util no tocan la interfaz; qt no conoce la ventana ni el editor; fuera de la ventana nadie importa app
    (el editor llega al libro y a la ventana por self.app). Una excepción nueva se anota en EXCEPTIONS con su motivo."""
    modules = _modules()
    wrong = []
    for name, path in sorted(modules.items()):
        area = name.split(".")[1] if "." in name else ""
        for target in _imports(name, path, modules):
            if (name, target) in EXCEPTIONS:
                continue
            if area in ("util", "motor", "sesion") and target.split(".")[0] in ("PySide6", "shiboken6"):
                wrong.append(f"{name} importa {target}: {area} no tiene interfaz")
            if not target.startswith("lnc.") or not area:
                continue
            other = target.split(".")[1]
            if other != area and other not in ALLOWED[area]:
                wrong.append(f"{name} importa {target}")
            if target.startswith("lnc.ventana.app") and not name.startswith("lnc.ventana.app"):
                wrong.append(f"{name} importa {target}: solo la ventana principal importa app")
    assert not wrong, "\n".join(wrong)


def test_files_do_not_grow_past_their_limit():
    """Los módulos enormes de antes de lnc/ volvían a formarse línea a línea, sin que ningún cambio pareciera culpable."""
    sizes = {path.relative_to(PACKAGE).as_posix(): path.read_bytes().count(b"\n") for path in PACKAGE.rglob("*.py")}
    wrong = [f"{name}: {lines} líneas, máximo {BIG_FILES.get(name, MAX_LINES)}. Lleva lo nuevo a otro submódulo"
             for name, lines in sorted(sizes.items()) if lines > BIG_FILES.get(name, MAX_LINES)]
    wrong += [f"{name} ya no pasa de {MAX_LINES}: quítalo de BIG_FILES"
              for name in BIG_FILES if sizes.get(name, 0) <= MAX_LINES]
    assert not wrong, "\n".join(wrong)


def _missing_attributes(cls, created=()):
    """Atributos que los métodos de cls (y de sus mixins de lnc) leen de self y que ni la clase, ni Qt, ni ninguna
    asignación self.x = … crean: un AttributeError esperando a que alguien pulse ese botón."""
    defined, used = set(dir(cls)) | set(created), {}
    for klass in cls.__mro__:
        if not klass.__module__.startswith("lnc."):
            continue
        for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(klass)))):
            if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Attribute):
                node = ast.Attribute(node.target.value, node.target.attr, ast.Load())  # self.x += 1 primero lo lee
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
                if isinstance(node.ctx, ast.Load):
                    used.setdefault(node.attr, f"{klass.__module__}.{klass.__name__}")
                else:
                    defined.add(node.attr)
            elif (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "setattr" and len(node.args) > 1
                  and getattr(node.args[0], "id", "") == "self" and isinstance(node.args[1], ast.Constant)):
                defined.add(node.args[1].value)
    return {f"{attr} ({where})" for attr, where in used.items() if attr not in defined}


def test_mixins_only_read_attributes_that_exist():
    """App, TextEditor y Sheet se arman con mixins que comparten estado por self: renombrar un atributo en uno
    dejaba a otro leyendo el viejo, y el fallo solo salía al usar esa función."""
    from lnc.editor import editor, texteditor
    from lnc.sesion.fields import FIELD_DEFAULTS
    from lnc.ventana import app
    more = {f"{name}_var" for name in FIELD_DEFAULTS}  # los crea un setattr en App.__init__
    for cls, created in ((app.App, more), (texteditor.TextEditor, ()), (editor.Sheet, ())):
        missing = _missing_attributes(cls, created)
        assert not missing, f"{cls.__name__}: " + ", ".join(sorted(missing))
