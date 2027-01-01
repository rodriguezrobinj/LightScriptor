"""El instalador de verdad (Inno Setup) sobre una carpeta de prueba, con un programa de juguete: una actualización que no arranca o que se
corta a medias deja la versión que ya funcionaba. Nunca toca la instalación de la persona: /DPrueba quita registro y accesos directos."""
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from lnc import ROOT

TMP = None
ISCC = Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe"
CSC = Path(os.environ.get("WINDIR", "")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
TOY = """class P { static int Main(string[] a) {
  string here = System.AppDomain.CurrentDomain.BaseDirectory;
  System.IO.File.AppendAllText(here + "llamadas.txt", "%s " + string.Join(" ", a) + "\\n");
  return a.Length > 0 && a[0] == "--comprobar" ? %d : 0; } }"""


def make(folder, version, code):
    """Compila la versión version, cuyo --comprobar contesta code. Devuelve su instalador."""
    dist = folder / f"dist-{version}"
    (dist / "_internal").mkdir(parents=True)
    (dist / "_internal" / "version.txt").write_text(version, encoding="utf-8")
    source = folder / f"{version}.cs"
    source.write_text(TOY % (version, code), encoding="utf-8")
    subprocess.run([CSC, "/nologo", f"/out:{dist / 'LightScriptor.exe'}", str(source)], check=True, capture_output=True)
    done = subprocess.run([ISCC, "/Qp", "/DPrueba", f"/DDistDir={dist}", f"/DOutputName=v{version}", f"/O{folder}",
                           str(Path(ROOT) / "installer" / "setup.iss")], capture_output=True, text=True, errors="replace")
    assert done.returncode == 0, done.stdout + done.stderr
    return folder / f"v{version}.exe"


def test_failed_update_keeps_the_version_that_worked():
    if not ISCC.is_file() or not CSC.is_file():
        print("  (sin Inno Setup o .NET: no se comprueba el instalador)")
        return
    folder = TMP / "instalador"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    app = folder / "app"
    versions = {"1": 0, "2": 0, "3": 1, "4": 0}
    with ThreadPoolExecutor(3) as pool:
        setups = dict(zip(versions, pool.map(lambda v: make(folder, v, versions[v]), versions)))

    def run(version):
        done = subprocess.run([setups[version], "/VERYSILENT", "/SUPPRESSMSGBOXES", "/CURRENTUSER", "/RELAUNCH=1", f"/DIR={app}",
                               f"/LOG={folder / f'{version}.log'}"], timeout=100).returncode
        calls = app / "llamadas.txt"
        end = time.monotonic() + 8  # se abre sin esperarla: puede escribir cuando el instalador ya acabó
        while time.monotonic() < end and not (calls.is_file() and calls.read_text(encoding="utf-8").strip()[-9:] not in ("comprobar", "")):
            time.sleep(0.05)
        said = calls.read_text(encoding="utf-8").splitlines() if calls.is_file() else []
        calls.unlink(missing_ok=True)
        return done, (app / "_internal" / "version.txt").read_text(encoding="utf-8"), [line.strip() for line in said]
    assert run("1") == (0, "1", ["1"]), "la primera vez no hay nada que comprobar: instala y abre"
    assert run("2") == (0, "2", ["2 --comprobar", "2"])
    got = run("3")
    assert got == (0, "2", ["3 --comprobar", "2 --actualizacion-fallida"]), f"{got}: no arrancaba: tenía que volver la 2"
    # A medias: no se puede escribir uno de sus archivos, después de haber copiado los demás
    (app / "LICENSE").unlink()
    (app / "LICENSE").mkdir()
    code, version, said = run("4")
    assert code and version == "2" and said == ["2 --actualizacion-fallida"], (code, version, said)
    (app / "LICENSE").rmdir()
    # Un corte de luz: la buena quedó apartada y lo demás, a medias
    (app / "anterior").mkdir()
    (app / "_internal").rename(app / "anterior" / "_internal")
    (app / "LightScriptor.exe").rename(app / "anterior" / "LightScriptor.exe")
    assert run("3")[1] == "2" and not (app / "anterior").exists()
    # Con sus archivos en uso no se toca nada
    with open(app / "_internal" / "version.txt", encoding="utf-8"):
        assert run("4")[0] and (app / "LightScriptor.exe").is_file()
    assert run("4")[:2] == (0, "4")
    subprocess.run([app / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES"], timeout=100, check=True)
    end = time.monotonic() + 10  # se borra a sí mismo cuando ya ha contestado
    while time.monotonic() < end and app.exists():
        time.sleep(0.05)
    assert not app.exists(), f"desinstalar deja archivos: {[p.name for p in app.rglob('*')]}"


def test_package_without_a_required_notice_is_rejected():
    """Los avisos de licencia van dentro del paquete: si falta uno, entra algo sin inventariar o vuelve lo que tiene el fallo de Pillow
    (CVE-2026-137940), no se puede compilar ni publicar. gather falla además si una dependencia nueva deja de traer su licencia."""
    sys.path.insert(0, str(Path(ROOT) / "installer"))
    import licencias
    notices = licencias.gather(TMP / "licencias")
    sizes = {licencias.FOLDER + p.name: p.stat().st_size for p in notices.iterdir()}
    sizes |= {f"_internal/{folder}/{p.name}": p.stat().st_size for folder in ("fonts", "dict", "tessdata") for p in (Path(ROOT) / folder).iterdir()}
    sizes |= dict.fromkeys(("LightScriptor.exe", "LICENSE", "unins000.exe", "_internal/python314.dll", "_internal/PySide6/Qt6Core.dll",
                            "_internal/PySide6/Qt6WebEngineCore.dll", "_internal/PySide6/opengl32sw.dll", "_internal/pymupdf/mupdfcpp64.dll",
                            "_internal/PIL/_imaging.pyd"), 1)
    modules = {name for part in licencias.INVENTORY["components"] for name in part["modules"]} | {"json.decoder"}
    assert licencias.problems(sizes, modules) == []
    page = (notices / "index.html").read_text(encoding="utf-8")
    assert "11.2.2 con LLVM 3.6.2" in page and "BSD-2-Clause" in page
    assert "University of Illinois" in (notices / "llvm.txt").read_text(encoding="utf-8")
    assert "Kevin B. Hendricks" in (notices / "kindleunpack.txt").read_text(encoding="utf-8")
    assert licencias.verified_versions(sizes, lambda name: b"otra DLL")
    required = {n for part in licencias.INVENTORY["components"] for n in part["notices"]}
    assert len(required) > 25 and all(f'href="{n}"' in page for n in required)
    for notice in required | {"index.html"}:
        path = "_internal/" + notice[3:] if notice.startswith("../") else licencias.FOLDER + notice
        for broken in ({k: v for k, v in sizes.items() if k != path}, sizes | {path: 0}):
            assert any(path in problem for problem in licencias.problems(broken, modules)), f"falta {path} y no se nota"
    assert licencias.problems(sizes | {"_internal/PySide6x/nueva.dll": 1}, modules) == ["archivo sin inventariar: _internal/PySide6x/nueva.dll"]
    assert licencias.problems(sizes, modules | {"numpy.linalg"}) == ["módulo sin inventariar: numpy"]
    assert licencias.problems(sizes, modules | {"PIL.ImageMath"}) and licencias.problems(
        sizes | {"_internal/PIL/_imagingmath.cp314-win_amd64.pyd": 1}, modules)
