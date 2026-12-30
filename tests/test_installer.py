"""El instalador de verdad (Inno Setup) sobre una carpeta de prueba, con un programa de juguete: una actualización que no arranca o que se
corta a medias deja la versión que ya funcionaba. Nunca toca la instalación de la persona: /DPrueba quita registro y accesos directos."""
import os
import shutil
import subprocess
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
