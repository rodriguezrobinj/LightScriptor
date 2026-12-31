"""Lee y aplica las preferencias de la aplicación y del libro."""

import contextlib
import copy
import json
import shiboken6
from lnc.editor.texteditor import EDITOR_DEFAULTS, EDITOR_SIDES, UNDO_SCOPES
from lnc.ventana.options_table import FULL, LEVELS, SIMPLE
from lnc.motor import convert, translate
from lnc.qt import theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion.fields import EPUB_DEFAULTS, FOLIO_LABELS, ORIENTATIONS, book_options, switch_epub_style
from lnc.util import sidefiles
from lnc.ventana import devices, options, template_designer, toc_config
from lnc.ventana.pages import DEVICES
from pathlib import Path
from .constants import (APP_DEFAULTS, EPUB_STYLE_APP, EPUB_STYLE_CHOICES, EPUB_STYLE_ORIGINAL, FONT_CHOICES,
                        HEADING_OWN, LANGUAGES, OUT_NAMES, PROFILES)


def _same_type(value, like):
    """Valor de ajustes.json válido para una opción: el mismo tipo que su valor de fábrica (escrito a mano puede
    traer «sí» donde va true)."""
    return isinstance(value, bool) if isinstance(like, bool) else type(value) is type(like)


class SettingsMixin:
    """Edita los ajustes, perfiles, fuentes y separadores."""

    def separator_changed(self, parent=None):
        """«Icono propio»: la imagen que se elija (PNG o JPG), sin su fondo y hecha icono (convert.trace_svg). Sin
        imagen ni icono de antes, vuelve el separador de antes."""
        if self.separator_var.get() == "Icono propio":
            path = filedialog.askopenfilename(filetypes=[("Imagen", "*.png *.jpg *.jpeg")], title="Imagen del separador",
                                              parent=parent or self.root)
            svg = convert.trace_svg(Path(path).read_bytes()) if path and Path(path).is_file() else ""
            if path and not svg:
                messagebox.showwarning("Icono propio", "No se encontró ninguna figura en la imagen. Usa una con el "
                                       "fondo liso o transparente.", parent=parent or self.root)
            if svg:
                self.separator_icon_var.set(svg)
            elif not self.separator_icon_var.get():
                self.separator_var.set(self.separator_before)
        self.separator_before = self.separator_var.get()
        self.update_preview()

    def load_settings(self):
        """Preferencias de la sesión anterior: opciones, tema, última carpeta y PDF recientes."""
        try:
            self.settings = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))
            if not isinstance(self.settings, dict):
                raise ValueError
        except (OSError, ValueError):
            self.settings = {}
        defaults = self.settings.get("defaults")
        if not isinstance(defaults, dict):  # ajustes de antes: las opciones de libro iban en la raíz
            defaults = {key: self.settings[key] for key in options.BOOK_KEYS if key in self.settings}
        self.settings["defaults"] = {key: value for key, value in defaults.items()
                                     if key in self.factory and _same_type(value, self.factory[key])}
        if self.settings["defaults"].get("profile") == "Celular":  # nombre anterior unificado en «Móvil»
            self.settings["defaults"]["profile"] = "Móvil"
        if self.settings.get("device") == "Celular":
            self.settings["device"] = "Móvil"
        if old := {"Básico": SIMPLE, "Completo": FULL}.get(self.settings.get("level")):  # sus nombres anteriores
            self.settings["level"] = old
        if not isinstance(self.settings.get("translate"), dict):
            self.settings["translate"] = {}
        translate.use_plugins()
        self.settings_base = json.loads(json.dumps(self.settings))  # lo leído: save_settings mezcla con otra ventana
        self.apply_state(self.new_book_options())
        self.echoes_var.set(self.settings.get("echoes") is True)
        self.quality_language_var.set(self.settings.get("quality_language", True) is not False)
        self.use_devices()
        if self.settings.get("device") in DEVICES:
            self.device_var.set(self.settings["device"])
        self.dark_var.set(self.settings.get("dark") is True)
        chosen = self.settings.get("theme")
        self.theme_var.set(chosen if chosen in theme.CHOICES else "Sistema")
        convert.set_dictionary(self.settings.get("spell_dict", ""))
        self.fill_recent()

    def use_devices(self):
        """Los lectores de «Tamaños de lector…» en el desplegable. Si el elegido ya no está, el primero."""
        devices.use(self.settings.get("devices"))
        box, chosen = self.device_box, self.device_var.get()
        if [box.itemText(n) for n in range(box.count())] != list(DEVICES):
            box.blockSignals(True)
            box.clear()
            box.addItems(list(DEVICES))
            box.blockSignals(False)
        self.device_var.set(chosen if chosen in DEVICES else next(iter(DEVICES)))
        box.setCurrentText(self.device_var.get())
        if self.book:
            self.device_changed()

    def wanted_look(self):
        """Tema, color y letra que piden los ajustes."""
        return self.theme_var.get(), self.settings.get("accent"), self.settings.get("ui_font")

    def follow_settings(self):
        """Lo que otra pestaña cambió en Opciones mientras esta no se veía."""
        chosen = self.settings.get("theme")
        self.theme_var.set(chosen if chosen in theme.CHOICES else "Sistema")
        self.echoes_var.set(self.settings.get("echoes") is True)
        self.quality_language_var.set(self.settings.get("quality_language", True) is not False)
        self.use_devices()
        self.desk.apply_level()
        self.desk.fill_quick()
        if self.look != self.wanted_look():
            self.apply_theme()

    def option_choices(self):
        """Valores de las listas de «Opciones»."""
        return {"editor_undo": list(UNDO_SCOPES), "editor_side": list(EDITOR_SIDES),
                "profile": list(PROFILES), "lang": LANGUAGES, "pdf_size": list(convert.PDF_SIZES),
                "pdf_notes": list(convert.PDF_NOTES),
                "pdf_orientation": list(ORIENTATIONS), "pdf_folio": list(FOLIO_LABELS),
                "theme": theme.CHOICES, "level": list(LEVELS), "device": list(DEVICES), "note_style": list(convert.NOTE_STYLES),
                "title_style": convert.TITLE_STYLE_CHOICES, "toc_style": convert.TOC_STYLE_CHOICES,
                "toc_title": convert.TOC_TITLE_CHOICES, "toc_nav_subtitles": convert.TOC_NAV_CHOICES,
                "toc_heading_align": convert.TOC_ALIGN_CHOICES, "toc_sub_layout": convert.TOC_SUB_LAYOUT_CHOICES,
                "toc_sub_style": convert.TOC_SUB_STYLE_CHOICES, "toc_reading_format": convert.TOC_READING_FORMATS,
                "heading_font": convert.HEADING_FONT_CHOICES + [HEADING_OWN], "box_style": list(convert.BOX_STYLES),
                # lo de la barra de abajo que pide algo más (un archivo, un texto) se queda en ella
                "style": ([convert.ORIGINAL] if self.book and self.book.origin else []) + list(convert.STYLES),
                "epub_style": list(EPUB_STYLE_CHOICES),
                "separator": [c for c in convert.SEPARATOR_CHOICES if c != "Icono propio"],
                "font": [c for c in FONT_CHOICES if c != "Otra…"], "accent": list(theme.ACCENTS),
                "ui_font": list(theme.UI_SIZES), "out_name": OUT_NAMES}

    def app_factory(self):
        """Lo de «La aplicación» como viene de fábrica: para «Restablecer» en Opciones."""
        return {**EDITOR_DEFAULTS, **copy.deepcopy(APP_DEFAULTS), "theme": "Sistema", "device": list(DEVICES)[0],
                "dark": False, "echoes": False, "watch": ""}

    def open_options(self, category=None, scope=None, on_close=None):
        """«Opciones»: en category, o en la última vista. Sin libro abierto abre en «Libros nuevos» y «La aplicación»."""
        self.options_window = options.OptionsDialog(self, self.option_choices(), PROFILES,
                                                    category or (self.settings.get("options_page") if self.book else None),
                                                    scope, on_close)
        return self.options_window

    def configure_toc(self):
        """«Configurar índice…»: diálogo dedicado con los ajustes del índice y vista previa en vivo."""
        if not self.book:
            return None
        self.toc_window = toc_config.show(self)
        return self.toc_window

    def design_template(self):
        """«Diseñar plantilla…»: cabecera de capítulo, capitular, recuadros, notas y letras con vista previa."""
        if not self.book:
            return None
        self.template_window = template_designer.show(self)
        return self.template_window

    def app_values(self):
        """Lo de «La aplicación» en Opciones, copiado: se edita sin tocar nada hasta Aceptar."""
        return {"theme": self.theme_var.get(), "device": self.settings.get("device", self.device_var.get()),
                "dark": self.settings.get("dark") is True, "echoes": self.echoes_var.get(), "watch": self.watch,
                "translate": copy.deepcopy(self.settings.get("translate") or {}),
                **{key: self.settings.get(key, value) for key, value in EDITOR_DEFAULTS.items()},
                **{key: copy.deepcopy(self.settings.get(key, value)) for key, value in APP_DEFAULTS.items()},
                "quality_language": self.quality_language_var.get(),
                "words": list(self.words) if self.book else None}  # el diccionario del libro (y su serie)

    def accept_options(self, defaults, values):
        """Aceptar en Opciones: «Libros nuevos» y la aplicación a ajustes.json, el libro a su revisión."""
        self.settings["defaults"] = dict(defaults)
        self.settings.update(device=values["device"], dark=values["dark"], echoes=values["echoes"])
        self.settings.update({key: values[key] for key in EDITOR_DEFAULTS})  # el editor abierto los lee al usarlos
        look = (self.settings.get("accent"), self.settings.get("ui_font"))
        level = self.settings.get("level", FULL)
        report = [self.settings.get(key) for key in ("quality_off", "quality_levels", "spell_dict")]
        # Solo lo cambiado: lo que otro escribió en el archivo mientras tanto (otra ventana, webview.not_drawn) se queda
        self.settings.update({key: values[key] for key, factory in APP_DEFAULTS.items()
                              if values[key] != self.settings.get(key, factory)})
        convert.set_dictionary(self.settings.get("spell_dict", ""))
        if values.get("words") is not None and self.book:
            self.words = list(values["words"])
        if look != (values["accent"], values["ui_font"]):
            self.apply_theme()
        if level != values["level"]:
            self.desk.level_changed()
        refresh_quality = report != [values[key] for key in ("quality_off", "quality_levels", "spell_dict")]
        if values["echoes"] != self.echoes_var.get():
            self.echoes_var.set(values["echoes"])
            refresh_quality = True
        if values["quality_language"] != self.quality_language_var.get():
            self.quality_language_var.set(values["quality_language"])
            refresh_quality = True
        translation = self.settings.setdefault("translate", {})
        translation.clear()  # el mismo dict: Traducir, si está abierto, lo tiene y ve lo nuevo
        translation.update(values["translate"])
        open_translation = getattr(self, "translate_window", None)
        if open_translation and shiboken6.isValid(open_translation) and hasattr(open_translation, "parts"):
            open_translation.parts["reload"]()  # Traducir abierto: el motor y la clave nuevos, no los de antes
        if refresh_quality:
            self.update_quality()
        if values["theme"] != self.theme_var.get():
            self.theme_var.set(values["theme"])
            self.apply_theme()
        if values["watch"] != self.watch:
            self.set_watch(values["watch"])
        self.save_settings()
        self.save_review()

    def restore_options(self, book, values):
        """Cancelar en Opciones: el libro y el tema vuelven a como estaban al abrirla."""
        fields = self.fields()
        design = book.get("epub_style", fields["epub_style"].get())
        if fields["epub_style"].get() != design:  # con él vuelve lo que tenía (y su CSS); el resto, debajo
            fields["epub_style"].set(design)
        changed = [key for key, value in book.items() if fields[key].get() != value]
        self.set_linked({key: book[key] for key in changed})
        look = {key: values[key] for key in ("accent", "ui_font")}  # se ven al elegirlos: Cancelar los devuelve
        if self.theme_var.get() != values["theme"] or any(self.settings.get(k) != v for k, v in look.items()):
            self.theme_var.set(values["theme"])
            self.settings.update(look)
            self.apply_theme()
        if changed and self.book:
            self.update_preview()

    def ask_folder(self):
        return filedialog.askdirectory(initialdir=self.settings.get("folder"), title="Carpeta que vigilar")

    def ask_font_file(self):
        return filedialog.askopenfilename(filetypes=[("Fuente", "*.ttf *.otf")])

    def font_changed(self):
        """«Otra…» pide un archivo de fuente; sin elegir ninguno, se queda la letra de antes."""
        if self.font_var.get() == "Otra…":
            path = self.ask_font_file()
            if path:
                self.font_file_var.set(path)
                self.show_font(Path(path).name)
            self.font_var.set(Path(path).name if path else self.font_last)
        self.font_last = self.font_var.get()
        self.update_preview()

    def show_font(self, name):
        """Pone la fuente propia en el combo, antes de «Otra…», y la deja elegida."""
        if self.font_box.findText(name) < 0:
            self.font_box.insertItem(self.font_box.count() - 1, name)
        self.font_box.setCurrentText(name)

    def offer_original(self, epub):
        """«Original» en el desplegable de estilo solo con un EPUB de entrada (con un PDF no hay aspecto original)."""
        at = self.style_box.findText(convert.ORIGINAL)
        if epub and at < 0:
            self.style_box.insertItem(0, convert.ORIGINAL)
        elif not epub and at >= 0:
            if self.style_var.get() == convert.ORIGINAL:
                self.style_var.set("Clásico")
            self.style_box.removeItem(at)
        self.style_box.setCurrentText(self.style_var.get())

    def epub_rebuilt(self):
        """¿El EPUB de entrada se rehace con el aspecto de la app, sin su CSS ni su HTML? En EPUB 2, siempre."""
        return bool(self.book and self.book.origin
                    and (self.epub_style_var.get() == EPUB_STYLE_APP or self.epub2_var.get()))

    def epub_files(self):
        """El EPUB de entrada si los archivos del libro son los suyos; "" con un PDF o con «Estilo de la aplicación», que
        los escribe la app: se ven y se editan como los de un PDF."""
        return self.book.origin if self.book and self.epub_style_var.get() != EPUB_STYLE_APP else ""

    def own_files(self):
        """Los archivos editados a mano que van al libro. En EPUB 2 con el diseño original, ninguno: eran de los suyos."""
        return {} if self.epub_rebuilt() and self.epub_files() else dict(self.book.css_overrides or {})

    def own_extra_files(self):
        """Los archivos añadidos manualmente en el explorador «Archivos» que van al libro."""
        return convert.copy_extra_files(getattr(self.book, "extra_files", None))

    def original_css(self):
        """((archivo, CSS), …) de las hojas de estilo del EPUB de entrada cambiadas a mano (faithful.book_style); ninguna
        si el libro se rehace: entonces lo cambiado es de la hoja de la app."""
        if self.epub_rebuilt():
            return ()
        sheets = {name: text for name, text in self.own_files().items() if name.lower().endswith(".css")}
        for name, text in convert.linked_extra_css(self.own_extra_files()):
            sheets[name] = text
        return tuple(sorted(sheets.items()))

    def set_linked(self, values):
        """Pone a la vez campos que vienen juntos (una revisión, Cancelar), sin que «Estilo» y «Diseño de EPUB
        importados» se corrijan el uno al otro a medio poner."""
        fields, linking = self.fields(), self.linking_styles
        self.linking_styles = True
        try:
            for name, value in values.items():
                with contextlib.suppress(ValueError, TypeError):  # valor mal escrito a mano en el .json
                    fields[name].set(value)
        finally:
            self.linking_styles, self.style_last = linking, self.style_var.get()

    def style_changed(self):
        """Elegir «Original» en «Estilo» es querer el EPUB como es."""
        style = self.style_var.get()
        if self.linking_styles:
            return
        if self.book and self.book.origin and style == convert.ORIGINAL and self.epub_style_var.get() == EPUB_STYLE_APP:
            self.set_epub_style(EPUB_STYLE_ORIGINAL, self.style_last)
            self.set_linked({"style": style})
        self.style_last = style

    def epub_style_changed(self):
        if not self.linking_styles and self.book and self.book.origin:
            self.set_epub_style(self.epub_style_var.get(), self.style_var.get())

    def set_epub_style(self, chosen, style):
        """Pasa el EPUB abierto al diseño chosen, con lo que tenía en él (switch_epub_style). style: el estilo del que se
        deja. Se ve ya en la vista previa y en el editor, si está abierto."""
        editor = self.text_editor if self.text_editor is not None and not self.text_editor.closed else None
        if editor:
            editor.cancel_css_panel()  # su archivo es del diseño que se deja
        state = {**{name: self.fields()[name].get() for name in EPUB_DEFAULTS}, "style": style,
                 "css_overrides": self.book.css_overrides, "epub_looks": self.epub_looks}
        look = switch_epub_style(state, chosen, self.new_book_options())
        self.book.css_overrides, self.epub_looks = look.pop("css_overrides"), look.pop("epub_looks")
        self.set_linked(look)
        self.separator_before = self.separator_var.get()
        if editor:
            editor.epub_style_changed()
        self.update_preview()

    def new_book_options(self):
        """Opciones con las que abre un libro sin revisión ni serie: «Libros nuevos» sobre los valores de fábrica."""
        return book_options(self.factory, self.settings.get("defaults", {}))

    def save_settings(self):
        if not self.resting:  # detrás de otra pestaña, su tema puede ser el de antes
            self.settings["theme"] = self.theme_var.get()
        # Con dos ventanas, la que guardaba borraba lo que la otra había cambiado (Recientes, opciones, carpeta
        # vigilada): de lo que hay en disco se toma lo que esta no tocó desde que lo leyó
        base = getattr(self, "settings_base", None)
        try:
            disk = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")) if base is not None else None
        except (OSError, ValueError):
            disk = None
        if isinstance(disk, dict):
            for key, value in disk.items():
                if self.settings.get(key) == base.get(key) and value != base.get(key):
                    self.settings[key] = value
        try:
            sidefiles.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            sidefiles.write_json(sidefiles.SETTINGS, self.settings)
        except OSError:
            pass  # sin preferencias guardadas la próxima vez; nada más
        self.settings_base = json.loads(json.dumps(self.settings))

    def apply_profile(self):
        """El perfil fija las opciones que importan para ese lector (PROFILES)."""
        for name, value in PROFILES.get(self.profile_var.get(), {}).items():
            self.fields()[name].set(value)
        # La vista previa en el mismo aparato: «Perfil: Móvil» con la página de un e-reader de 6" no cuadraba
        self.sync_device()
        self.update_preview()
