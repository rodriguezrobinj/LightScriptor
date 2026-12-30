# Plan de implementación · Vista PDF en vivo y Diseño de impresión en LightScriptor

## 0. Contexto, coordinación y reglas de arquitectura

- **Repositorio raíz:** la carpeta principal
- **Worktree propio:** `.claude/worktrees/pdf-en-vivo`
- **Rama propia:** `feat/pdf-en-vivo` (creada desde `master` en revisión estable `78bab7b`, *«test: elige las pruebas de publicación al tocar su código»*)
- **Desarrollos concurrentes detectados (no modificados ni interferidos):**
  - `feat/hoja-de-ruta` (`.claude/worktrees/hoja-de-ruta`, HEAD `32fd0b4` + cambios sin confirmar): modifica `window.py`, `web.py`, `ribbon_tabs.py`, `fields.py`, `files.py`, `fidelity.py`, `tests/runner.py` y crea `lnc/sesion/render.py`, `lnc/motor/compare/`, `lnc/ventana/compare.py`, etc.
  - `feat/laboratorio-motores` (`.claude/worktrees/laboratorio-motores`, HEAD `78bab7b`): añade `benchmarks/` para evaluación y rendimiento de motores.
- **Estado de `lnc/sesion/render.py` en la base (`master` `78bab7b`):** no existe en `master` (solo en `feat/hoja-de-ruta`). Se diseña un servicio propio en `lnc/sesion/pdf_live.py` con interfaz compatible (`PdfLiveRenderer` / `PdfPageRequest` / `PdfRenderResult`) usando `multiprocessing` del repositorio (`lnc/sesion/work.py`), sin importar nada de otros worktrees.
- **Límites de arquitectura (`tests/test_architecture.py` y `CLAUDE.md`):**
  - `lnc/motor/` y `lnc/sesion/` **nunca importan PySide6 ni shiboken6**.
  - Solo `lnc/ventana/app/` importa `lnc.ventana.app`.
  - Ningún archivo nuevo supera `MAX_LINES = 900`; `lnc/editor/texteditor/window.py` no puede pasar de `996` líneas (actual: 983).
  - Todos los atributos `self.*` leídos en mixins de `TextEditor`, `App` y `Sheet` deben existir en la clase (`test_mixins_only_read_attributes_that_exist`).
  - Reutilización del editor (`app.spare_editor` / `test_editor_history.py`): widgets creados una vez en `_build()`, estado de sesión en `begin()`, reinicio completo en `reset_view()` y liberación en `_release_session_widgets()` / `on_destroy()`.
  - Identificadores en inglés; textos visibles, comentarios y documentación en español.

## Trazado de la arquitectura actual (editor → exportación PDF)

1. **Editor (`lnc/editor/texteditor/`):**
   - `window.py`: construye `self.sheet`, `self.code`, `self.side_tabs` (`Original`, opcionalmente `EPUB` y `Hoja web` si `webview.available()`, opcionalmente `Texto original` si hay originales guardados) y `self.view_tabs` (`Hoja`, `Código HTML`).
   - `chapter_session.py`: mantiene `self.pages[(start, end)]` (documentos `QTextDocument` por sección visitada), `self.renamed` (títulos renombrados), `self.shells` (cabeceras HTML), estilos con nombre (`named_styles()`) y `changes()` (parches para `convert.edit_section`).
   - `side_panel.py`: `chapter_epub()` ya clona `book` con copia superficial y aplica `convert.edit_section` solo al capítulo actual. Para la vista PDF fiel del libro entero debemos construir una **instantánea pura e independiente de todo el libro** incorporando **todas** las secciones visitadas/modificadas en `self.pages`, títulos renombrados/retipados, cabeceras `self.shells`, estilos con nombre, metadatos, filas incluidas/excluidas/separadores, plantilla y opciones PDF/EPUB actuales — sin mutar `self.app.book`, sin guardar revisión, sin crear versiones y sin tocar archivos del usuario.
2. **Exportación y opciones (`lnc/ventana/app/files.py`, `lnc/sesion/conversion.py`, `lnc/sesion/fields.py`):**
   - `generate_pdf()` llama a `prepare_output()` (que sí muta `self.book` y llama a `save_review()`) y construye `options = {**self.write_options(breaks), **_pdf_options(state)}`, luego ejecuta `_write_pdf` en proceso de trabajo.
   - **Punto compartido puro a extraer:** `lnc/sesion/pdf_snapshot.py` expondrá la preparación pura (`build_live_snapshot` / `prepare_pdf_options` / `apply_editor_changes`) reutilizable tanto por la vista previa en vivo como por la exportación, garantizando paridad de contenido y opciones sin efectos secundarios.
