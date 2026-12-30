"""Las páginas de un Word tal como las imprime el Word del equipo: así se ven junto al resultado y se miden como un PDF.

Word abre una copia, oculto, sin macros y sin nada que venga de fuera del archivo. Si no está instalado o tarda, el modelo se
lee solo de sus estilos."""
import contextlib
import os
import re
import subprocess
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from xml.dom import minidom
from xml.sax.saxutils import quoteattr

from lnc.motor.convert.docx_styles import REL_NS, STRICT_NS, W

PAGES = 80
WAIT = 75  # segundos: con un Word grande o sin impresora, Word puede no acabar nunca
OPENED = 500_000_000  # lo que puede ocupar descomprimido: más es un archivo trampa
SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$others = @(Get-Process WINWORD -ErrorAction SilentlyContinue | ForEach-Object Id)
$word = New-Object -ComObject Word.Application
$own = Get-Process WINWORD | Where-Object { $_.Id -notin $others } | Select-Object -First 1
[Console]::Out.WriteLine("PID $($own.Id)"); [Console]::Out.Flush()
try {
  $word.DisplayAlerts = 0; $word.AutomationSecurity = 3
  $doc = $word.Documents.Open($env:LNC_DOCX, $false, $true, $false, 'x')
  $last = [Math]::Min([int]$env:LNC_PAGES, $doc.ComputeStatistics(2))
  $doc.ExportAsFixedFormat($env:LNC_PDF, 17, $false, 0, 3, 1, $last)
} finally { $word.Quit([ref]0) }
"""
# los campos que no traen nada de fuera; de los demás (DDE, INCLUDE…, LINK) queda el texto que ya enseñan
_SAFE_FIELD = re.compile(r"\s*(?:(?:=|(?:PAGE|NUMPAGES|SECTIONPAGES|STYLEREF|TOC|PAGEREF|REF|SEQ|TITLE|AUTHOR|HYPERLINK|IF)\b).*)?", re.I | re.S)


def has_word():
    if os.name != "nt":
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"))
        return True
    except OSError:
        return False


def _own_relations(data):
    """Un .rels sin nada de fuera del archivo, salvo sus enlaces, que solo se abren al pulsarlos."""
    rows = ""
    for el in ET.fromstring(data):
        row = dict(el.attrib)
        if row.get("TargetMode", "").lower() == "external" and not row.get("Type", "").endswith("/hyperlink"):
            row["Target"] = "file:///C:/nada"
        rows += "<Relationship " + " ".join(f"{key}={quoteattr(value)}" for key, value in row.items()) + "/>"
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{REL_NS}">{rows}</Relationships>'.encode()


def _pieces(box, w):
    """Lo que llevan los trozos de texto de un párrafo, en orden; lo insertado con control de cambios es uno más."""
    for child in box:
        if child.tag == w + "ins":
            yield from _pieces(child, w)
        else:
            yield from (el for el in child if el.tag != w + "rPr") if child.tag == w + "r" else (child,)


def _outside(root):
    """Lo que sobra de un XML para que Word no traiga nada de fuera: campos, trozos de ellos y documentos incluidos.

    Word parte una orden en trozos, y también lee como orden el texto corriente que haya antes de su resultado. Solo se juntan los
    trozos que van seguidos en un mismo párrafo: de los que lleva otro elemento (mc:Choice), Word puede saltarse alguno. Lo borrado
    con control de cambios (w:del) se lo salta siempre, y un campo borrado entero se lee por su cuenta."""
    w = f"{{{STRICT_NS}}}" if root.tag.startswith(f"{{{STRICT_NS}}}") else W
    marks, stack = {}, []  # el principio de cada campo: sus tres marcas, que pueden ir en párrafos distintos
    for el in root.iter(w + "fldChar"):
        kind = el.get(w + "fldCharType")
        if kind == "begin":
            stack.append(marks.setdefault(el, []))
        if stack:
            stack[-1].append(el)
            if kind == "end":
                stack.pop()
    fields, joined = [], set()  # [orden, ¿se está leyendo?, lo que lleva hasta su resultado, sus marcas]
    for box in root.iter():
        if box.tag in (w + "r", w + "ins"):  # se lee con el párrafo que lo lleva
            continue
        stack, own = [], (w + "delInstrText",) if box.tag == w + "del" else (w + "instrText", w + "t")
        for el in _pieces(box, w):
            kind = el.get(w + "fldCharType") if el.tag == w + "fldChar" else ""
            reading = [field for field in stack if field[1]]
            for field in reading:
                field[2].append(el)
            if kind == "begin":
                if reading and reading[-1] is stack[-1]:
                    stack[-1][0] += "\0"  # depende de lo que dé el de dentro
                stack.append(["", True, [], marks[el]])
                fields.append(stack[-1])
            elif kind and stack:
                stack[-1][1] = False
                if kind == "end":
                    stack.pop()
            elif reading and el.tag in own and not len(el):  # lo que dio el de dentro también va como orden
                joined.add(el)
                if stack[-1][1]:
                    stack[-1][0] += el.text or ""
            elif reading and stack[-1][1] and any(
                    ((part.tail or "") if el.tag == w + "del" and part.tag == w + "delInstrText" else (part.text or "") + (part.tail or "")).strip()
                    for part in el.iter()):
                stack[-1][0] = "\0" + stack[-1][0]  # no se sabe si Word lo lee
        for field in stack:  # sigue en otro sitio
            field[0] += "\0" * field[1]
    safe = lambda text: _SAFE_FIELD.fullmatch(text or "") is not None
    out = {el for code, _, inside, ends in fields if not safe(code) for el in inside + ends}
    for el in root.iter():
        name = el.tag.rpartition("}")[2]
        if (name == "altChunk" or name == "fldChar" and el.tag != w + name
                or name in ("instrText", "delInstrText") and el not in joined and (len(el) or not safe(el.text))
                or name == "fldSimple" and not all(safe(v) for k, v in el.items() if k.endswith("}instr"))):
            out.add(el)
    return out


def _own_part(name, data):
    """Una parte del Word sin lo que trae datos de fuera, se llame como se llame. Se cambia con minidom: ElementTree cambia los prefijos
    y Word lo da por dañado."""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError, LookupError):
        if name.endswith(".xml") or b"<?xml" in data[:200].replace(b"\0", b""):
            raise
        return data  # una imagen, una letra
    while out := _outside(root):  # al quitar uno puede quedar otro a la vista
        page = minidom.parseString(data)
        for el, node in list(zip(root.iter(), page.getElementsByTagName("*"), strict=True)):
            if el in out:
                while el.tag.endswith("}fldSimple") and node.firstChild:
                    node.parentNode.insertBefore(node.firstChild, node)
                node.parentNode.removeChild(node)
        data = page.toxml("UTF-8", standalone=True)
        root = ET.fromstring(data)
    return data


def _own_copy(path, target):
    """El Word sin plantillas, imágenes ni objetos enlazados fuera de él, ni campos que traigan datos. False si es un archivo trampa."""
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as copy:
        if sum(info.file_size for info in source.infolist()) > OPENED:
            return False
        for info in source.infolist():
            data, name = source.read(info), info.filename.lower()
            data = _own_relations(data) if name.endswith(".rels") else _own_part(name, data)
            copy.writestr(info, data)
    return True


def _note(worker):
    return Path(tempfile.gettempdir()) / f"lnepub-word-{worker}.pid"


def close_word(worker):
    """Cierra el Word que abrió ese proceso de trabajo, si sigue abierto: lo lanza Windows, y al cancelar no muere con él."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        note = _note(worker)
        number = note.read_text()
        note.unlink()
        # con su nombre: el número ya puede ser de otro programa
        subprocess.run(["taskkill", "/F", "/FI", f"PID eq {number}", "/FI", "IMAGENAME eq WINWORD.EXE"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def print_word(path, folder, wait=WAIT, pages=PAGES):
    """El PDF de las primeras pages páginas de un Word, dentro de folder, o None."""
    if not has_word():
        return None
    copy, target = Path(folder) / "modelo.docx", Path(folder) / (Path(path).stem + ".pdf")
    try:
        if not _own_copy(path, copy):
            return None
    except (OSError, zipfile.BadZipFile, ET.ParseError, ValueError, LookupError):
        return None
    shell = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", SCRIPT],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True,
                             creationflags=subprocess.CREATE_NO_WINDOW,
                             env=os.environ | {"LNC_DOCX": str(copy), "LNC_PDF": str(target), "LNC_PAGES": str(pages)})

    def listen():
        for line in shell.stdout:
            if found := re.fullmatch(r"PID (\d+)\s*", line):  # solo ese Word se puede cerrar a la fuerza
                _note(os.getpid()).write_text(found[1])
    ear = threading.Thread(target=listen, daemon=True)
    ear.start()
    try:
        done = shell.wait(wait) == 0
    except subprocess.TimeoutExpired:
        done = False
        shell.kill()
        close_word(os.getpid())
    ear.join(5)
    _note(os.getpid()).unlink(missing_ok=True)
    return target if done and target.exists() else None
