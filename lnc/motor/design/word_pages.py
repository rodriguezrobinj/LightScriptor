"""Las páginas de un Word tal como las imprime el Word del equipo: así se ven junto al resultado y se miden como un PDF.

Word abre una copia, oculto, sin macros y sin nada que venga de fuera del archivo. Si no está instalado o tarda, el modelo se
lee solo de sus estilos."""
import os
import re
import subprocess
import threading
import zipfile
from pathlib import Path

PAGES = 80
WAIT = 75  # segundos: con un Word grande o sin impresora, Word puede no acabar nunca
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
_OUTSIDE = re.compile(r'(<Relationship\b(?=[^>]*\bTargetMode="External")(?![^>]*/hyperlink")[^>]*?\bTarget=")[^"]*(")')
_FIELD = re.compile(r"(<w:instrText\b[^>]*>)([^<]*)(</w:instrText>)")
# los campos que no traen nada de fuera; los demás (DDE, INCLUDE…, LINK) se quedan con el texto que ya enseñan
_SAFE_FIELD = re.compile(r"\s*(?:(?:PAGE|NUMPAGES|SECTIONPAGES|STYLEREF|TOC|PAGEREF|REF|SEQ|TITLE|AUTHOR|HYPERLINK)\b.*|[^A-Za-z].*)?", re.I | re.S)


def has_word():
    if os.name != "nt":
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"))
        return True
    except OSError:
        return False


def _own_copy(path, target):
    """El Word sin plantillas, imágenes ni objetos enlazados fuera de él, ni campos que traigan datos. False si incluye
    otros documentos."""
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as copy:
        for info in source.infolist():
            data = source.read(info)
            if info.filename.endswith(".rels"):
                data = _OUTSIDE.sub(r"\1file:///C:/nada\2", data.decode("utf-8", "replace")).encode()
            elif info.filename.startswith("word/") and info.filename.endswith(".xml"):
                if b"altChunk" in data:
                    return False
                if b"instrText" in data:
                    data = _FIELD.sub(lambda m: m[0] if _SAFE_FIELD.fullmatch(m[2]) else m[1] + m[3],
                                      data.decode("utf-8", "replace")).encode()
            copy.writestr(info, data)
    return True


def print_word(path, folder, wait=WAIT):
    """El PDF de las primeras páginas de un Word, dentro de folder, o None."""
    if not has_word():
        return None
    copy, target = Path(folder) / "modelo.docx", Path(folder) / (Path(path).stem + ".pdf")
    try:
        if not _own_copy(path, copy):
            return None
    except (OSError, zipfile.BadZipFile):
        return None
    shell = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", SCRIPT],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True,
                             creationflags=subprocess.CREATE_NO_WINDOW,
                             env=os.environ | {"LNC_DOCX": str(copy), "LNC_PDF": str(target), "LNC_PAGES": str(PAGES)})
    word = []  # el número del Word que se abrió: solo ese se puede cerrar a la fuerza

    def listen():
        for line in shell.stdout:
            if found := re.fullmatch(r"PID (\d+)\s*", line):
                word.append(found[1])
    ear = threading.Thread(target=listen, daemon=True)
    ear.start()
    try:
        done = shell.wait(wait) == 0
    except subprocess.TimeoutExpired:
        done = False
        shell.kill()
        for number in word:
            subprocess.run(["taskkill", "/F", "/PID", number], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    ear.join(5)
    return target if done and target.exists() else None
