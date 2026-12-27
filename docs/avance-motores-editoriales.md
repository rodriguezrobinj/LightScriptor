# Avance de los motores editoriales

Documento vivo para reanudar el trabajo. Plan: `docs/plan-motores-editoriales.md`. Auditoría:
`docs/auditoria-motores-2026-12-27.md`.

## Entorno

- Árbol propio: `.claude/worktrees/motores-editoriales`, rama `feat/motores-editoriales`, base `83981c9`. Todo queda
  **sin confirmar**. `origin/master` avanzó a `bdc1ea5` (editor CSS): el cambio propio aplica limpio sobre él
  (`git apply --check` en una copia exportada).
- Windows 10, 4 procesadores lógicos, Python 3.14 del `.venv` principal. Otras sesiones corren pruebas a la vez: las
  medidas de tiempo son medianas y dicen cuándo el equipo estaba cargado.
- Pruebas: `../../../.venv/Scripts/python.exe test_convert.py --solo "patrón,patrón" [--paralelo N]`.

## Rutas de otras sesiones (no se tocan aquí), 2026-12-27 14:35

| Sesión | Rutas ocupadas que nos afectan | Efecto |
|---|---|---|
| Traducción por lotes (`traduccion-ia`, sin confirmar) | `lnc/motor/translate/**`, `lnc/{ventana,sesion}/translation/**`, `lnc/motor/series/{__init__,canon,catalog,model,sync,cards}.py`, `lnc/sesion/{fields,review,series,work}.py`, `lnc/util/sidefiles.py`, `lnc/qt/theme.py`, `lnc/ventana/app/{core,editing,files,help,metadata,review}.py`, `lnc/ventana/versions.py`, `lnc/editor/texteditor/assistant.py`, `tests/runner.py`, `tests/test_series_engine.py`, `tests/test_translation*.py`, `tests/test_logging_and_workers.py` | `test_logging_and_workers.py` se junta solo. `lnc/sesion/series.py` lo cambian los dos: un choque de texto, sin contradicción. Se quedan las dos partes (su `to_translate()` va justo antes de `def sync`, donde aquí están `_master` y `_source`). |
| Tablas del EPUB (`epub-tablas-css`, base `bdc1ea5`, sin confirmar) | `lnc/editor/**`, `lnc/motor/convert/elements.py`, `lnc/motor/faithful/{__init__,markup,reader}.py`, `lnc/ventana/app/files.py`, `tests/{test_architecture,test_faithful_epub}.py` | `faithful/markup.py` y `test_faithful_epub.py` los cambian los dos: se juntan solos (`git merge-file`). |

## Estado por fase

| Fase | IDs | Estado |
|---|---|---|
| P0 | | hecho |
| P1 | E1 | corregido y probado |
| P2 | S1, S2 | S2 corregido. S1 corregido en el motor y la línea de órdenes; **la ventana está pendiente de integrar** (`review.py`, ocupado) |
| P3 | G1 | corregido y probado |
| P4 | G2 | corregido y probado |
| P5 | C1 | corregido y probado |
| P6 | A1, A2, U1 | corregidos y probados |
| P7 | C2, F1, T1 | corregidos y probados; falta la «Muestra» del panel CSS (`css_sample.py`, ocupado) |
| P8 | D1, D2 | corregidos y probados |
| P9 | Q1, Q2 | corregidos y probados |
| P10 | C3 | corregido: la medición sacó un caso lento de verdad |
| P11 | M1, M2 | corregidos y probados |
| P12 | | hecho, salvo lo que espera a las otras sesiones |

## Cierre (P12), 2026-12-27 14:50

| Paso | Resultado |
|---|---|
| Regresión con novelas: 23 libros, 5.674 páginas, 17 revisiones, copias aisladas; `origin/master` contra lo mismo con este trabajo | los 23 EPUB con el mismo contenido y el informe idéntico (1.173 líneas) |
| Ventana en pantalla real, con el código final sobre `origin/master` | 0 fallos: vista previa, «No», aplicar, deshacer, aviso de «Mejorar ilustraciones», EPUB |
| `.exe` (14:37) desde este árbol | Chromium bien, abre en 2 s, no deja procesos. No lleva `bdc1ea5` (editor), que no está en la rama |
| Suite completa | 1.593 pruebas en verde con el código final. La primera pasada dio 1 `FAIL`, el reloj del caso nuevo de C3 (ver C3) |
| Ruff y `git diff --check` | limpios |

