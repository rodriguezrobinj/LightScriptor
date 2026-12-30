# Avance · Vista PDF en vivo y Diseño de impresión (`feat/pdf-en-vivo`)

## Identidad del árbol de trabajo

- **Rama:** `feat/pdf-en-vivo` (sin confirmar; sin merge/push/PR hasta autorización expresa)
- **Worktree:** `.claude/worktrees/pdf-en-vivo`
- **Revisión base:** `78bab7b` (`master`)
- **Fecha de cierre de verificación:** 2026-12-30
- **Binario verificado (corresponde a esta rama y revisión final):** `dist/LightScriptor/LightScriptor.exe` (`chromium: codigo=0 ok 1`, `arranque: ventana=True segundos=0 quedaban=0`, huella sellada en `dist/LightScriptor.huella`)
- **Estado de `lnc/sesion/render.py` y `lnc/motor/compare/` en la base (`78bab7b`):** ausentes en `master` (presentes solo en el worktree concurrente `feat/hoja-de-ruta`). Se implementaron servicios propios compatibles (`lnc/sesion/pdf_live.py` y `lnc/motor/typeset/compare.py`) sin importar nada de otros worktrees.

## Estado final por fase

| Fase | Estado | Resumen y archivos clave | Evidencia verificada | Límites documentados |
|---|---|---|---|---|
| 0. Preparación segura y coordinación | **verificado** | Worktree propio desde `78bab7b`, reglas y límites revisados, sin interferir con `feat/hoja-de-ruta` ni `feat/laboratorio-motores`. `docs/plan-pdf-en-vivo.md`, `docs/avance-pdf-en-vivo.md`. | `git worktree list`, `test_architecture` (4/4 OK). | Reconciliación pendiente con `lnc/sesion/render.py` y `lnc/motor/compare/` cuando `feat/hoja-de-ruta` entre a `master`. |
| 1. Pestaña PDF y primera vista fiel | **verificado** | Instantánea pura (`lnc/sesion/pdf_snapshot.py`), proceso dedicado (`lnc/sesion/pdf_live.py`), visor nativo Qt (`pdf_surface.py`, `pdf_viewer.py`), `PdfPreviewMixin` (`pdf_preview.py`), pestañas por clave lógica (`tabData`) en `side_panel.py`/`web.py`/`source_text.py`/`design.py`, preparación compartida en `files.py`. | `test_pdf_live_snapshot_isolation_and_export_parity`, `test_pdf_live_unsaved_edit_undo_and_discard`, `test_pdf_live_incomplete_html_keeps_last_valid_view`, `test_pdf_live_all_source_formats_and_empty_structure`, `test_side_panels_fit_their_tabs_and_keep_a_margin`. | Con HTML transitoriamente roto en *Código HTML* conserva la última vista válida con aviso no modal hasta corregir las etiquetas. |
| 2. Actualización automática y concurrencia | **verificado** | Debounce configurable `300–800 ms` (500 ms por defecto), botón `Auto` y `Actualizar`, coalescencia en el trabajador, descarte estricto por `(session_id, book_id, job_id, doc_rev)`, deduplicación en disco de recursos binarios, recuperación ante fallo del proceso sin huérfanos. | `test_pdf_live_concurrency_slow_A_fast_B_book_switch_and_crash`, pruebas de cierre/reutilización (`test_editor_history`). | Un reinicio completo tras caída del trabajador pierde la caché incremental en memoria y recompone la siguiente revisión de cero. |
| 3. Visor, zoom y navegación | **verificado** | Modos individual, doble página (portada sola + pares 1-2, 3-4…), continuo, miniaturas virtualizadas, zoom 25–400 %, ajustar ancho/página/tamaño real con aviso DPI, teclado y `Ctrl+rueda`, HiDPI `devicePixelRatioF()`, caché LRU de imágenes (64 MB) independiente de composición. | `test_pdf_live_viewer_modes_zoom_navigation_and_lru_cache`, latencia de navegación cacheada mediana 5,42 ms (p95 35,94 ms). | El «Tamaño real» depende del DPI físico que informe el monitor a Windows; si el dato no es fiable usa 96 ppp y avisa. |
| 4. Sincronización bidireccional con el editor | **verificado** | Extensión del mapa real (`layout.py`, `composer.py`, `paginate.py`, `lnc/motor/typeset/live_map.py`) con `BlockFragment`, `LineBox`, UTF-16/Python, ligaduras, guionado, entidades, emojis, furigana y bidi; `pdf_sync.py` en ambos sentidos con guardia anti-ciclos, IME/selección, elementos generados y editores especializados. | `test_pdf_live_unicode_utf16_ligatures_and_bidi_alignment`, `test_pdf_live_bidirectional_sync_identical_split_note_and_image`. | En bloques complejos (tablas, recuadros, imágenes y notas) la precisión es por bloque y así se indica sin seleccionar un carácter arbitrario. |
| 5. Repaginación incremental con garantía de fidelidad | **verificado** | `lnc/motor/typeset/incremental.py`: separación de dominios (geometría, estilos/fuentes, metadatos, secciones, índice), ensamblado incremental real (`_assemble_incremental`), reutilización en `LivePageMap` y diagnósticos, muestra provisional para libros `>= 180` bloques y verificador sistemático `verify_incremental_vs_full`. | `test_pdf_live_incremental_fidelity_and_edge_transitions`, banco 1–500 págs. con `incremental_verified_ok=True` y similitud visual `100,0 %`. | En libros de 100 y 500 págs. la recomposición local verificada tarda ~2,3 s y ~6,9 s en una CPU móvil de 4 núcleos (ver límites de rendimiento abajo). |
| 6. Ajustes de maquetación en vivo | **verificado** | Modelo compartido extendido (`spec.py`, `paginate.py`, `fields.py`, `conversion.py`, `versions.py`, `settings.py`, `options.py`) + diálogo en vivo `pdf_options.py`: A4/A5/A6/B5/B6/Bunkobon/5×8″/e-reader/Personalizado/Como el modelo, orientación, márgenes, encuadernación, espejo, interlineado, fuente, tamaño, guionado, cabeceras, pies, folio, recto y notas; validación con corrección automática, previsualizar/aplicar/cancelar/deshacer/restaurar y aviso de cambios sin aplicar. | `test_pdf_live_options_preview_apply_cancel_undo_and_export_parity`, `test_review_field_lists_agree`, `test_pdf_typeset`. | Al usar fuentes con ligaduras subconjuntadas (ej. `fi` en Literata), MuPDF puede extraer un glifo alternativo en texto plano; el aspecto visual coincide al 100 %. |
| 7. Guías y diagnóstico visual | **verificado** | `lnc/motor/typeset/diagnostics.py` y `pdf_guides.py`: 10 guías conmutables no destructivas con icono, estilo de trazo, etiqueta y descripción accesible; detector de desbordes, cortes, superposiciones, viudas/huérfanas, títulos aislados, espacios excesivos, imágenes deformadas, notas desplazadas, fuentes sustituidas y blancos imprevistos (excluyendo blancos recto deliberados); navegación a bloque editable e integración con Calidad y Publicación. | `test_pdf_live_guides_and_diagnostics_healthy_vs_issues_and_export_purity`. | Las heurísticas (superposiciones leves, espacios excesivos, viudas/huérfanas) se etiquetan explícitamente como *Sospecha* para revisión manual. |
| 8. Comparación con el original y vistas simultáneas | **verificado** | `lnc/motor/typeset/compare.py` y `pdf_compare.py`: alineación por contenido mediante programación dinámica monótona (resiliente a inserciones de página), clasificación verificada/dudosa/insertada/faltante/manual, corrección manual de emparejamiento, vista paralela/superposición/diferencias en rojo con `lnc.motor.fidelity`, soporte de fuentes sin PDF original con selector de referencia y paneles simultáneos ajustables `Editor + EPUB + PDF` en pantallas anchas + ventana sincronizada. | `test_pdf_live_compare_shifted_pagination_manual_link_and_epub_source`. | Si no existe `lnc/motor/compare/` en la base (`78bab7b`), se usa el alineador propio sobre `fidelity`; al fusionar con `feat/hoja-de-ruta` convendrá unificar adaptadores. |
| 9. Edición directa en Diseño de impresión | **verificado** | `lnc/editor/texteditor/print_layout.py` + integración en `code_view.py`, `view_toggles.py`, `window.py`: tercera pestaña *Diseño de impresión* sobre el único `QTextDocument` de `Sheet` (sin segunda copia editable), páginas compuestas reales, cursor parpadeante, selección multipágina, teclado, cortar/copiar/pegar con formato, deshacer/rehacer, IME, notas, saltos, menús de objetos complejos y modo solo lectura seguro mientras falte el mapa de la revisión actual. | `test_pdf_live_print_layout_direct_edit_reflow_format_note_undo_and_readonly`, capturas reales en tema claro y oscuro sin fallos. | Durante los ~400–800 ms entre una tecla y la llegada del PDF recompuesto, el cursor y la selección reflejan la posición lógica y las páginas se refrescan en cuanto concluye el trabajador (sin remaquetar síncronamente en el hilo Qt). |

