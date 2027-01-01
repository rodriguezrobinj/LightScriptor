"""Los avisos de licencia de lo que se reparte: los reúne al compilar y comprueba que cada paquete los lleva.

    python installer/licencias.py comprobar <carpeta o zip> [...]

El inventario es licencias/componentes.json. Cada archivo y cada módulo del paquete tiene que ser de un componente, y cada componente
presente tiene que llevar sus avisos: si falta uno, sobra un archivo sin dueño o entra algo prohibido, LightScriptor.spec y release.yml
se paran. Es una comprobación técnica, no una revisión legal."""
import hashlib
import html
import importlib.metadata
import json
import shutil
import sys
import tempfile
import zipfile
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "licencias"
INVENTORY = json.loads((STATIC / "componentes.json").read_text(encoding="utf-8"))
FOLDER = "_internal/licencias/"
INDEX = FOLDER + "index.html"
# CVE-2026-137940 (Pillow): lo que tiene el fallo no entra en el paquete. Quitar al subir a un Pillow corregido
BANNED = ("PIL.ImageMath", "PIL._imagingmath", "_imagingmath")
RIGHTS = ("Tener un archivo no da derecho a traducirlo ni a publicarlo. Antes de compartir un libro, comprueba que tienes permiso para el "
          "texto, la traducción, las ilustraciones y las letras que hayas importado. Las que trae LightScriptor sí se pueden incluir.")


def version_of(part):
    """La versión de un componente: la del paquete de Python que lo trae, o la que dice el inventario."""
    name = part["version"]
    if name == "python":
        return ".".join(map(str, sys.version_info[:3]))
    if name == "app":
        sys.path.insert(0, str(ROOT))
        from lnc.util import updater
        return updater.APP_VERSION
    if "{" in name:
        inner = name[name.index("{") + 1:name.index("}")]
        return name.replace("{" + inner + "}", importlib.metadata.version(inner))
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return name


def distribution_text(name, wanted):
    """Los avisos wanted que un paquete de Python trae en su .dist-info, uno detrás de otro."""
    files = importlib.metadata.files(name) or []
    out = []
    for want in wanted:
        found = next((f for f in files if f.name == want and ".dist-info" in str(f) and "_vendor" not in str(f)), None)
        if found is None:
            raise SystemExit(f"licencias: {name} ya no trae {want}. Revisa licencias/componentes.json")
        out.append(f"{'=' * 78}\n{name} {importlib.metadata.version(name)}: {want}\n{'=' * 78}\n\n"
                   + found.locate().read_text(encoding="utf-8", errors="replace"))
    return "\n\n".join(out)