- **Fallo propio encontrado aquí.** `test_cli_profiles_adapt_the_css`: `_write_book_epub` leía el peso del EPUB aunque no
  hubiera límite. Corregido en `lnc/sesion/conversion.py`: solo lo lee si hay límite.
- **Después de empezar la regresión** cambiaron `convert/model.py` (un comentario y un campo), `online_metadata.py`,
  `series/changes.py`, `sesion/{conversion,series}.py` y un comentario de `pdf_layout.py`. Nada de eso toca el análisis ni
  lo que se escribe en el EPUB; lo cubre la suite.
- **En `dist/`** quedan `LightScriptor-traduccion` y `LightScriptor-tablas-epub`, de las otras sesiones. No se borran.

## Pendiente de integrar

`docs/pendiente-integracion-motores/`: parches hechos y probados sobre una copia de `origin/master` con este trabajo
encima. Se aplican con `git apply` cuando las otras sesiones publiquen. Ver su `LEEME.md`.

## Registro por apartado

### E1 · Publicación de HTML y Markdown — corregido

- **Hipótesis.** Reexportar escribe las ilustraciones encima de las anteriores antes de sustituir el documento.
- **Prueba inicial.** `test_failed_reexport_keeps_the_pictures_of_the_previous_one` fallaba en la base: el documento
  viejo se quedaba con imágenes nuevas. `test_two_exports_to_the_same_file_do_not_mix` fallaba: dos escritores a la vez.
- **Acción.** `lnc/motor/export/files.py`: una ilustración nunca pisa a otra. Conserva su nombre si está libre o ya
  tiene esos datos; si no, lleva el resumen de su contenido. El documento se sustituye al final. Después se quitan solo
  las propias que citaba la versión anterior y ya no cita ningún documento de la carpeta. Un candado por destino, en
  `%TEMP%`, rechaza una segunda exportación simultánea. El temporal lleva el número de proceso, y «Cancelar» solo borra
  el suyo (`lnc/ventana/app/workers.py`). `lnc/sesion/paths.py` quita ese número del nombre en los mensajes.
- **Riesgo residual.** Las ilustraciones con el nombre de siempre (sin resumen) que dejan de usarse no se borran: el
  usuario pudo retocarlas. Un documento de otra carpeta que cite esta no se tiene en cuenta.

### S1 · La revisión es del libro entero — motor corregido, ventana pendiente

- **Hipótesis.** La huella mira el tamaño y los últimos 64 KB: otra edición igual de larga hereda las correcciones.
- **Prueba inicial.** `test_review_belongs_to_the_whole_original` fallaba: dos PDF distintos con el mismo final daban la
  misma revisión. `test_original_replaced_while_it_is_read_is_refused` fallaba: el archivo cambiado a media lectura.
- **Acción.** `lnc/motor/series/files.py`: `identity` (SHA-256 de todo el original), `source_match` (comprobado, sin
  comprobar, otro). `lnc/sesion/conversion.py` calcula la identidad al analizar y la deja en `Book.source_id`.
- **Compatibilidad.** Una revisión de antes, sin identidad, sigue valiendo como «sin comprobar» y se apunta en el registro.
- **Medida.** 100 MB, 0,7 s; el resumen se recuerda mientras el archivo no cambie.

### S2 · Cambios de toda la serie — corregido

- **Hipótesis.** Un fallo a mitad de «Aplicar a la serie» deja unos tomos cambiados y otros no, sin decir cuáles.
- **Acción.** `lnc/motor/series/changes.py` (nuevo) apunta en un diario cómo estaba cada tomo, además de su `.bak`.
  `lnc/sesion/series.py`, `lnc/ventana/{series_check,app/library}.py`: vista previa, motivo por tomo y «Deshacer», que no
  pisa lo que se tocó después. Si el origen cambia tras la vista previa, no se copia nada.
