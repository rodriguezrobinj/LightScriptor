# Consolidación 10: avance

Estado del plan de `docs/prompt-claude-code-consolidacion-10.md`. Se actualiza al cerrar cada fase; con él se puede
reanudar el trabajo sin leer la conversación. Solo se marca como cumplido lo comprobado.

- **Rama**: `feat/consolidacion-10`, en `.claude/worktrees/consolidacion-10`. **Base**: `c38c65a` (`origin/master`).
- **Equipo**: Intel Core i5-7300U (2 núcleos, 4 hilos), 32 GB, Windows 10 Pro 19045, Python 3.14.
- **Laboratorio**: `%TEMP%/lightscriptor-c10` (fuera del repositorio). `base/` es una copia limpia de la base.
- **Sin commit, push ni PR** hasta que el usuario lo autorice.

## Resumen por fase

| Fase | Estado | Evidencia |
|---|---|---|
| 0. Línea base | Hecha | Tablas de abajo |
| 1. Pausas y memoria | Hecha | Deshacer y memoria, cumplidos; abrir el editor, −64 % en una tanda y −45 % en otra (objetivo, −50 %) |
| 2. Conversión | Hecha | 238 de 238 con dos semillas; 1584 casos sin ninguno roto |
| 3. Asistente | Hecha | Recorrido sin pantalla y en pantalla real; modo sencillo |
| 4. Serie de dos tomos | Hecha | 20 comprobaciones, EPUBCheck y Word |
| 5. Fallos y .exe | Hecha, menos el instalador | Fallos provocados y recorrido del .exe real, correctos |
| Validación | Hecha | Suite completa sin fallos y .exe construido con el mismo código |

## Fase 0. Línea base

Semilla 42017 en todos los motores del laboratorio (`benchmarks/`).

| Medida | Resultado en la base |
|---|---|
| Laboratorio estándar, 1584 casos | Conversión 158 de 158. Con fallos: traducción 31, párrafos 8, OCR 8, PDF 5, gramática 3. Bloqueados: 3 de OCR sin datos `eng`, `jpn` y `kor` |
| Conversión ampliada (`--cases 14`, 238 casos) | 2 fallos: `escaneo-epub.42017.12` y `vuelta-docx-pdf-docx.42017.12` |

## Cambios

| Problema reproducible | Cambio | Resultado |
|---|---|---|
| Una tabla partida entre dos páginas con una sola fila a un lado salía como tabla y recuadro (`vuelta-docx-pdf-docx.42017.12`) | `pdf_layout._grid_tables`, `pdf_tables._Table.match`, `pdf_input._read_book`: la fila suelta se une solo si sus columnas casan con la tabla vecina | El caso pasa; una celda suelta sigue siendo recuadro |
| El asistente aplicaba el gris y los 1400 píxeles de Kobo sin decirlo, y el resumen podía no coincidir con lo aplicado | `assistant.plan()`: una configuración final, la misma que se enseña y se aplica; lo marcado a mano manda y el perfil pasa a «Personalizado» | Pruebas en `tests/test_assistant.py` |
| Con el informe de calidad aún en cálculo, el asistente decía «Nada que revisar» y ya no enseñaba los avisos graves | `Assistant.follow` vuelve a leer el libro cuando el informe acaba; entretanto dice que se está haciendo | `test_assistant_waits_for_the_quality_report` |
| Al abrir el editor se contaban de nuevo las palabras de todo el libro y se rehacía la lista 5 veces | Recuento recordado por párrafo; `App.reviewed_count()` solo cuenta | Ver fase 1 |
| Tras deshacer, la clave del informe se calculaba 2 veces y los minutos de cada capítulo recorrían la lista entera | La clave se pasa a quien la necesita; los minutos se suman de atrás adelante | Ver fase 1 |
| Con un libro largo, el PDF guardaba en memoria el dibujo de todas sus páginas | Pasadas 400 páginas, `Paginator` suelta los dibujos de cada sección y `Assembler` la vuelve a maquetar al pintarla | Ver fase 1 |
| La ventana del editor se hacía entera al pedirla | Se hace por partes, en ratos libres, 2,5 s después de abrir el libro (`TextEditor.prepare`) | Ver fase 1 |
| Editar o deshacer vaciaba y llenaba la lista de capítulos | Con las mismas filas, `RowList.refill` cambia solo las celdas distintas | Ver fase 1 |
| Un hilo de cálculo competía con la ventana por el intérprete | `qtk.Pace`: el hilo se para mientras la ventana va con retraso | Ver fase 1 |
| El recolector de memoria recorría el libro entero en mitad de una edición (0,3 s) | Con más de 10 000 bloques, al abrir se apartan los objetos del libro (`gc.freeze`) | Ver fase 1 |
| El OCR leía «Ya» como «YAa» (`escaneo-epub.42017.12`) | `pdf_ocr._read_twice`: segunda lectura a otro tamaño, que solo vale si es la primera sin la letra repetida | «ONGs», «AAron» y «OOtaki» no cambian |
| En el mismo escaneo, el separador «* * *» salía como «kx**», «kk» o «ES», «Capítulo 2» sin tilde y una mota como párrafo «»» | `pdf_ocr._mend`: el separador se reconoce por su tinta (de 3 a 5 marcas iguales y separadas por igual, solas en su renglón). Lo ya leído antes se lee otra vez (`UnitStore("ocr", 4)`) | El caso pasa, 60 de 60 palabras; «SSS», «...» y «No, no.» no cambian |
| Un gráfico o SmartArt de Word sin imagen de respaldo desaparecía sin decirlo | Aviso grave «Gráfico de Word no incluido» en el informe, y nota en la conversión por lotes | Prueba en `tests/test_docx_input.py` |

