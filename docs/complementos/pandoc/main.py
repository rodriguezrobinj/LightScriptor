"""Complemento de ejemplo «export»: pasa el Word que recibe a ODT o FB2 con el Pandoc instalado en el equipo."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def find():
    """pandoc.exe: el de PANDOC, el del PATH o el de los sitios donde lo deja su instalador."""
    usual = [Path(os.environ.get(root, "")) / "Pandoc" / "pandoc.exe" for root in ("LOCALAPPDATA", "PROGRAMFILES")]
    return os.environ.get("PANDOC") or shutil.which("pandoc") or next((str(p) for p in usual if p.is_file()), None)


def run(*args):
    done = subprocess.run([find(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return done.returncode, done.stdout, done.stderr.strip()


def answer(request):
    if not find():
        return {"error": "Pandoc no está instalado en este equipo. Instálalo con «winget install JohnMacFarlane.Pandoc»."}
    if request.get("probe"):
        return {"message": run("--version")[1].splitlines()[0]}
    # --sandbox: Pandoc no lee más archivos que el que recibe
    code, _, said = run("--sandbox", "-f", "docx", "-t", {".odt": "odt", ".fb2": "fb2"}[request["ext"]],
                        "-o", request["out"], request["source"])
    if code:
        return {"error": f"Pandoc no pudo escribirlo: {said[-300:]}"}
    return {"notes": said.splitlines()[:5]}


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        wanted = json.load(f)
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(answer(wanted), f, ensure_ascii=False)
