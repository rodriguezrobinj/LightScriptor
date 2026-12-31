"""Fidelidad de PDF: páginas divididas y unidas, comparación tolerante, notas, modos e informe."""
import io
import json
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

from lnc.motor import fidelity

TMP = None

NOUNS = ("puente", "faro", "mercado", "bosque", "archivo", "río", "torreón", "huerto")
VERBS = ("cruzó", "recordó", "dibujó", "midió", "limpió", "perdió", "encontró", "vigiló")


def _prose(n, lines=14):
    """Líneas de un ancho parecido, distintas en cada página."""
    return [f"La viajera {VERBS[(n + k) % 8]} el {NOUNS[(3 * n + k) % 8]} número {n * 100 + k} al caer la tarde" for k in range(lines)]


def _picture(seed=0, size=240, quality=90):
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    for k in range(6):
        at = size * ((seed * 5 + k * 3) % 11) // 14
        draw.ellipse((at, size * k // 8, at + size // 4, size * k // 8 + size // 3), fill=(40 * k, 90, 200 - 30 * k))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def _book(name, pages, *, size=11, lead=16, font="tiro", shift=(0, 0), scale=1.0, sheet=(420, 595), head="El puente", capital=(),
          pictures=None, skip=None):
    """PDF con una lista de líneas por página. skip: (página, línea) que no se escribe. pictures: {página: (imagen, caja)}."""
    path = Path(TMP) / name
    with pymupdf.open() as doc:
        for n, lines in enumerate(pages):
            page = doc.new_page(width=sheet[0], height=sheet[1])

            def put(x, y, text, points):
                page.insert_text((x * scale + shift[0], y * scale + shift[1]), text, fontname=font, fontsize=points * scale)
            if head:
                put(170, 30, f"{head} · {n + 1}", 8)
            for k, text in enumerate(lines):
                if (n, k) == skip:
                    continue
                if k == 0 and n in capital:
                    put(48, 90 + lead, text[0], 34)
                    text = "   " + text[1:]
                put(60, 90 + k * lead, text, size)
            if pictures and n in pictures:
                data, box = pictures[n]
                page.insert_image(pymupdf.Rect(box), stream=data)
        doc.save(path)
    return str(path)


def _scan(name, source, dpi=110, quality=60):
    path = Path(TMP) / name
    with pymupdf.open(source) as doc, pymupdf.open() as out:
        for page in doc:
            image = page.get_pixmap(dpi=dpi).tobytes("jpeg", jpg_quality=quality)
            out.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, stream=image)
        out.save(path)
    return str(path)


def _score(report):
    rows = fidelity.scores(report)
    return {s.name: s.value for s in rows} | {"Global": fidelity.overall(rows).value}


def test_fidelity_follows_split_joined_and_renumbered_pages():
    texts = [_prose(n) for n in range(6)]
    old = _book("f-base.pdf", texts)
    # la segunda página se parte en dos y al principio entra una nueva: nada falta y las demás siguen iguales
    parted = fidelity.audit(old, _book("f-partida.pdf", [_prose(50), texts[0], texts[1][:8], texts[1][8:], *texts[2:]]))
    row = next(p for p in parted.pages if p.left == 2)
    assert (row.label, row.status, row.level) == ("2 → 3–4", "split", "Menor"), row
    assert [p.label for p in parted.pages if p.status == "added"] == ["— → 1"] and not parted.missing and not parted.moved
    assert all(p.shared > 0.95 for p in parted.pages if p.left in (1, 3, 4, 5, 6))
    joined = fidelity.audit(old, _book("f-unida.pdf", [texts[0], texts[1] + texts[2], *texts[3:]]))
    row = next(p for p in joined.pages if p.right == 2)
    assert row.status == "joined" and row.label == "2–3 → 2" and not joined.missing
    assert 0 < _score(joined)["Estructura y paginación"] < 100 and _score(joined)["Texto"] == 100
    gone = fidelity.audit(old, _book("f-corta.pdf", [*texts[:2], *texts[3:]]))
    assert [(p.label, p.level) for p in gone.pages if p.status == "missing"] == [("3 → —", "Grave")] and _score(gone)["Texto"] < 85