## Fase 1. Pausas y memoria

Libro sintético de 3000 páginas y 47 000 bloques. Mediana de 3 repeticiones, base y nuevo alternados, acciones seguidas sin esperas.
La pausa es el mayor tiempo que la ventana pasa sin atender.

| Medida | Base | Nuevo | Cambio | Objetivo |
|---|---|---|---|---|
| Pausa al abrir el editor | 4,16 s (3,59 a 4,41) | 1,51 s (1,50 a 2,12) | −64 % | −50 % |
| Pausa al deshacer | 1,19 s (0,60 a 1,51) | 0,38 s (0,30 a 0,54) | −68 % | −50 % |
| Pausa del informe de calidad | 0,37 s | 0,11 s | −70 % | — |
| Pausa al editar | 0,42 s | 0,10 a 0,41 s | — | — |
| Pico de memoria al escribir el PDF | 2178 MB | 865 MB | −60 % | −25 % |
| Tiempo de escribir el PDF | 65,5 s | 69,4 s | +6 % | Sin regresión mayor del 10 % |

- La segunda tanda de 3 repeticiones del código nuevo dio 2,28 s (1,73 a 2,50) al abrir el editor: −45 %. El equipo tiene 2 núcleos y la
  medida varía. Con el editor ya hecho por adelantado, lo habitual al usar la aplicación, queda por debajo.
- Los dos PDF tienen 2907 páginas y el mismo peso; las 416 comparadas (una de cada 7) son idénticas en texto y dibujo, y los marcadores también.
- Con 300 páginas: editor, 1,59 a 1,31 s; deshacer, 0,34 y 0,35 s; abrir, 0,16 y 0,15 s. Sin regresiones repetibles.
- El motor del PDF en vivo (`incremental.py`) no suelta los dibujos: los necesita para repintar al editar.

- Con el editor ya hecho por adelantado, la pausa es de 0,71 a 0,82 s; la base, tranquila, da 2,89 s.
- El informe de calidad de 3000 páginas cede el paso a la ventana: mientras se calcula, la mayor pausa baja de 0,86 a 1,29 s a 0,3 a 0,45 s. A cambio
  puede acabar más tarde: mediana de 11,2 s en la base y de unos 13,9 s ahora, con mucha dispersión (9,9 a 15,3 y 9,8 a 19,5).

## Fase 2. Conversión

| Comprobación | Resultado |
|---|---|
| `escaneo-epub.42017.12` («YAa», «kx**», «Capitulo») | Pasa. Siglas y nombres («ONGs», «AAron», «OOtaki») iguales en 9 combinaciones de letra y tamaño |
| Conversión ampliada, 238 casos, semilla 42017 | De 236 a 238 |
| Conversión ampliada, 238 casos, semilla nueva 90210 | 238 de 238 |
| Todos los motores, 1584 casos, semilla 42017 | Los mismos 55 fallos y 3 bloqueados que la base; ninguno arreglado ni roto |
| `vuelta-docx-pdf-docx.42017.12` (última fila) | Pasa. Una celda suelta y dos tablas vecinas distintas no se unen |
| 23 novelas reales, una por serie, base y nuevo, antes del arreglo del separador (solo afecta a escaneos) | Mismo informe. Los 23 EPUB, idénticos salvo el `.opf`, que no se comparó |
| Gráficos y SmartArt de Word | Aviso grave en el informe y nota en los lotes |

Límite: con letra grande, Tesseract a veces no ve el separador «* * *» y entonces falta en el libro, como antes.

Sin cubrir: novelas escaneadas reales (no hay ninguna en la carpeta) y OCR de chino, japonés y coreano (faltan sus datos de Tesseract).

## Fase 3. Asistente