## Mediciones reales de rendimiento y memoria

**Equipo de prueba:** Windows 10 (64 bits, `10.0.19045`), Python `3.14.7`, Intel Core (4 núcleos lógicos, `Family 6 Model 142 Stepping 9`), papel `A5` con portada, tabla, notas al pie, imagen grande, cabeceras corrientes y márgenes espejo (salvo 1 pág., hoja simple).

### Latencia interactiva y navegación (objetivos cumplidos)

| Operación | Objetivo | Mediana medida | Percentil 95 | Resultado |
|---|---:|---:|---:|---|
| Latencia de entrada por tecla en el editor (con PDF en vivo activo) | < 50 ms | **17,59 ms** | **41,73 ms** | Cumple (mediana y p95) |
| Navegación a página ya almacenada en caché LRU | < 100 ms | **5,42 ms** | **35,94 ms** | Cumple (mediana y p95) |
| Rasterizado de página visible en proceso de trabajo (escala 1,5×) | — | **23,3–24,9 ms** | **23,4–34,1 ms** | Instantáneo |
| Resultados antiguos visibles sobre revisiones recientes | 0 | **0** | **0** | Cumple |
| Pérdidas de contenido / alteraciones involuntarias | 0 | **0** | **0** | Cumple |

### Composición y repaginación por tamaño de libro (sin espera de debounce; sumarle 500 ms por defecto desde última tecla)