3. **Motor de composición (`lnc/motor/typeset/`):**
   - `spec.py`: `PageGeometry`, `RunningHeaderSpec`, `TypesetOptions`, `PDF_SIZES`, `PDF_NOTES`, `MODEL_SIZE`.
   - `composer.py`: `compose(book, chapters, options, folder, progress)` llama a `write_epub` (EPUB de paso), separa ilustraciones grandes a página completa (`Picture`), extrae notas al pie (`extract_notes`) y construye `TypesetDocument`.
   - `layout.py`: `mark()` etiqueta elementos y `lay_out()` genera `Segment` con `atoms`, `lines`, `anchors`, `links`, `readings`, `sizes`, `cells`.
   - `paginate.py`: `Paginator` (primera pasada → `PageMap(pages, places)`) y `Assembler` (segunda pasada → `pymupdf.Document`).
   - `pdf_compat.py`: `write_pdf` orquesta `compose` + `build_pdf` + guardado atómico.

## Diseño modular por fases (minimizando conflictos con ramas concurrentes)

### Módulos nuevos (propios de `feat/pdf-en-vivo`)

| Módulo | Capa | Responsabilidad |
|---|---|---|
| `lnc/motor/typeset/live_map.py` | motor | Extensión del mapa bidireccional: bloques de instantánea ↔ capítulos ↔ rangos de texto (UTF-16 / Python / transformaciones tipográficas) ↔ páginas y rectángulos en puntos PDF. |
| `lnc/motor/typeset/incremental.py` | motor | Planificador y caché de repaginación incremental con dependencias por sección/página, punto seguro de reanudación, invalidación global selectiva, muestra provisional y verificador frente a composición completa. |
| `lnc/motor/typeset/diagnostics.py` | motor | Motor de diagnóstico visual y tipográfico (desbordes, cortes, superposiciones, viudas/huérfanas, títulos aislados, espacios excesivos, imágenes deformadas, notas desplazadas, fuentes sustituidas, páginas vacías imprevistas). |
| `lnc/motor/typeset/compare.py` | motor | Alineación por contenido entre PDF original/referencia y PDF de salida (resiliente a inserciones de página), coincidencias verificadas, enlaces dudosos, corrección manual y mapas de diferencia/superposición. |
| `lnc/sesion/pdf_snapshot.py` | sesión | Instantánea inmutable e independiente del libro + cambios sin guardar del editor + opciones puras compartidas con la exportación. Remapeo seguro de índices/anclas al variar el número de bloques. |
| `lnc/sesion/pdf_live.py` | sesión | Gestor de procesos de trabajo dedicado (sin Qt) para composición completa/incremental y rasterizado de páginas/miniaturas a demanda, con directorios privados por sesión/revisión, cancelación, coalescencia, límites de memoria y compatibilidad Windows/PyInstaller. |
| `lnc/editor/texteditor/pdf_viewer.py` | editor | Widget visor nativo Qt: página individual, doble página, desplazamiento continuo, miniaturas virtualizadas, zoom 25–400 %, ajuste a página/ancho/tamaño físico, caché LRU acotada en bytes, escalado HiDPI, capas de resaltado y guías. |
| `lnc/editor/texteditor/pdf_preview.py` | editor | `PdfPreviewMixin`: pestaña «PDF» del panel lateral, barra compacta, estados accesibles, debounce configurable (300–800 ms), control de revisiones, sincronización bidireccional cursor↔PDF, ventana sincronizada/vistas simultáneas. |
| `lnc/editor/texteditor/pdf_options.py` | editor | Panel/diálogo de ajustes de maquetación PDF en vivo (papel, orientación, márgenes, espejo, encuadernación, tipografía, interlineado, guionado, cabeceras, pies, folios, inicio de capítulo, notas) con previsualizar/aplicar/cancelar/restaurar y validación. |
| `lnc/editor/texteditor/pdf_guides.py` | editor | Capa de guías tipográficas (área segura, caja de texto, márgenes, medianil, líneas base, sangrías, cabeceras, pies, límites de imágenes, reserva de notas) y panel navegable de incidencias integrado con el informe de calidad. |
| `lnc/editor/texteditor/pdf_compare.py` | editor | Vista de comparación Original/Referencia ↔ PDF de salida dentro del editor (paralela, desplazamiento vinculado, superposición, diferencias en rojo, corrección manual de correspondencia, selector de referencia para fuentes EPUB/Word). |
| `lnc/editor/texteditor/print_layout.py` | editor | `PrintLayoutMixin` y `PrintLayoutView`: pestaña «Diseño de impresión» junto a «Hoja» y «Código HTML». Edición directa sobre páginas compuestas reales delegando todas las mutaciones al `QTextDocument` único de `Sheet` vía mapa bidireccional, con selección multipágina, cursor real, IME, copiar/pegar con formato, deshacer/rehacer, notas, saltos y respaldo seguro de solo lectura. |

### Archivos compartidos y estrategia de reconciliación