- Recorrido sin pantalla con los 9 objetivos, los dos temas y ventana pequeña, al 100, 125 y 150 %: sin fallos.
- Recorrido en pantalla real con Chromium: abrir, editor por adelantado, escribir, deshacer, aceptar, reabrir, EPUB, informe, asistente y tema oscuro.
- Modo sencillo: menos órdenes en los menús, todas en la paleta de comandos salvo «Abrir los .lncproj con doble clic», que vuelve con las demás al
  mostrar todas las herramientas.
- Observado y ya presente en la base: la primera letra escrita en un título es un paso de deshacer aparte; el título oscuro de un EPUB se lee mal en la
  vista oscura del editor.

## Fase 4. Serie de dos tomos

Dos tomos de prueba en inglés, con alias («Remi»), honoríficos («-sama», «-chan», «-senpai»), un nombre que también es una palabra («Rose»),
glosario, ojos azules en el tomo 1 y verdes en el 2, y una revelación en el capítulo 2 del tomo 2. La IA es simulada y no hay red.

| Comprobación | Resultado |
|---|---|
| La revelación, la relación y los ojos del tomo 2 no llegan a ninguna petición del tomo 1 | Correcto |
| La revelación no llega al capítulo 1 del tomo 2 | Correcto |
| Los hechos del tomo 1 llegan al 2; glosario, alias y personajes llegan al traductor | Correcto |
| La contradicción entre tomos enseña los dos pasajes, se descarta y sigue descartada al reabrir | Correcto |
| Editar, deshacer, guardar, reabrir | Correcto |
| EPUB: EPUBCheck 5.4.0 | 0 errores, 0 advertencias |
| DOCX: Microsoft Word lo abre y su texto está completo | Correcto |
| PDF: texto completo, también con `pdftotext` | Correcto |

No hizo falta cambiar código. `tests/test_narrative.py`, `test_series_bible.py` y `test_series_engine.py` ya cubren estas reglas.

## Fase 5. Fallos y .exe

| Comprobación | Resultado |
|---|---|
| Destino bloqueado y disco lleno simulado, en EPUB, DOCX y PDF | El archivo anterior sigue intacto y no quedan temporales |
| Cancelar mientras se escribe el PDF | El archivo anterior sigue intacto y el proceso para |
| 10 vueltas de abrir, editar y exportar | Ventanas y manejadores constantes. De 4 a 5 MB más por vuelta (base, de 1 a 8), fuera de los objetos de Python |
| Arranque de Chromium | 10 de 10, de 1,0 a 1,4 s. El fallo intermitente no se reprodujo; ahora el registro dice en qué paso y cuándo se paró |
| .exe en pantalla real, con ratón y teclado de Windows | Editor, PDF en vivo, deshacer y rehacer, EPUB, PDF, comparación de dos PDF, asistente y reapertura: 0 fallos en el registro |
| .exe cerrado a la fuerza con una edición a medias | Al reabrir, lo aceptado sigue; el editor ofrece el borrador y lo recupera |

Sin probar: el instalador y la vuelta a una versión anterior. Piden un equipo desechable, y el de trabajo no lo es.

## Validación

- Suite completa, primera pasada: 1839 de 1840. Falló `test_files_do_not_grow_past_their_limit`: `texteditor/window.py` y `docx_input.py` pasaban de su
  límite de líneas. Lo nuevo se llevó a `texteditor/reuse.py` y a `docx_styles.py`.
- Segunda pasada, con el código final: 1224 correctas y 0 fallos; las otras 631 ya habían pasado con ese mismo código.
- Ruff y `git diff --check`, limpios.
- .exe: `dist/consolidacion-10/LightScriptor/LightScriptor.exe`, construido con el código final. Va aparte porque otra sesión usaba `dist/LightScriptor/`.

## Cómo repetir las medidas

Desde la raíz del worktree, con el Python del proyecto y `$lab` en una carpeta temporal:

    python -m benchmarks.runner run --engine all --level standard --seed 42017 --out "$lab/despues"
    python -m benchmarks.runner run --engine conversion --level standard --cases 14 --seed 42017 --out "$lab/despues-236"
    python -m benchmarks.runner run --engine conversion --level standard --cases 14 --seed 90210 --out "$lab/semilla2"
    python -m benchmarks.runner replay --case conversion.escaneo-epub.42017.12
    python -m benchmarks.runner compare --before "$lab/antes" --after "$lab/despues" --out "$lab/comparacion"
    python -m tests.roadmap_bench 30 300 3000

`antes` es la misma orden con `--engine-root` en una copia limpia de `c38c65a`. Las pausas de la fase 1 salen de un guion fuera del repositorio
(`%TEMP%/lightscriptor-c10/perf.py`): abre el libro, el editor, edita y deshace, y apunta el mayor hueco entre dos latidos de la ventana.
