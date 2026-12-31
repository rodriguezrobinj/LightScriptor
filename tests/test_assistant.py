"""Asistente de inicio: de elegir el documento a dejarlo listo, sin tocar el libro antes de tiempo."""
import threading
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pymupdf
from PIL import Image
from PySide6.QtWidgets import QLabel

from lnc.motor import convert
from lnc.sesion.conversion import _write_options
from lnc.ventana import assistant, workspaces
from tests.helpers import make_novel, sigil_epub, two_color, visible_window, wait_for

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
        again.goals.button(7).click()  # Corregir
        again.go(4)
        again.win.close()
        assert app.desk.name == workspaces.GENERAL and app.profile_var.get() == "Kobo"
    finally:
        app.close()


def _picture(app, name):
    """(¿tiene color?, lado mayor) de la ilustración del EPUB que sale con los ajustes del libro."""
    out = Path(TMP) / name
    options = _write_options({key: var.get() for key, var in app.fields().items()})
    convert.write_epub(app.book, [(0, "Uno")], out, **options)
    with ZipFile(out) as z:
        im = max((Image.open(BytesIO(z.read(n))) for n in z.namelist() if n.lower().endswith((".jpg", ".jpeg", ".png")) and "cover" not in n),
                 key=lambda im: im.width * im.height)
        low, high = zip(*im.convert("HSV").getextrema())
        return high[1] > 40, max(im.size)


def test_assistant_summary_settings_and_file_agree():
    """El perfil Kobo pasaba a gris y a 1400 px sin decirlo, volver atrás olvidaba lo elegido y una casilla tocada perdía ante el
    perfil si decía lo mismo que antes. Resumen, ajustes y archivo salen de la misma cuenta."""
    root, app = visible_window()
    try:
        app.pdf = make_novel()
        app.show_book(convert.analyze(app.pdf))
        art = next(b for b in app.book.blocks if b.kind == "image")
        app.book.blocks.append(replace(art, image=two_color(2100, 300)))
        assert [g.profile for g in assistant.GOALS[3:5]] == ["Móvil", "Tablet"]
        before = {key: var.get() for key, var in app.fields().items()}

        def guided(goal, *clicks, then=None):
            guide = assistant.show(app)
            guide.goals.button(goal).click()
            guide.go(3)
            for key in clicks:
                guide.checks[key].click()
            guide.go(1)  # volver atrás no olvida lo elegido
            guide.go(4)
            text = guide.summary.text()
            assert {key: var.get() for key, var in app.fields().items()} == before, "cambió antes de aceptar"
            guide.win.close() if then == "cancel" else guide.finish(None)
            return text
        text = guided(2, then="cancel")
        assert "en gris" in text and "1400 px" in text and "KEPUB" in text and "Imágenes en gris: sí (antes, no)" in text, text
        assert {key: var.get() for key, var in app.fields().items()} == before, "cerrar no cambia nada"
        text = guided(2, "gray", "shrink")  # Kobo, pero en color y a su tamaño: lo mismo que se marca es lo que sale
        assert "Personalizado, a partir de «Kobo»" in text and "en color, con su tamaño original" in text, text
        assert (app.profile_var.get(), app.kepub_var.get(), app.gray_var.get(), app.shrink_var.get()) == ("Personalizado", True, False, False)
        assert _picture(app, "asistente-color.epub") == (True, 2100)
        for goal, profile, seen in ((2, "Kobo", (False, 1400)), (4, "Tablet", (True, 2000)), (3, "Móvil", (True, 1200))):
            before = {key: var.get() for key, var in app.fields().items()}
            text = guided(goal)  # cambiar de destino: cada uno con lo suyo
            assert f"{seen[1]} px" in text and ("Ilustraciones: en gris" in text) is not seen[0] and app.profile_var.get() == profile, text
            assert _picture(app, f"asistente-{profile}.epub") == seen, profile
    finally:
        app.close()


def test_assistant_keeps_the_design_of_an_epub_unless_asked():
    """El diseño original se queda salvo elección expresa, y con el de la aplicación el resumen dice también lo que trae consigo."""
    # El asistente guarda el estilo de la serie. No debe heredarlo otro EPUB de prueba.
    folder = Path(TMP) / "serie-asistente"
    folder.mkdir()
    book = folder / "asistente-diseno.epub"
    sigil_epub(book)
    root, app = visible_window()
    try:
        app.pdf = book
        app.show_book(convert.analyze(book))
        guide = assistant.show(app)
        guide.goals.button(3).click()
        guide.go(4)
        assert "Diseño: el del EPUB original" in guide.summary.text() and "epub_style" not in guide.changes()
        guide.go(3)
        kept = guide.checks["contents"].isChecked()
        guide.restyle.click()
        guide.go(4)
        plan = guide.plan()
        assert plan["epub_style"] == assistant.EPUB_STYLE_APP and "de la aplicación" in guide.summary.text()
        guide.go(3)
        assert (kept, guide.checks["contents"].isChecked()) == (False, True), "el estilo de la aplicación trae la página «Contenido»"
        guide.finish(None)
        assert {key: var.get() for key, var in app.fields().items()} == plan, "lo aplicado es lo anunciado"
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


def test_assistant_waits_for_the_quality_report():
    """El informe se hace en un hilo: con él a medias decía «Nada que revisar» y los avisos graves ya no salían."""
    from lnc.ventana.app import quality
    root, app = visible_window()
    ready, grave = threading.Event(), [convert.Issue("skipped", None, 1, "Grave", "Texto no incluido", "Falta.", "Mira.")]
    try:
        with patch.object(quality, "QUALITY_THREAD", True), patch.object(
                convert, "quality_report", lambda *args, **kwargs: ready.wait(20) and list(grave)):
            app.pdf = make_novel()
            app.show_book(convert.analyze(str(app.pdf)))
            guide = assistant.show(app)

            def said():
                return " ".join(label.text() for label in guide.stack.widget(1).findChildren(QLabel))
            assert wait_for(lambda: app.quality_busy) and guide.at == 1
            assert "se está haciendo" in said() and "Nada" not in said(), said()
            ready.set()
            assert wait_for(lambda: "1 aviso grave" in said()), said()
    finally:
        ready.set()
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