- **Corte a mitad.** Si el programa muere entre escribir una revisión y apuntarlo, el siguiente cambio marca su EPUB como
  desfasado. Esa revisión no se ofrece para deshacer, porque no se sabe si el usuario la cambió después; su `.bak` queda.
- **Pruebas.** Las dos `test_series_change_*` de `tests/test_sesion.py`.

### G1, G2 · Gramática — corregidos

- **G1.** Los párrafos se trocean por oraciones y las posiciones UTF-16 de LanguageTool vuelven al párrafo entero.
- **G2.** Un fallo a mitad conserva los avisos recibidos y dice qué capítulos faltan.
- **Medida** (LanguageTool simulado). 10.000 párrafos: 1,20 a 1,55 s. 50.000: 12,8 a 18,8 s. Un párrafo larguísimo: 1,59 a
  0,52 s. El coste de más es comprobar cada posición.
- **Sin comprobar.** Un servidor LanguageTool real: el encargo lo excluye.

### C1 · OCR reanudable — corregido

- **Acción.** `lnc/util/unitstore.py` (nuevo) guarda cada página leída con su resumen y un renombrado atómico; al repetir
  se sigue por donde iba y una unidad dañada se vuelve a hacer. Las páginas que el OCR no pudo leer se avisan en el
  informe de calidad, en la línea de órdenes y no se recuerda ese análisis.

### U1 · Mejorar ilustraciones — corregido

- **Acción.** `lnc/motor/upscale.py`: una imagen que falla no tira las demás; se comprueban el tamaño y la transparencia de
  cada resultado; para ante un fallo general o dos esperas agotadas seguidas, sin perder lo hecho. La ventana ofrece las
  buenas y pregunta si reintenta solo las que fallaron.
- **Medida** con el programa real e imágenes sintéticas. Pequeñas: 12 s cada una; tres en una carpeta, 15 s. Grandes: 9,5 s
  frente a 9,1 s. No se adoptan carpetas: con ellas no se sabe cuál falló.

### A1, A2 · Peso de las imágenes — corregidos

- **Acción.** `lnc/motor/artwork/budget.py`: también mira la portada; las dañadas se avisan y no paran el libro; no guarda en
  memoria todas las pruebas de compresión. El límite se compara con el EPUB ya cerrado. `check_epub` avisa de cada imagen
  que no se puede abrir.
- **Decisión.** El límite no es estricto: si ni con las imágenes al mínimo se llega, el libro se escribe y se avisa.
- **Medida** (memoria de más, compresión simulada, mismas compresiones y mismo resultado). 300 imágenes de 1 MB: 538 a
  379 MB (80 %), 369 a 229 (50 %), 276 a 155 (30 %).

### C2, F1, T1 · Rutas dentro del EPUB — corregidos

- **Acción.** `lnc/motor/convert/epub_paths.py` (nuevo) es la única regla: separa consulta y ancla, y decodifica una vez.
  La usan el comprobador, el EPUB fiel, el PDF compuesto y el aviso de enlaces rotos. El PDF ya no pierde la hoja enlazada
  como `style.css?v=1`, y avisa si falta.
- **Pruebas.** `test_epub_links_mean_the_same_to_every_part_of_the_app`, `test_pdf_keeps_the_styles_of_a_sheet_linked_with_a_query`.

### D1, D2 · CSS de diseño — corregidos

- **Acción.** `p::first-letter, img { float:left }` separa solo la capitular. `rgba()` se cambia solo donde es un color.
- **Medida.** Las 196 hojas de la galería salen idénticas byte a byte a las de la base, y degradarlas dos veces no cambia nada.

### Q1, Q2 · Informe de calidad — corregidos

- **Acción.** El informe mira los capítulos que entran en el libro. Cambiar el diccionario propio lo rehace. La memoria de
  resultados, al llenarse, tira una entrada sí y otra no en vez de todas.
- **Medida.** 500 títulos: 86 a 59 ms. 2.000 títulos: 601 a 212 ms. Con un solo capítulo activo, 2.000 avisos falsos de
  «corto» a 0. Repetir el informe con la memoria desbordada: 3,79 a 2,37 s.
- **Cubierto sin cambio.** Aceptar patrones: ya existen la lista de ignorados, las palabras propias y los niveles.

### C3 · Trazos del PDF — corregido

