"""Audita requirements.txt sin filtros y decide qué se acepta. La usan security.yml y release.yml.

    python installer/auditar.py [informe.json]

Guarda el informe completo de pip-audit. Solo pasa lo que está en ACCEPTED y sigue sin versión corregida: en cuanto la haya, falla para que
se suba la dependencia y se quite de aquí."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# CVE-2026-137940 (Pillow, ImageMath): la aplicación no lo usa (tests/test_architecture.py) y no entra en el paquete (licencias.BANNED)
ACCEPTED = {("pillow", "CVE-2026-137940")}


def judge(report):
    """(líneas para leer, líneas que impiden seguir) de un informe JSON de pip-audit."""
    said, bad = [], []
    for part in report["dependencies"]:
        if "skip_reason" in part:
            bad.append(f"{part['name']}: no se pudo auditar ({part['skip_reason']})")
        for found in part.get("vulns", []):
            names, fixes = {found["id"], *found["aliases"]}, found["fix_versions"]
            line = f"{part['name']} {part['version']}: {', '.join(sorted(names))}"
            if fixes:
                bad.append(f"{line}. Corregido en {', '.join(fixes)}: sube la versión")
            elif any((part["name"].lower(), name) in ACCEPTED for name in names):
                said.append(f"{line}. Aceptado: sin versión corregida y fuera del paquete")
            else:
                bad.append(f"{line}. Sin versión corregida y sin revisar")
    return said, bad


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    target = sys.argv[1] if len(sys.argv) > 1 else "auditoria-dependencias.json"
    done = subprocess.run(["pip-audit", "-r", str(ROOT / "requirements.txt"), "--desc", "on", "-f", "json", "-o", target])
    if done.returncode not in (0, 1) or not Path(target).is_file():  # 1: encontró algo
        sys.exit("pip-audit no terminó: no se sabe si hay fallos")
    accepted, stop = judge(json.loads(Path(target).read_text(encoding="utf-8")))
    print("\n".join(accepted + stop) or "Sin fallos conocidos")
    sys.exit(bool(stop))
