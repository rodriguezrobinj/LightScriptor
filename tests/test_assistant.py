"""Asistente de inicio: de elegir el documento a dejarlo listo, sin tocar el libro antes de tiempo."""
from pathlib import Path
from unittest.mock import patch

import pymupdf

from lnc.ventana import assistant, workspaces
from tests.helpers import make_novel, visible_window, wait_for

TMP = None


def test_assistant_opens_a_book_and_prepares_it_for_its_goal():
    """Abre con el selector de siempre, pasa solo a lo que trae, y perfil, estilo, opciones y espacio llegan al final."""
    root, app = visible_window()
    try:
        guide = assistant.show(app)
        assert guide.at == 0 and not guide.forward.isEnabled()
        with patch.object(app, "open_pdf", lambda: app.open_path(str(make_novel()))):
            guide.pick.click()
        assert wait_for(lambda: guide.at == 1, 40), guide.now.text()
        assert "capítulos detectados" in guide.facts.text() and "Formato: PDF, " in guide.facts.text()
        assert "Falta el autor" in [p.text for p in assistant.problems(app)]
        guide.go(2)
        assert not guide.forward.isEnabled()
        guide.goals.button(2).click()  # Kobo
        guide.go(3)
        style = next(s for s in assistant.convert.STYLES if s != app.style_var.get())
        guide.style.setCurrentText(style)
        guide.restyle.setChecked(True)
        guide.checks["endnotes"].click()
        noted = app.endnotes_var.get()
        guide.go(4)
        assert (app.profile_var.get(), app.style_var.get() == style) == ("Personalizado", False), "cambió antes de aceptar"
        assert "Kobo" in guide.summary.text() and style in guide.summary.text()
        ran = []
        guide.ends["epub"] = ("", lambda: ran.append(1))
        guide.end_buttons["epub"].click()
        assert wait_for(lambda: ran)
        assert (app.profile_var.get(), app.kepub_var.get(), app.style_var.get(), app.endnotes_var.get()) == ("Kobo", True, style, not noted)
        again = assistant.show(app)  # reabierto con el libro: directo a lo que trae; cerrar no cambia nada
        assert again.at == 1
        again.goals.button(6).click()
        again.go(4)
        again.win.close()
        assert app.desk.name == workspaces.GENERAL and app.profile_var.get() == "Kobo"
    finally:
        app.close()


def test_assistant_survives_a_file_that_does_not_open():
    """Un documento roto no deja el asistente esperando: vuelve a pedir otro."""
    broken = Path(TMP) / "asistente-roto.pdf"
    broken.write_bytes(b"%PDF-1.4 roto")
    root, app = visible_window()
    try:
        guide = assistant.show(app)
        with patch.object(app, "open_pdf", lambda: app.open_path(str(broken))):
            guide.pick.click()
        assert not guide.pick.isEnabled()
        assert wait_for(lambda: guide.pick.isEnabled(), 40) and guide.at == 0 and not guide.forward.isEnabled()
    finally:
        app.close()


def test_assistant_tells_a_scan_from_a_text_pdf():
    class Fake:
        source_kind = staticmethod(lambda: "PDF")
    with pymupdf.open(make_novel()) as text, pymupdf.open() as scan:
        for page in text:
            scan.new_page().insert_image(page.rect, pixmap=page.get_pixmap(dpi=40))
        for doc, wanted in ((text, False), (scan, True)):
            Fake.pdf_doc = doc
            assert assistant.scanned(Fake) is wanted