- **Hipótesis del plan.** Solo medir. La prueba de 300 ms usa trazos cortos y separados, y esos van bien.
- **Medición.** Con trazos largos cada uno volvía a compararse con el mismo vecino cada 3 pt. Tiempo de procesador en una
  trama cruzada de 600 x 600 pt, sin otra carga: 600 rayas, 1,2 s; 2.000 rayas, 6,7 s, en una sola página.
- **Acción.** `pdf_layout._stroke_groups` barre la página en una dirección y compara cada trazo solo con los que siguen a
  su altura. 600 rayas: 0,09 s. 2.000 rayas: 1,1 s.
- **Igualdad.** 3.000 casos al azar (38.270 grupos, con segmentos sin área): mismos grupos y mismo orden que la base.
- **Prueba.** `test_pdf_frames_many_separate_strokes_are_fast` añade 600 rayas cruzadas con el mismo límite de 300 ms. Falla con el
  código viejo. Ese caso mide tiempo de procesador, el mejor de tres: en la suite, con cuatro procesos, el de reloj dio
  0,58 s sin que el código tuviera la culpa. El caso anterior sigue igual. No se tocó ningún umbral de párrafos.

### M1, M2 · Catálogos — corregidos

- **M1.** Solo vale un identificador de tipo ISBN con su cifra de control. Con ISBN de varias ediciones se deja vacío.
- **M2.** La fecha conserva su precisión (`2024-09`) hasta el EPUB y al releerlo; lo imposible se recorta sin inventar.
- **Además.** Cada respuesta se recuerda un día en la carpeta de datos, sin la clave del usuario. Un fallo o algo que no es
  una ficha no se recuerda y se dice con otro motivo.
- **Cubierto sin cambio.** «Rellenar» ya respetaba lo escrito a mano.
- **Sin comprobar.** Los catálogos reales: el encargo pide simularlos.

## Datos guardados, vuelta atrás y recuperación

| Qué se guarda | Dónde | Si se vuelve a la versión anterior | Si se borra |
|---|---|---|---|
| Resumen del original (`source_id`) en la revisión | `<libro>.lnepub.json` | Lo ignora y, al guardar, lo quita: la revisión vuelve a comprobarse solo por tamaño y final | No se borra |
| Diario de cambios de serie (10 últimos) | `cambios de series/` en la carpeta de datos | Lo ignora. Los `.bak` de siempre siguen junto a cada revisión | Se pierde «Deshacer el último cambio» |
| Páginas leídas con OCR e ilustraciones mejoradas (8 trabajos, 500 MB) | `a medias/` en la carpeta de datos | Lo ignora | Se vuelven a hacer |
| Respuestas de catálogos (un día) | `catálogos/` en la carpeta de datos | Lo ignora | Se vuelven a pedir |
| Análisis guardados | `analisis/` | Su clave lleva la versión del motor: cada versión usa los suyos | Se vuelven a hacer |

- **Migración.** No hay ninguna obligatoria. Las revisiones, versiones y cachés de antes se leen tal cual; el primer
  análisis de cada libro se repite, como con cualquier cambio del motor.
- **Revertir este trabajo.** Nada está confirmado: basta con no integrar la rama. Tras integrarla, un `git revert` de su
  confirmación deja la app como estaba, y los datos nuevos se ignoran según la tabla.
- **Recuperar una revisión** tras un cambio de serie: «Deshacer el último cambio…» o, a mano, el `.bak` junto al libro.

## Riesgos que quedan

- Hasta aplicar `1-revision-ventana.patch`, lo guardado desde la ventana no lleva el resumen del original.
- LanguageTool, Google Books, Open Library y RanobeDB solo se han probado simulados. Real-ESRGAN, de verdad, con imágenes
  sintéticas.
- El límite de peso no es estricto: si no se alcanza, el EPUB se escribe con un aviso.
- Una caché de gramática de antes puede traer un párrafo revisado a medias por falta de tiempo del servidor. Se conserva,
  para no perder sus avisos: se vuelve a revisar cuando cambia el texto.
- Un corte en los 5 segundos siguientes a generar un EPUB, justo entre escribir una revisión y marcarlo, lo deja como «al
  día» hasta el siguiente cambio de serie.