def test_fidelity_recognizes_a_double_page_scan_cut_in_two():
    whole = Path(TMP) / "f-doble.pdf"
    cut = Path(TMP) / "f-mitades.pdf"
    with pymupdf.open() as a, pymupdf.open() as b:
        for n in range(3):
            left, right = _picture(n), _picture(n + 4)
            page = a.new_page(width=800, height=560)
            page.insert_image((0, 80, 400, 480), stream=left)
            page.insert_image((400, 80, 800, 480), stream=right)
            for data in (left, right):
                b.new_page(width=400, height=560).insert_image((0, 80, 400, 480), stream=data)
        a.save(whole)
        b.save(cut)
    found = fidelity.audit(str(whole), str(cut))
    assert [p.label for p in found.pages] == ["1 → 1–2", "2 → 3–4", "3 → 5–6"], [p.label for p in found.pages]


def test_fidelity_tolerant_ignores_the_harmless_and_strict_does_not():
    texts = [_prose(n) for n in range(2)]
    old = _book("f-suave.pdf", texts)
    harmless = {"desplazada": _book("f-mueve.pdf", texts, shift=(2, 2.5)), "a escala": _book("f-escala.pdf", texts, scale=0.97),
                "escaneo": _scan("f-escaneo.pdf", old)}
    for name, path in harmless.items():
        report = fidelity.audit(old, path)
        assert min(p.tolerant for p in report.pages) >= 98, (name, [p.tolerant for p in report.pages])
        assert max(p.strict for p in report.pages) < 90 and not any(p.level == "Grave" for p in report.pages), name
        if name == "desplazada":
            assert {p.level for p in report.pages} == {"Igual"}
            fidelity.grade(report, fidelity.STRICT)  # el cambio de modo no repite la comparación
            assert "Igual" not in {p.level for p in report.pages} and report.pages[0].score == report.pages[0].strict
            assert {p.level for p in fidelity.grade(report).pages} == {"Igual"}


def test_fidelity_names_real_layout_changes_and_tells_them_from_losses():
    texts = [_prose(n) for n in range(3)]
    box = (150, 380, 270, 500)
    base = {"capital": (0,), "pictures": {1: (_picture(1), box)}}
    old = _book("f-diseño.pdf", texts, **base)
    cases = {"Interlineado": dict(base, lead=17), "Cuerpo": dict(base, size=10), "Capitular": dict(base, capital=()),
             "Encabezado": dict(base, head=""), "Márgenes": dict(base, shift=(14, 0)), "Fuentes": dict(base, font="helv")}
    for start, look in cases.items():
        report = fidelity.audit(old, _book("f-cambio.pdf", texts, **look))
        told = [f for p in report.pages for f in p.seen]
        assert any(f.text.startswith(start) for f in told), (start, [f.text for f in told])
        assert not any(f.loss for f in told) and not report.missing, (start, [f.text for f in told if f.loss])
    # una línea ausente se ve también en un escaneo, donde no hay texto que leer: el aspecto señala el sitio
    lost = fidelity.audit(_scan("f-e1.pdf", old), _scan("f-e2.pdf", _book("f-hueco.pdf", texts, **base, skip=(2, 5))))
    page = next(p for p in lost.pages if p.left == 3)
    zone = next(f for f in page.seen if f.category == "Aspecto").boxes[0]
    assert page.tolerant < 97 and zone[1] < 90 + 5 * 16 < zone[3] and lost.pages[0].tolerant > 98, (page, zone)
    assert _score(lost)["Texto"] is None and _score(lost)["Global"] is None  # sin texto no se presume de nota


def test_fidelity_follows_pictures_compressed_shrunk_and_lost():
    texts, box = [_prose(n) for n in range(4)], (150, 380, 270, 500)

    def book(name, **kinds):
        return _book(name, texts, pictures={n: (_picture(n, **kinds), box) for n in range(3)})
    old = book("f-laminas.pdf")
    again = fidelity.audit(old, book("f-comprimidas.pdf", quality=55))
    assert _score(again)["Ilustraciones"] == 100 and {p.level for p in again.pages} == {"Igual"}, [p.facts for p in again.pages]
    small = fidelity.audit(old, book("f-reducidas.pdf", size=100))
    assert _score(small)["Ilustraciones"] == 50 and any("menos resolución" in f for f in small.pages[0].facts)
    gone = fidelity.audit(old, _book("f-sin.pdf", texts, pictures={n: (_picture(n), box) for n in (0, 2)}))
    assert round(_score(gone)["Ilustraciones"]) == 67 and gone.pages[1].level == "Grave" and gone.pages[0].level == "Igual"


