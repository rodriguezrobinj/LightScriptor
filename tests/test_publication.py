from pathlib import Path
import json
import zipfile
from unittest.mock import patch

import pymupdf

from lnc.motor import fidelity, grammar, convert
from lnc.sesion import projects
from lnc.util import sidefiles

TMP = None


def test_fidelity_changes_and_missing_page():
    old, new = (Path(TMP) / name for name in ("old.pdf", "new.pdf"))
    for path, text in ((old, "uno dos"), (new, "uno")):
        with pymupdf.open() as doc:
            doc.new_page().insert_text((30, 40), text)
            if path == old:
                doc.new_page()
            doc.save(path)
    pages, _ = fidelity.audit(old, old)
    assert [p.score for p in pages] == [100, 100]
    pages, detail = fidelity.audit(old, new)
    assert pages[0].score < 100 and "dos" in detail
    assert pages[1].score == 0 and "Falta" in pages[1].note


def test_project_roundtrip_and_paths():
    src = Path(TMP) / "novela.txt"
    src.write_text("Prólogo", encoding="utf-8")
    target = src.with_suffix(".lncproj")
    with patch.object(sidefiles, "SETTINGS", Path(TMP) / "a" / "cfg"):
        cover = sidefiles.store_image(b"picture", ".png")
        sidefiles.write_json(projects.review_path(src), {"stage": "Validado", "cover": ["file", cover],
                             "source_id": projects.identity(src), "epub_output": "old.epub"})
        projects.pack(src, target)
    with patch.object(sidefiles, "SETTINGS", Path(TMP) / "b" / "cfg"):
        other = Path(projects.unpack(target, TMP))
        state = json.loads(projects.review_path(other).read_text(encoding="utf-8"))
        assert state["stage"] == "Validado" and "epub_output" not in state
        assert other.read_bytes() == src.read_bytes() and other != src
        assert state["cover"][1] != cover and Path(state["cover"][1]).read_bytes() == b"picture"
    with zipfile.ZipFile(target, "a") as z:
        z.writestr("source/../outside.txt", "bad")
    try:
        projects.unpack(target, TMP)
    except ValueError:
        return
    raise AssertionError("Se admitió una ruta fuera del proyecto")


def test_intensive_choices_preserve_markup():
    text = "Ella fué."
    with patch.object(grammar, "_post", return_value={"matches": []}) as post:
        grammar.check([text], "local", "es", picky=True)
        assert post.call_args.args[1]["level"] == "picky"
    matches = {grammar.key(text): [[5, 3, "Tilde", ["fue", "iba"], "TILDE", "GRAMMAR"]]}
    rows = grammar.issues([convert.Block("p", 1, "Ella <i>fué</i>.")], matches, variants=True)
    assert rows[0][2]["iba"][2] == "Ella <i>iba</i>."


def test_series_facts_only_from_earlier_volumes():
    from lnc.motor import series, translate
    from lnc.motor.series.catalog import digest
    refs = tuple(series.VolumeRef(str(TMP / f"{i}.txt"), volume=str(i)) for i in range(1, 4))
    data = {series.path_key(r.path): digest({"volume": r.volume, "lang": "es", "timeline": [
        {"kind": "Lugar", "subject": "Luna", "fact": "Dato " + r.volume, "share": True},
        {"kind": "Lugar", "subject": "Luna", "fact": "Privado"}]}) for r in refs}
    record = series.SeriesRecord("serie", "Serie", volumes=refs, digests=data)
    def notes(volume, text="Luna"):
        return translate.from_series(record, refs[1].path, volume, text, "es").notes("")
    assert "Dato 1" in notes("2") and "Dato 3" not in notes("2") and "Privado" not in notes("2")
    assert "Dato" not in notes("") and "Dato" not in notes("2", "Sol")


def test_publication_panels_open_and_cancel():
    from PySide6.QtWidgets import QDialog
    from lnc.ventana import bible_panel, grammar_panel, publication, fidelity as viewer
    from tests.helpers import visible_window, make_novel
    root, app = visible_window()
    try:
        app.pdf = make_novel()
        app.show_book(convert.analyze(app.pdf))
        app.stage = "Maquetación"
        app.timeline = [{"kind": "Lugar", "subject": "Norte", "chapter": "Inicio", "fact": "Nieva", "share": False}]
        assert app.save_review()
        portable = Path(TMP) / "edicion.lncproj"
        projects.pack(app.pdf, portable)
        restored = Path(projects.unpack(portable, TMP))
        from lnc.sesion.review import restore
        review = restore(restored, convert.analyze(restored)).state
        assert review["stage"] == app.stage and review["timeline"] == app.timeline
        with patch.object(QDialog, "exec", return_value=0):
            assert not publication.review(app)
            app.settings["preflight"] = True
            assert not publication.ready(app, ".txt")
            app.settings.pop("preflight")
            grammar_panel.show(app)
            bible_panel.show(app)
            viewer.display(app.root, app.pdf, app.pdf, fidelity.audit(app.pdf, app.pdf))
    finally:
        app.close()