| Libro sintético | Págs. reales | Frío total (ms) | Local cálido: captura (ms) | Serializ. (ms) | Cola (ms) | `compose` (ms) | `build` inc. (ms) | `save` + mapa (ms) | Total worker med / p95 (ms) | Fin a fin med / p95 (ms) | Págs. recalculadas | Memoria pico worker / main | Verificación inc. vs. full |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 pág. (5 pasadas) | 2 | 3.732 | 1,06 | 1,49 | 0,35 | 44,5 | 314,9 | 35,6 | **399 / 416** | **438 / 450** | 2 / 2 | 115 / 106 MB | OK · 100,0 % |
| 10 págs. (5 pasadas) | 12 | 4.645 | 2,17 | 2,09 | 0,33 | 307,0 | 925,8 | 395,4 | **1.652 / 1.718** | **1.729 / 1.794** | 6 / 12 | 138 / 139 MB | OK · 100,0 % |
| 100 págs. (3 pasadas) | 98 | 14.831 | 11,37 | 5,68 | 0,48 | 355,2 | 1.131,0 | 553,4 | **2.282 / 2.606** | **2.878 / 3.084** | 9 / 98 | 268 / 354 MB | OK · 100,0 % |
| 500 págs. (2 pasadas) | 483 | 82.312 | 61,27 | 30,63 | 0,40 | 987,0 | 2.722,7 | 1.272,4 | **6.909 / 7.556** | **9.374 / 10.044** | 14 / 483 | 937 / 1.361 MB | OK · 100,0 % |