def page(parts):
    """La página que abre Ayuda → «Licencias y código fuente»."""
    rows = []
    for part, version in parts:
        source = part["source"].format(version=version, nodots=version.replace(".", ""))
        if part["id"] == "lightscriptor" and "dev" not in version:
            source += f"/tree/v{version}"  # el código exacto de esta versión, con LightScriptor.spec, installer/ y requirements.txt
        notices = "<br>".join(f'<a href="{n}">{html.escape(n.rsplit("/", 1)[-1])}</a>' for n in part["notices"]) or "—"
        extra = "".join(f"<p>{label}{html.escape(part[key])}</p>" for key, label in (("note", ""), ("review", "<b>Por revisar:</b> "))
                        if key in part)
        rows.append(f'<tr><td><b>{html.escape(part["name"])}</b>{extra}</td><td>{html.escape(version)}</td>'
                    f'<td>{html.escape(part["license"])}</td><td>{notices}</td><td><a href="{source}">Código</a></td></tr>')
    demand = "".join(f'<li><a href="{url}">{html.escape(name)}</a>: {html.escape(lic)}</li>' for name, lic, url in INVENTORY["on_demand"])
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><title>Licencias y código fuente de LightScriptor</title>
<style>:root{{color-scheme:light dark}}body{{font:15px/1.5 "Segoe UI",sans-serif;max-width:70rem;margin:2rem auto;padding:0 1rem}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #8886;padding:.5rem;text-align:left;vertical-align:top}}
td p{{margin:.4rem 0 0;font-size:.9em}}</style></head><body>
<h1>Licencias y código fuente</h1>
<p>LightScriptor es software libre con licencia GNU AGPL v3. Esta es la lista de lo que lleva dentro, con sus avisos y dónde está el código
de cada parte. Para compilarlo igual: <code>requirements.txt</code>, <code>LightScriptor.spec</code> e <code>installer/</code>, en el código
de LightScriptor.</p>
<table><tr><th>Componente</th><th>Versión</th><th>Licencia</th><th>Avisos</th><th>Fuente</th></tr>
{chr(10).join(rows)}</table>
<h2>No vienen en el paquete</h2><p>Se descargan de su sitio si los pides:</p><ul>{demand}</ul>
<h2>Los libros que haces</h2><p>{RIGHTS}</p>
<p>Lo marcado «Por revisar» espera a una persona especialista en licencias. Esta página es un inventario técnico, no un dictamen legal.</p>
</body></html>
"""


def gather(target):
    """Deja en target todos los avisos y su página. Falla si un paquete ya no trae el suyo. Devuelve target."""
    target = Path(target)
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(STATIC, target)
    parts = [(part, version_of(part)) for part in INVENTORY["components"]]
    for part, _ in parts:
        for name, wanted in part.get("texts", {}).items():
            (target / name).write_text(distribution_text(part["version"], wanted), encoding="utf-8")
    shutil.copyfile(ROOT / "LICENSE", target / "AGPL-3.0.txt")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", target / "python.txt")
    (target / "index.html").write_text(page(parts), encoding="utf-8")
    return target


def belongs_to(name, part):
    return any(fnmatch(name.lower(), pattern.lower()) for pattern in part["files"])


def problems(sizes, modules):
    """Lo que está mal en un paquete. sizes: {ruta con «/»: bytes}; modules: los módulos de Python que lleva el .exe."""
    out, present = [], []
    owned = set()
    for part in INVENTORY["components"]:
        mine = {name for name in sizes.keys() - owned if belongs_to(name, part)}
        owned |= mine
        if mine or any(name.split(".")[0] in part["modules"] for name in modules):
            present.append(part)
    for part in present:
        for notice in part["notices"]:
            path = "_internal/" + notice[3:] if notice.startswith("../") else FOLDER + notice
            if not sizes.get(path):
                out.append(f"falta el aviso de {part['name']}: {path}")
    if not sizes.get(INDEX):
        out.append(f"falta la lista de licencias: {INDEX}")
    out += [f"archivo sin inventariar: {name}" for name in sorted(sizes.keys() - owned)]
    known = {name for part in INVENTORY["components"] for name in part["modules"]} | set(sys.stdlib_module_names)
    out += [f"módulo sin inventariar: {name}" for name in sorted({name.split(".")[0] for name in modules} - known)]
    out += [f"no debe repartirse (CVE-2026-137940): {name}" for name in sorted([*sizes, *modules])
            if name in BANNED or name.rsplit("/", 1)[-1].split(".")[0] in BANNED]
    return out


def modules_of(exe):
    """Los módulos de Python de un .exe de PyInstaller."""
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(exe))
    return {module for name in archive.toc if name.endswith(".pyz") for module in archive.open_embedded_archive(name).toc}


def verified_versions(sizes, read):
    """Los binarios cuya versión se identificó a mano necesitan otra revisión cuando cambian."""
    out = []
    for part in INVENTORY["components"]:
        if "sha256" in part:
            for name in sizes:
                if belongs_to(name, part) and hashlib.sha256(read(name)).hexdigest() != part["sha256"]:
                    out.append(f"cambió {name}: revisa la versión y los avisos de {part['name']}")
    return out


def check(path):
    """Los problemas de una carpeta (la compilada, o una instalación) o de un zip portable."""
    path = Path(path)
    if path.is_dir():
        sizes = {p.relative_to(path).as_posix(): p.stat().st_size for p in path.rglob("*") if p.is_file()}
        return problems(sizes, modules_of(path / "LightScriptor.exe")) + verified_versions(sizes, lambda name: (path / name).read_bytes())
    with zipfile.ZipFile(path) as z, tempfile.TemporaryDirectory(prefix="lnepub-licencias-") as tmp:
        sizes = {i.filename.partition("/")[2]: i.file_size for i in z.infolist() if not i.is_dir()}
        return problems(sizes, modules_of(z.extract("LightScriptor/LightScriptor.exe", tmp))) + verified_versions(
            sizes, lambda name: z.read(f"LightScriptor/{name}"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 3 or sys.argv[1] != "comprobar":
        sys.exit(__doc__)
    bad = [f"{path}: {problem}" for path in sys.argv[2:] for problem in check(path)]
    print("\n".join(bad) or f"Licencias completas en {len(sys.argv) - 2} paquetes: {len(INVENTORY['components'])} componentes.")
    sys.exit(bool(bad))