## Notas para `.claude/modulos/` al integrar

- `motor.md`: un href del EPUB se resuelve solo con `convert/epub_paths.py`. Un cambio en varios tomos pasa por
  `series/changes.py`, con su candado por tomo. Un trabajo largo por unidades usa `util/unitstore.py`: su clave lleva todo lo
  que cambia el resultado. Una ilustración exportada nunca pisa a otra.
- `pruebas.md`: `probar.py`, como `ver.py`, carga el código de la carpeta donde está, no el del árbol desde el que se lanza.

## Participación de los agentes

| Agente | Trabajo | Resultado |
|---|---|---|
| Codex `gpt-6.2-sol` high, `plan` | Crítica del diseño de E1, S1, S2, G1, G2, C1, U1 | 15 objeciones. Aceptadas y corregidas las tres de E1 (temporal compartido, nombre con resumen pisable, limpieza excesiva). Las demás entran en el diseño de cada fase. |
| OpenCode `big-pickle`, `plan` | Casos adversos y controles negativos | Se usan como lista de casos. Descartado D2-2 (él mismo lo reconoce como control) y E1-3 en lo que toca a las de nombre antiguo. |
| Antigravity `gemini-4-neon-high`, `plan` | Alcance y dependencias de cada regla de calidad | Tabla usada en P9. Señala además `links.py:47`, que ignora los capítulos activos. |
| Codex `gpt-6.2-sol` high, `plan`, entrega A (E1, S1, S2) | 10 objeciones | Aceptadas 8: copias en UTF-16, análisis guardado con la clave de otro archivo, archivo cambiado a mitad de un lote, origen cambiado tras la vista previa, cambio que solo fija el diseño, cambio imposible de deshacer que tapaba los anteriores, y dos de texto (libro abierto, corte a mitad). Rechazadas 2: el temporal con nuestro propio nombre y un archivo con la fecha falsificada. |
| Codex high, entrega B (G1, G2, C1, U1, A1, A2) | 8 objeciones y 1 nota | Aceptadas 5: transparencia que vuelve opaca, disco lleno al ampliar, imagen dañada en gris, mensaje del OCR sin sitio para guardar, portada PNG dañada. Rechazadas 4: borrar el trabajo activo (Windows actualiza la fecha de su carpeta con cada página), una palabra de 16.000 letras, los avisos de un párrafo a medias (se dice que falta y al repetir salen) y el aviso previo de una imagen dañada cuando el libro ya cabe (lo dice `check_epub`). |
| Codex high, entrega C (C2, F1, T1, D1, D2) | 8 objeciones | Aceptada 1: un enlace `preload` a `stylesheet.css` se tomaba por hoja de estilos. Las otras 7 piden CSS o nombres de archivo inválidos o que ningún libro trae. |
| Codex high, entrega D (Q1, Q2, C3, M1, M2) | 10 objeciones | Aceptadas 4: respuesta con forma equivocada recordada, clave repetida por el catálogo, limpieza de archivos ajenos, ISBN ambiguo de RanobeDB. Rechazadas 6: redondeo de 1e-17, años anteriores a 1000, un ISBN de 13 marcado como de 10, el `.dic` editado por fuera con el informe abierto, el texto marcado «Quitar» (el informe no lo recibe, ya era así) y el informe sin ningún capítulo. |
| Codex `gpt-6.2-sol` xhigh, `plan`, revisión final | 7 hallazgos | Aceptados 5: diseño fijado distinto del copiado, dos ventanas con el diario a la vez, revisión guardada con el original cambiado en el disco (en el parche 1), «Deshacer» sin devolver el diseño, respuesta de error recordada un día. Quedan 2 como riesgo escrito arriba: la caché de gramática de antes y el corte en los 5 segundos. |
| NotebookLM (3 cuadernos) | Escritura segura, enlaces EPUB, avisos de fallo parcial | Solo principios generales; el cuaderno de EPUB no cubre consultas ni codificación, que se contrastan con la norma de URL. |

Los tres trabajos avisaron de una rama nueva, `fix/epub-tablas-css`: la creó la sesión del editor CSS (mismo commit
`8f1add7`), no un agente.