- **Muestra provisional rápida en 500 págs. (`compose_provisional_chapter`, 12 págs. del capítulo activo):** `[3098,7, 1807,5, 1608,0] ms` (mediana **1.807,5 ms**), claramente etiquetada como *Vista provisional* hasta que llega el libro verificado.
- **Análisis honesto frente a los objetivos de 500 ms (recomposición local) y 1 s (presentación visible):**
  - En libros de **1–2 páginas** ambos objetivos se cumplen (**399 ms** de recomposición local y **438 ms** fin a fin sin debounce; **938 ms** incluyendo debounce de 500 ms).
  - En libros de **10, 100 y 500 páginas**, la optimización incremental redujo el tiempo local entre **7× (100 págs.)** y **14×–24× en maquetado/guardado (500 págs.)** manteniendo **100,0 % de fidelidad exacta**, pero el coste residual sigue por encima de 500 ms / 1 s en esta CPU móvil de 4 núcleos debido a tres factores reales del motor actual:
    1. `compose()` escribe el EPUB intermedio completo (`write_epub` de todos los capítulos, ~355 ms en 100 págs., ~987 ms en 500 págs.). *Alternativa:* parchear solo el XHTML del capítulo cambiado en el EPUB de paso (ahorraría ~300–800 ms, a costa de acoplarse a los detalles internos de `epub_output.py` y `faithful/writer.py`).
    2. `chrome.trim_fonts()` (`fontTools.subset` en Python puro) sobre el PDF sucio + `insert_pdf()` de 469 páginas en 500 págs. (~1,1 s en 100 págs., ~2,7 s en 500 págs.). *Alternativa:* omitir `trim_fonts` en vista previa temporal cuando no haya versalitas/ligaduras sensibles y mantener la caché en disco por páginas sueltas (ahorraría ~600–1.500 ms, con el riesgo de pequeñas diferencias en `get_text()` de fuentes subconjuntadas).
    3. En 500 págs., serializar `LivePageMap` completo de 483 páginas con cajas de cada carácter por IPC añade ~2,4 s de transferencia y ~937 MB pico en el trabajador. *Alternativa:* transmitir `LivePageMap` solo de las páginas del capítulo visible y bajo demanda para el resto (ahorraría ~2 s y ~400 MB en libros de 500–1.000 págs.).
  - Por el límite de memoria observado en 500 págs. (~937 MB trabajador + ~1.361 MB proceso de prueba), el ensayo de 1.000 págs. en una máquina con 4 núcleos resulta poco práctico sin carga diferida por capítulo de `LivePageMap` y queda documentado como limitación para libros ultragrandes.

## Evidencia de pruebas y verificación

- **Pruebas nuevas y arquitectura (`--solo test_architecture,test_pdf_live,test_pdf_live_modes`):** **17/17 OK**.
- **Suite completa (`test_convert.py` + `test_convert.py --si-hace-falta` + verificación de los 2 últimos fallos corregidos):** **1.711 / 1.711 pruebas en verde** (888 + 821 + 2 de reutilización tras el arreglo de 2 caracteres en `window.py`; 0 regresiones en Original, EPUB, Hoja web, Texto original, opciones ni exportación).
- **Análisis estático (`ruff==0.14.10`, `ruff check .`):** `All checks passed!`.
- **Formato Git (`git diff --check`):** limpio (código 0).
- **Verificación visual en ventana real (`ver.py`, claro y oscuro, libro demo «El Archivista de Lunaria»):** 0 fallos, 0 avisos de contraste o texto cortado en los controles nuevos; 4 capturas generadas y revisadas en `docs/capturas/{editor-pdf,diseno-impresion}-{claro,oscuro}.png`.
- **Compilación `.exe` (`construir.py`):** `build: 643 s`, `chromium: codigo=0 ok 1`, `arranque: ventana=True segundos=0 quedaban=0`, huella sellada coincidente con el código final.

## Riesgos de integración con las ramas concurrentes

1. **`feat/hoja-de-ruta`** (`.claude/worktrees/hoja-de-ruta`):
   - Archivos compartidos con probabilidad alta de conflicto: `lnc/editor/texteditor/window.py`, `lnc/editor/texteditor/web.py`, `lnc/sesion/fields.py`, `lnc/ventana/app/files.py`, `lnc/ventana/options.py`, `tests/runner.py`.
   - Solapamiento conceptual: `feat/hoja-de-ruta` introduce `lnc/sesion/render.py` y `lnc/motor/compare/`. Al reconciliar en `master`, se recomienda conservar las adiciones por clave (`tabData`, `FIELD_DEFAULTS`, `prepare_pdf_options`, módulos nuevos en `lnc/editor/texteditor/pdf_*.py` y `print_layout.py`) y opcionalmente delegar el trabajador de `pdf_live.py` o la comparación de `pdf_compare.py` a esos módulos tras comprobar paridad.
2. **`feat/laboratorio-motores`** (`.claude/worktrees/laboratorio-motores`):
   - Riesgo muy bajo: trabaja en `benchmarks/` y estabilización de motores. Solo comprobar al integrar que las firmas ampliadas de `layout.py` (`block_ids=None`), `composer.py` (`block_index`, `note_owners`) y `spec.py` (`TypesetOptions.from_options`) se mantengan retrocompatibles (todos los argumentos nuevos tienen valores por defecto).
