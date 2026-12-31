"""El laboratorio de motores (benchmarks/): si dejara de ver los errores, todas sus campañas saldrían verdes."""
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from benchmarks import core, report


def _run(case, folder):
    fam, seed, n = core.parse_id(case)
    place = Path(tempfile.mkdtemp(dir=folder))
    return core.execute(fam, seed, n, place)[0]


def test_lab_fails_when_an_engine_goes_blind_and_repeats_a_case_by_its_id():
    """El control sano pasa. Con el detector de omisiones apagado, el mismo caso falla, el informe lo dice, la comparación lo
    cuenta como roto, y por su identificador sale otra vez el mismo documento."""
    from lnc.motor import translate
    core.load()
    with tempfile.TemporaryDirectory(prefix="lnepub-") as folder:
        sound, seeded = "translation.sano-generado.42017.3", "translation.omision.42017.0"
        good = [_run(sound, folder), _run(seeded, folder)]
        assert [r["status"] for r in good] == [core.PASSED, core.PASSED], good
        with (patch.object(translate, "meaning", lambda *a, **k: []),
              patch.object(translate.checks, "faults", lambda rows, *a: [[] for _ in rows])):
            blind = [_run(sound, folder), _run(seeded, folder)]
        assert [r["status"] for r in blind] == [core.PASSED, core.FAILED], blind
        assert [r["digest"] for r in good] == [r["digest"] for r in blind]
        noisy = [_run("artwork.peso.42017.0", folder)["digest"] for _ in range(2)]  # el ruido también sale de la semilla
        assert noisy[0] == noisy[1], noisy
        folders = []
        for name, rows in (("antes", good), ("después", blind)):
            place = Path(folder) / name
            place.mkdir()
            (place / "cases.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), "utf-8")
            folders.append(place)
        found = report.compare(*folders)
        assert found["broken"] == found["new_critical"] == [seeded] and found["judged"] == 2, found
        shown = report.write(folders[1], blind, report.environment(folder, {}))
        assert shown["total"]["critical"] == 1 and seeded in (folders[1] / "report.html").read_text("utf-8"), shown["total"]


def test_conversion_lab_sees_what_a_conversion_loses():
    """Las rutas pasan con un motor sano; con uno que se come un párrafo, una nota o una ilustración, cada pérdida se ve."""
    from lnc.motor import convert
    core.load()
    with tempfile.TemporaryDirectory(prefix="lnepub-") as folder:
        routes = ["conversion.epub-epub-fiel.42017.1", "conversion.docx-epub.42017.1", "conversion.epub-docx.42017.1", "conversion.epub-pdf.42017.1"]
        good = [_run(case, folder) for case in routes]
        assert [r["status"] for r in good] == [core.PASSED] * 4, [r["failed"] for r in good]
        real = convert.write_docx

        def careless(book, rows, out, **options):
            spot = next(k for k, b in enumerate(book.blocks) if b.kind == "p" and "noteref" in b.html)
            for k in (spot, next(k for k, b in enumerate(book.blocks) if b.kind == "image" and not b.html and k > 3)):
                book.blocks[k].html, book.blocks[k].image, book.blocks[k].keep = "", b"", False
            real(book, rows, out, **options)
        with patch.object(convert, "write_docx", careless):
            bad = _run(routes[2], folder)
        assert {c["name"].split(": ")[1] for c in bad["failed"]} >= {"no falta nada", "ilustraciones"}, bad["failed"]