def test_fidelity_scores_do_not_flatter():
    texts = [_prose(n) for n in range(5)]
    old = _book("f-notas.pdf", texts)
    assert set(_score(fidelity.audit(old, old)).values()) == {100, None}  # sin ilustraciones, esa nota no se inventa
    twice = fidelity.audit(old, _book("f-repetida.pdf", [*texts, texts[1]]))
    assert twice.repeated and _score(twice)["Texto"] < 90 and any(f.text.startswith("Repetido") for p in twice.pages for f in p.seen)
    half = _score(fidelity.audit(old, _book("f-media.pdf", texts[:2])))
    assert half["Global"] <= half["Texto"] < 50
    assert fidelity.shown(99.96) == "99,9" and fidelity.shown(100) == "100"  # nunca se redondea hasta el 100
    # el mismo libro con otra paginación: el texto está entero y el aspecto no se mide donde no se puede
    lines = [line for text in texts for line in text]
    flowed = fidelity.audit(old, _book("f-fluye.pdf", [lines[n:n + 9] for n in range(0, len(lines), 9)]))
    rows = {s.name: s for s in fidelity.scores(flowed)}
    assert rows["Texto"].value == 100 and rows["Aspecto"].coverage < 0.5 and rows["Estructura y paginación"].value < 60, rows


def test_fidelity_report_is_saved_as_html_and_json():
    texts = [_prose(n) for n in range(3)]
    old, new = _book("f-i1.pdf", texts), _book("f-i2.pdf", texts, skip=(1, 3))
    report = fidelity.audit(old, new)
    data = json.loads(Path(fidelity.export(report, str(Path(TMP) / "informe.json"), old, new)).read_text(encoding="utf-8"))
    assert data["mode"] == "Tolerante" and data["pages"][1]["level"] == "Grave" and len(data["scores"]) == 6
    assert data["missing"][0][0] == 2 and data["overall"]["value"] < 100
    page = Path(fidelity.export(report, str(Path(TMP) / "informe.html"), old, new)).read_text(encoding="utf-8")
    assert "data:image/jpeg;base64," in page and "No medible" in page and "viajera" in page


def test_fidelity_window_filters_and_walks_the_differences():
    from PySide6.QtWidgets import QComboBox, QGraphicsRectItem, QGraphicsView, QListWidget, QTreeWidget
    from lnc.qt import qtk
    from lnc.ventana import fidelity as viewer
    from tests.helpers import visible_window, wait_for
    texts = [_prose(n) for n in range(4)]
    old, new = _book("f-v1.pdf", texts), _book("f-v2.pdf", texts, skip=(2, 3), shift=(1, 1))
    root, app = visible_window()
    try:
        win = viewer.display(app, old, new, fidelity.audit(old, new))
        boxes = {b.accessibleName(): b for b in win.findChildren(QComboBox)}
        listing, table = win.findChild(QListWidget), win.findChild(QTreeWidget)
        view = win.findChildren(QGraphicsView)[0]
        assert listing.count() == 1 and listing.item(0).text().startswith("3 → 3") and table.topLevelItemCount() == 7
        boxes["Tipo de comparación"].setCurrentText(fidelity.STRICT)
        assert listing.count() == 4
        boxes["Tipo de comparación"].setCurrentText(fidelity.TOLERANT)
        boxes["Categoría de las diferencias"].setCurrentText("Tipografía")
        assert listing.count() == 0
        boxes["Categoría de las diferencias"].setCurrentIndex(0)
        after = next(b for b in win.findChildren(qtk.QPushButton) if b.text() == "Diferencia siguiente")
        after.click()  # la zona de la línea que falta, rodeada
        assert wait_for(lambda: any(isinstance(i, QGraphicsRectItem) for i in view.scene().items()))
        for name in fidelity.VIEWS:
            boxes["Vista"].setCurrentText(name)
            assert wait_for(lambda: view.scene().items())
        win.close()
    finally:
        app.close()