| Archivo compartido | Cambio previsto en `feat/pdf-en-vivo` | Riesgo con `feat/hoja-de-ruta` | Reconciliación |
|---|---|---|---|
| `lnc/editor/texteditor/window.py` | Añadir `PdfPreviewMixin` y `PrintLayoutMixin`; delegar creación/estado/limpieza a métodos de esos mixins (<= 20 líneas netas, sin superar 996 líneas). | Alto (también editado en `hoja-de-ruta`). | Cambios acotados en bloques claramente marcados y delegados a submódulos propios. |
| `lnc/editor/texteditor/side_panel.py` | Identificar pestañas por clave (`tabData`) en lugar de índices fijos; delegar pestaña PDF. | Bajo/medio. | Conservar `WEB_TAB` exportado por compatibilidad y usar helpers `side_tab_index(key)`. |
| `lnc/editor/texteditor/web.py` | Usar `side_tab_index` y notificar cambios web a la vista previa PDF. | Medio. | Gancho de 2 líneas tras `take_web` / `web_typed`. |
| `lnc/editor/texteditor/settings.py` | Añadir `"PDF"` a `EDITOR_SIDES` y claves `editor_pdf_*` en `EDITOR_DEFAULTS`. | Bajo. | Solo adiciones en tuplas/diccionarios. |
| `lnc/sesion/fields.py` | Nuevos campos de maquetación PDF en `FIELD_DEFAULTS` y `CHOICES` (márgenes, orientación, papel personalizado, interlineado, etc.) con valores neutros compatibles hacia atrás. | Medio. | Adiciones puras con migración implícita por valores por defecto. |
| `lnc/sesion/conversion.py` | Extender `_pdf_options` con los nuevos campos compartidos. | Bajo. | Adiciones compatibles hacia atrás. |
| `lnc/ventana/app/files.py` | Reutilizar la preparación pura de opciones PDF sin cambiar la firma ni el comportamiento de `generate_pdf`. | Medio. | Cambio quirúrgico en `generate_pdf` / `fill_pdf_menu`. |
| `lnc/ventana/options.py` | Exponer nuevas opciones PDF y de editor (`editor_side` ya usa `EDITOR_SIDES`). | Bajo. | Adiciones en sección `PDF` y `Editor`. |
| `tests/runner.py` | Registrar módulos `test_pdf_live_*` en `MODULES` y `AREAS`. | Alto (siempre cambia en ramas). | Entrada agrupada al final de las secciones de editor/typeset. |

## Hitos por fase

1. **Fase 1 (Primer hito funcional):** Pestaña «PDF» en el panel lateral sin índices rígidos, instantánea pura con cambios sin guardar, composición en proceso separado con el motor real (`typeset`), renderizado PyMuPDF, barra compacta con estados accesibles, verificación de paridad con exportación normal.
2. **Fase 2:** Debounce configurable (300–800 ms), señales completas de edición/formato/estilos/imágenes/notas/tablas/metadatos/plantilla/opciones, control de generaciones y cancelación sin resultados antiguos ni procesos huérfanos.
3. **Fase 3:** Visor completo: página individual, doble página, continuo, miniaturas virtualizadas, zoom 25–400 %, ajuste a página/ancho/tamaño físico, HiDPI, caché LRU por bytes, preservación del punto de lectura.
4. **Fase 4:** Mapa bidireccional en `typeset` (bloques, texto visible, UTF-16/Python, ligaduras, furigana, bidi), cursor → PDF (desplazamiento mínimo + resaltado temporal + «Seguir cursor»), PDF → editor (coordenadas con zoom/rotación/doble página/DPI, notas, títulos, tablas, ilustraciones, cambio seguro de capítulo).
5. **Fase 5:** Repaginación incremental por dependencias y puntos seguros, vista provisional diferenciada, invalidación global cuando corresponda, verificación sistemática incremental vs. composición completa.
6. **Fase 6:** Ajustes de maquetación PDF en vivo compartidos con modelo, composición, exportación y persistencia; previsualizar/aplicar/cancelar/restaurar; validaciones geométricas; compatibilidad con modelos importados.
7. **Fase 7:** Capa independiente de guías tipográficas y diagnóstico visual/estructural navegable integrado con calidad, sin contaminar la exportación.
8. **Fase 8:** Comparación Original/Referencia ↔ PDF de salida alineada por contenido + vistas simultáneas (paneles ajustables / segunda ventana sincronizada).
9. **Fase 9:** Modo «Diseño de impresión» con edición directa sobre páginas reales compartiendo el único `QTextDocument` e historial de `Sheet`.
10. **Cierre:** Pruebas sintéticas (1, 10, 100, 500 páginas y entradas PDF/EPUB/DOCX/TXT/MD), banco de rendimiento con métricas detalladas, compilación `.exe` sin colisión, suite completa, Ruff, `git diff --check`, actualización de README/ayuda/atajos y capturas con libro de demostración.
