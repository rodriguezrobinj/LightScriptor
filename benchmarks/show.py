"""Fallos de una campaña en la consola: python -m benchmarks.show <carpeta> [texto del caso] [cuántos por familia]"""
import sys

from benchmarks.report import read_cases

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    folder, part, most = sys.argv[1], (sys.argv[2:3] or [""])[0], int((sys.argv[3:4] or ["2"])[0])
    seen = {}
    for r in read_cases(folder).values():
        key = r["engine"] + "." + r["family"]
        if r["status"] == "aprobado" or part not in r["id"] or seen.get(key, 0) >= most:
            continue
        seen[key] = seen.get(key, 0) + 1
        print(f"## {r['id']} [{r['status']}] {r['reason'][:150]} {r['transforms']} motor {r['engine_s']} s, caso {r['total_s']} s")
        for c in r["failed"][:4]:
            print(f"   - {c['name']} | ESPERADO {c['expected'][:260]} | OBTENIDO {c['got'][:360]}")
