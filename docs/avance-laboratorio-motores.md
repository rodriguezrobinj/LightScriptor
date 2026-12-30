# LightScriptor · Avance del laboratorio de motores

Actualizado el 30 de diciembre de 2026 · Rama `feat/laboratorio-motores` · Base `78bab7b` (`master`) · **Todo sin guardar en git**

[Plan](plan-laboratorio-motores.md) · [Guía de uso](../benchmarks/LEEME.md)

## Resumen

El laboratorio mide los motores con libros sintéticos de respuesta conocida: 134 familias, repetibles por su identificador. Con él
salieron fallos reales, varios de ellos pérdidas de texto sin aviso, y se corrigieron.

- **1092 → 1368** casos aprobados de 1423, ninguno roto, y de 114 a 3 casos críticos, con la misma semilla.
- Con una semilla que no se usó para diseñar: 6018 de 6233 (96,6 %).
- **27 libros reales**: mismas palabras, capítulos e ilustraciones que con `master`.
- **No se cumplen dos metas**: omisiones y adiciones en traducciones (91,7 % con la semilla nueva; se pedía 95 %) y cero pérdidas sin
  aviso (quedan 3 casos en una semilla y 15 en la otra, casi todos de esas omisiones cortas).
- El entrenamiento de un clasificador de párrafos dio **resultado negativo**: la aplicación no usa ningún modelo.
- De 92 000 casos previstos se han ejecutado 7656.

## Cómo leer los números

- Todo sale de libros **sintéticos**: prueban condiciones conocidas, no estiman la calidad con novelas reales. Las comprobaciones
  con libros reales están en su apartado.
- Generar y pasar casos no es entrenar. Solo hubo un entrenamiento, y su resultado fue negativo (F12).
- Con menos de 30 casos por familia, la muestra es corta y el informe lo dice.
- Los tiempos se midieron con otras sesiones trabajando en el equipo: los de antes y después orientan, no demuestran.
- Hay dos líneas base del mismo `master` y ninguna se ha retocado. La del 29 de diciembre usa el laboratorio de ese día. La del 30
  usa el actual, más estricto y del todo reproducible: es la que se compara aquí.

## Comparación con la línea base

Mismos 1426 casos, misma semilla (42017), mismo laboratorio, motor de `master` (`78bab7b`) y motor de esta rama:

| Motor | Casos | Antes | Ahora | Arreglados | Rotos | Críticos antes → ahora |
|---|---|---|---|---|---|---|
| Extracción de PDF | 312 | 196 | 307 | 111 | 0 | 63 → 0 |
| Párrafos | 276 | 235 | 268 | 33 | 0 | 13 → 2 |
| Capítulos | 148 | 129 | 148 | 19 | 0 | 0 → 0 |
| OCR | 102 | 65 | 94 | 29 | 0 | 2 → 0 |
| Traducción | 180 | 89 | 149 | 60 | 0 | 18 → 1 |
| Gramática y tipografía | 96 | 91 | 93 | 2 | 0 | 0 → 0 |
| Maquetación PDF | 43 | 43 | 43 | 0 | 0 | 0 → 0 |
| EPUB | 78 | 70 | 78 | 8 | 0 | 8 → 0 |
| Ilustraciones | 76 | 72 | 76 | 4 | 0 | 4 → 0 |
| Recuperación | 112 | 102 | 112 | 10 | 0 | 6 → 0 |
| **Total** | **1423** | **1092 (76,7 %)** | **1368 (96,1 %)** | **276** | **0** | **114 → 3** |

- Intervalo del 95 %: de 74,5–78,9 % a 95,0–97,0 %. Otros 3 casos, de OCR en inglés, japonés y coreano, están bloqueados.
- `compare` cuenta 1420 casos y 275 arreglados: en 3 de `epub.fiel-una-palabra`, la palabra editada depende de lo que lee cada
  motor, así que no son el mismo caso.
- Tiempo por motor: entre ×0,59 y ×1,08 (mediana de cada caso). Dos familias tardan más a propósito: un PDF sin mapa de letras pasa
  por OCR (de 0,1 a 2,3 s; antes salía ilegible) y un escaneado se endereza antes de leerse (×1,4).
- Las dos campañas están en `benchmarks/baselines/2026-12-30-*`.

**Semilla 9001**, nivel `extreme`: 6233 casos juzgados, 6018 aprobados (96,6 %), 15 críticos, 665 sin ejecutar por tiempo. Es la
campaña entera con el motor anterior al último arreglo de OCR, y las familias de OCR repetidas después: 13 arreglados, 0 rotos.

Los dos últimos cambios nacieron de compilar y de pasar la suite. Uno fue quitar `ImageMath` de `pdf_scan.py` (ver «Comprobaciones»). Se repitieron los casos de OCR a los que puede
afectar, 126 de la 42017 y 240 de la 9001: ninguno cambia de aprobado a fallido ni al revés. Tampoco con el arreglo de la lámina
que tapa una etiqueta: 162 de la 42017 y 90 de la 9001. Por eso las campañas guardadas valen para el motor final.

## Metas

Dos semillas: la 42017, con la que se trabajó, y la 9001, que solo sirvió para comprobar. Manda la segunda.

| Meta | Pedido | `master` (42017) | Ahora (42017) | Ahora (9001) | ¿Se cumple? |
|---|---|---|---|---|---|
| Texto digital limpio recuperado | ≥ 99,9 % | 98,58 % (339 858/344 788) | 99,997 % (344 777/344 788) | 99,997 % (1 559 982/1 560 035) | Sí |
| Límites de capítulo (F1) | ≥ 99 % | 97,8 % | 100 % (774/774) | 99,99 % (3483/3483, 1 de más) | Sí |
| Límites de párrafo (F1), PDF variados | ≥ 98 % | 97,3 % | 99,97 % | 99,98 % | Sí |
| Límites de párrafo (F1), casos ambiguos | ≥ 98 % | 98,3 % | 99,6 % | 99,5 % | Sí |
| Ilustraciones | 100 % | 36/36; pequeñas, 5/12 | 36/36 y 12/12 | 162/162 y 40/40 | Sí |
| Recursos de un EPUB | 100 % | 132/132 | 132/132 | 594/594 | Sí |
| Omisiones vistas (una frase o un detalle) | ≥ 95 % | 4/24 (17 %) | 23/24 (96 %) | 99/108 (**91,7 %**) | **No** |
| Adiciones vistas | ≥ 95 % | 3/24 (13 %) | 23/24 (96 %) | 99/108 (**91,7 %**) | **No** |
| Falsas alarmas en traducción sana | ≤ 2 % | 1/133 | 0/133 | 0/238 | Sí |
| Falsas alarmas en gramática (párrafos) | ≤ 2 % | 0/425 | 0/425 | 0/1961 | Sí |
| EPUB válido | 100 % | 42/42 | 42/42 | 191/191 | Sí |
| Guardados fallidos que conservan lo anterior | 100 % | 24/24 | 24/24 | 99/99 | Sí |
| Pérdidas sin aviso | 0 | 114 casos críticos | 3 casos críticos | 15 casos críticos | **No** |

Lo que falla de omisiones y adiciones es casi siempre lo mismo: se quita o se añade un complemento corto («bajo la luz azul de la
luna») dentro del margen de longitud normal entre idiomas. Bajar ese margen sube las falsas alarmas; no se ha hecho.

## Requisitos

Revisión evaluada, salvo que se diga otra: `78bab7b` más los cambios de esta rama. «Resuelto antes» es lo que `master` ya hacía bien.

### F0. Aislamiento

| Id | Prioridad | Estado | Evidencia |
|---|---|---|---|
| F0-1 Rama y árbol propios | Alta | Hecho | `.claude/worktrees/laboratorio-motores`; no se tocó otro árbol |
| F0-2 Plan y avance | Alta | Hecho | Este documento y el plan |
| F0-3 Dependencias con otras sesiones | Alta | Hecho | Apartado «Integración pendiente» |

### F1. Laboratorio

| Id | Prioridad | Estado | Evidencia |
|---|---|---|---|
| F1-1 Órdenes `list`, `run`, `replay`, `compare` | Alta | Hecho | `benchmarks/LEEME.md`; `tests/test_benchmarks.py` |
| F1-2 Niveles, límites y reanudación | Alta | Hecho | Campaña de semilla 9001, parada por tiempo y reanudable |
| F1-3 Defecto sembrado falla, control pasa, el caso se repite | Alta | Hecho | `test_benchmarks.py` |
| F1-4 Reducción del caso | Media | Hecho | `replay --reduce` |
| F1-5 Informes JSON, JSONL, CSV y HTML | Alta | Hecho | `report.html` con filtros, denominadores e intervalos |
| F1-6 Línea base antes de tocar motores | Alta | Hecho | `benchmarks/baselines/2026-12-29-master-78bab7b-standard/` |
| F1-7 92 000 casos | Media | Parcial, por diseño | Ver «Volumen» |

### F2. Integridad de extremo a extremo

| Id | Prioridad | Estado | Caso mínimo | Cambio |
|---|---|---|---|---|
| F2-1 Texto fuera de un párrafo en un EPUB | Crítica | Corregido | `<li>Uno<ul>…`, `<p>` sin cerrar, CDATA: desaparecían sin aviso al abrir | `faithful/markup.py`, `convert/storage.py` |
| F2-2 Página «Contenido» repetida en cada vuelta | Alta | Corregido | Abrir y rehacer un EPUB de la aplicación | `faithful/markup.py::app_pages` |
| F2-3 Archivo repetido en el spine | Alta | Corregido | El libro no se podía guardar | `faithful/reader.py` |
| F2-4 Clase de una cursiva perdida al editar | Media | Corregido | `<em class="x">` | `restore_emphasis` |
| F2-5 Primera etapa dañada, sin avisos en cadena | Alta | Hecho | Daños sembrados uno a uno y combinados: 12/12 vistos | Laboratorio |

### F3. Extracción de PDF y párrafos

| Id | Prioridad | Estado | Caso mínimo | Cambio |
|---|---|---|---|---|
| F3-1 Páginas giradas | Crítica | Corregido | `/Rotate` con el texto dibujado tumbado | `document_io.py::_straighten` |
| F3-2 Ligaduras y tildes sueltas | Alta | Corregido | «ﬁnal», «é» en dos piezas | `pdf_layout.py` |
| F3-3 Letras separadas | Alta | Corregido | «C a p í t u l o» | `pdf_lines.py::close_tracked` |
| F3-4 Marca de agua dentro de una frase | Alta | Corregido | «lunaria.example» a la altura de una línea | `pdf_lines.py::Stamps` |
| F3-5 Guion de un compuesto a final de línea | Alta | Corregido | «medio-» / «elfo» | `pdf_lines.py::Hyphens` |
| F3-6 Título del capítulo repetido como cabecera | Alta | Corregido | Título pequeño arriba de cada página | `pdf_headings.py` |
| F3-7 Versos | Media | Corregido en parte | Poemas de cuatro versos casi iguales siguen unidos | `pdf_lines.py::verses` |
| F3-8 Dibujo pequeño solo en su página | Alta | Corregido | Se perdía sin decirlo | `pdf_input.py` |
| F3-9 Fuente sin mapa de letras | Crítica | Corregido | «?kVqr_c» y «&DS¯WXOR» por «Capítulo»: 0 de 150 palabras; ahora 149 | `pdf_lines.py::unreadable` |
| F3-10 Escaneado con texto invisible | Crítica | Corregido | Cada página salía además como ilustración | `pdf_ocr.py::uncover` |
| F3-11 Japonés y chino en vertical | Crítica | Corregido | Se leía con OCR en español y salía basura | `pdf_lines.py::lay_columns`, `furigana` |
| F3-12 Sangría japonesa escrita con «　» | Media | Corregido | Dos párrafos unidos | `pdf_layout.py::_row` |
| F3-13 Segunda columna a medias en la última hoja | Alta | Corregido | Las dos columnas salían mezcladas línea a línea | `pdf_layout.py::_column_layout` |
| F3-14 PDF cortado que se abre a medias | Crítica | Corregido | 1 % del texto y ningún aviso; ahora, «Página dañada» | `pdf_input.py`, `quality/structure.py` |
| F3-16 Última página escaneada con el final de una frase | Media | Corregido | «que dejó de oír los pasos.» quedaba como ilustración en vez de texto | `pdf_ocr.py::_only_text` |
| F3-15 Título partido con guion | Media | Corregido | «espe-» / «jo» | `pdf_structure_rows.py` |

### F4. Aprendizaje local

| Id | Prioridad | Estado | Evidencia |
|---|---|---|---|
| F4-1 No borrar lo aprendido si el archivo está ocupado | Crítica | Corregido | Se perdían los perfiles de todos los demás grupos |
| F4-2 Dos ventanas aprendiendo a la vez | Alta | Corregido | 24/24; antes 14/24. Queda una ventana de microsegundos sin bloqueo |
| F4-3 Deshacer también desaprende | Alta | Corregido | `test_learned_paragraphs_can_be_undone_disabled_forgotten_and_recovered` |
| F4-4 Ver, apagar, olvidar y recuperar | Alta | Hecho | «Herramientas ▸ Publicación y proyectos ▸ Lo aprendido de tus correcciones…», comprobado en pantalla real en los dos temas |
| F4-5 Umbral nuevo solo si acierta en lo no visto | Alta | Hecho | Se prueba con libros reservados; con uno solo, por mitades |

### F5. Traducción, gramática y tipografía

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F5-1 Medición histórica repetida | Alta | Hecho | Frase que falta 18/19 (antes 11/19), de más 22/22 (13/22), repetida 19/19 (18/19), a medio traducir 12/14 (igual), género, tratamiento y sentido 0/3 (igual), falsas alarmas 0/35 |
| F5-2 Avisos de sentido | Alta | Hecho | Cantidad, unidad, parentesco, honorífico, omisión y adición: `translate/meaning.py`. Se enseñan como «Dudoso»; no bloquean |
| F5-3 Falsas alarmas en traducciones libres | Alta | Hecho | 0/88, 0/82 y 0/99 tras ajustar. **La primera medida limpia fue 4/81 (4,9 %), por encima de la meta** |
| F5-4 Negación, sujeto, tiempo, certeza, género, trato, modismos | Media | Sin resolver | Negación y certeza solo se comentan («Compáralo con el original»); el resto no se ve |
| F5-5 Palabras correctas fuera de sitio | Media | Hecho | «vamos haber», «si no»/«sino», plural con singular: 0 avisos en 1 577 488 palabras reales |
| F5-6 Transporte simulado, cuotas, reintentos, topes | Alta | Resuelto antes | Sin fallos; no se hizo ninguna petición real |

### F6. Capítulos

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F6-1 Límites | Alta | Corregido | 774/774; antes 749/774 |
| F6-2 Señales a favor y en contra | Media | Hecho | Aviso «Título que quizá no abre capítulo»: 0 avisos en 445 capítulos reales |
| F6-3 «Historia corta» como primer título | Media | Corregido | Lo encontró la semilla 9001 |

### F7. OCR

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F7-1 Sombra del lomo | Alta | Corregido | CER 98 % → 0 en el nivel estándar |
| F7-2 Página torcida | Alta | Corregido | 4 a 10°: CER 6,42 % → 0,04 % |
| F7-3 Dibujos de una página con prosa | Crítica | Corregido | Se perdían; ahora todos quedan puestos o recuperables |
| F7-4 Mediana y desenfoque contra el ruido | Baja | Rechazado con medida | Mejoran las motas y empeoran manchas y textura |
| F7-5 Curvatura, manchas, textura, ruido fuerte | Media | Límite | CER de 9 a 48 % |
| F7-6 Inglés, japonés y coreano | Media | Bloqueado | Falta `eng`, `jpn` y `kor` de Tesseract; solo se distribuye `spa` |

### F8. Composición de PDF

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F8-1 Extremos | Alta | Resuelto antes | Párrafos de 20 páginas, notas y celdas más altas que la hoja: nada se pierde |
| F8-2 Páginas patrón | Media | Hecho | 20 páginas en `corpus/patterns/`; ninguna orden las sobrescribe. Un motor alterado un 5 % se detecta |

### F9. EPUB y Word

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F9-1 Ciclos sin deriva | Alta | Corregido | Ver F2-2 |
| F9-2 Arreglo automático que rompía el XML | Crítica | Corregido | Sustituir «amp» por «voltio» dejaba `&voltio;` |
| F9-3 EPUBCheck 5.4.0 | Alta | Hecho | 42/42 libros sin errores nuevos. En un EPUB ajeno que se guarda sin tocar, los que ya traía siguen ahí |
| F9-4 Compatibilidad por lector | Baja | Sin evidencia | No se afirma nada: no se probó en aparatos |

### F10. Recuperación

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F10-1 Guardados fallidos conservan lo anterior | Crítica | Resuelto antes | 24/24 |
| F10-2 Perfiles ilegibles u ocupados | Crítica | Corregido | 9/9; antes 3/9 |
| F10-3 Revisión con datos dañados | Alta | Corregido | El libro se abre igual |

### F11. Ilustraciones y volumen

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F11-1 Marco negro del dibujo recortado | Crítica | Corregido | También con un lado al borde de la hoja (semilla 9001) |
| F11-2 `test_pdf_frames_many_separate_strokes_are_fast` | Media | Hecho | Cuenta el trabajo del algoritmo, lineal de 1 a 8 veces la carga. Mismo umbral de tiempo |
| F11-3 Libros de 500 a 10 000 páginas y hasta 100 000 párrafos | Media | Hecho; un caso no acaba | PDF de 500, 1000, 3000 y 5000 páginas: 3,26 millones de palabras, ninguna perdida, 0,05 a 0,08 s por página y 209 MB como mucho. 10 000, 50 000 y 100 000 párrafos de traducción: recolocar 100 000 tarda 6,8 s. El caso de 10 000 páginas pasó del tope de 1800 s: aparte, con páginas de seis líneas, el motor es lineal (35,0 ms por página con 2500 y 34,7 con 10 000) y lo lento es crear el PDF de prueba. Repetirlo pide `--case-timeout 3600` |

### F12. Clasificadores

| Id | Prioridad | Estado | Resultado |
|---|---|---|---|
| F12-1 ¿Abre párrafo esta línea? | Media | **Negativo** | Prueba congelada: reglas 0 errores en 1040 límites, modelos 0. Estilos desconocidos (832), sin marcas: reglas 10, umbral 10, logística 5, árbol 4; sangría francesa: 6, 6, 4 y 2 |

El criterio, fijado antes del ensayo, pide no empeorar en la prueba y mejorar lo desconocido con margen. Ninguno lo cumple:
**la aplicación sigue con sus reglas** y no lee ningún modelo. Procedencia, semillas y parámetros, en
`benchmarks/baselines/training-paragraphs-v1/`.

## Libros reales

27 libros de `Novelas PDF/`, uno o dos por serie, analizados con `master` y con esta rama. No se guardó nada junto a ellos ni en git.

- Mismas palabras, capítulos e ilustraciones en los 27. Cambian de reparto o de letra entre 0 y 83 bloques por libro, y en
  *Farming Life 1*, la cuenta de letras del índice omitido (541 en vez de 540).
- Los arreglos nacidos de la semilla 9001, de la compilación y de la suite no cambian ni un bloque de ninguno.
- 0 avisos falsos de «Título que quizá no abre capítulo» en 445 capítulos.
- Tiempo total, 1227 s antes y 950 s ahora, con carga distinta en el equipo.
- De los 110 PDF, ninguno está dañado ni cifra sus letras: las comprobaciones nuevas no saltan en ninguno.

## Errores del propio laboratorio

Se corrigieron en el evaluador, no en el motor. Los cuatro primeros **endurecen** la prueba.

- **El mismo caso no salía siempre igual.** `effect_noise` y `effect_spread`, de Pillow, no admiten semilla; el ZIP de los EPUB
  llevaba la hora, y MuPDF pone un identificador al azar en cada PDF. 63 de 1426 casos cambiaban de huella y `compare` los dejaba
  fuera sin decirlo. Ahora el ruido sale de la semilla y `compare` dice cuántos deja fuera.
- **«Vale cualquier aviso».** Tres familias daban por bueno un texto ilegible si el informe de calidad decía algo, aunque fuera
  una coma suelta. Tapaban F3-9 y F3-11. Ahora solo cuenta el aviso de que falta texto.
- La cobertura «diseñada» contaba lo previsto y no lo ejecutado.
- El OCR no medía los dibujos falsos en páginas de texto.
- `typeset.extremos` contaba «palabra⁷» como una palabra perdida, y la escritura japonesa partida entre líneas como texto que falta.
- `epub.fiel-sin-tocar` culpaba al motor de los errores que el EPUB de entrada ya traía: ahora EPUBCheck cuenta los nuevos.
- `artwork.formatos` pedía leer entera una imagen que se había cortado a propósito.
- En `pdf.japones-vertical`, la lectura del kanji se dibuja medio carácter alta: no se juzga su sitio exacto. Lo hace la prueba de
  `tests/`, con la geometría buena.

## Límites aceptados

| Caso | Por qué |
|---|---|
| «anti-magia» → «antimagia», «ex-capitán» → «excapitán» | A final de línea no se distingue del guion de partición; la grafía unida es la correcta. El laboratorio lo sigue contando como crítico |
| Párrafo que acaba justo en el margen, sin sangría ni aire | No hay señal en la página |
| Poemas de cuatro versos casi iguales | Se parecen a un párrafo estrecho |
| Letras cambiadas, de más y palabras pegadas | Son de «Ortografía…», no del informe automático |
| Escaneados con letra de 26 puntos | La página, con pocas palabras, queda como ilustración. No se pierde |
| Un párrafo que sea solo el texto literal `&nbsp;` | No sale en el PDF maquetado; en el EPUB, sí |

## Pendientes por gravedad

1. Traducción: género, tratamiento, sujeto, tiempo verbal y modismos no se detectan. Hace falta un modelo o el canon de la serie.
2. OCR: manchas, textura, curvatura y ruido fuertes; idiomas que faltan.
3. Una fuente sin mapa **solo en parte del libro** (las cursivas, por ejemplo) no se detecta: la decisión es para el libro entero.
4. Evaluación a ciegas de traducciones por una persona: pendiente, no se simula.
5. Volumen: seguir hacia los 92 000 casos.

## Volumen

| Área | Objetivo | Diseñados (42017 / 9001) | Ejecutados | Aprobados |
|---|---|---|---|---|
| Extracción PDF | 5000 | 213 / 837 | 1702 | 1683 |
| Párrafos | 20.000 | 247 / 944 | 1518 | 1460 |
| Capítulos | 10.000 | 83 / 188 | 814 | 813 |
| OCR | 10.000 | 87 / 245 | 564 | 512 |
| Traducción | 20.000 | 135 / 216 | 868 | 745 |
| Gramática y tipografía | 10.000 | 53 / 92 | 528 | 514 |
| Maquetación PDF | 5000 | 36 / 117 | 232 | 229 |
| EPUB | 5000 | 60 / 181 | 428 | 428 |
| Ilustraciones | 5000 | 53 / 136 | 411 | 411 |
| Recuperación y estabilidad | 2000 | 64 / 130 | 591 | 591 |
| **Total** | **92.000** | **1031 / 3086** | **7656** | **7386** |

- «Ejecutados» suma las dos semillas con el motor de la rama. No suma repeticiones ni las campañas sobre `master`.
- El nivel `nightly` reparte los 92 000. Al ritmo medido (unos 4 casos por segundo con 3 procesos) son de 6 a 9 horas. No se ha
  ejecutado: con `--resume` y `--time-limit` se puede hacer por partes.

## Integración pendiente con otras sesiones

`feat/hoja-de-ruta` (`32fd0b4`) ya tiene en `master` lo que guardó, pero conserva cambios sin guardar en 8 archivos que esta rama
también cambia. Quien se integre segundo tiene que mirarlos a mano:

`lnc/motor/artwork/prepress.py`, `lnc/motor/convert/pdf_input.py`, `lnc/motor/convert/pdf_ocr.py`, `lnc/motor/translate/__init__.py`,
`lnc/sesion/review.py`, `lnc/ventana/app/core.py`, `tests/runner.py`, `tests/test_translation.py`.

`feat/pdf-en-vivo` comparte solo `tests/runner.py`.

Notas para `.claude/modulos/`, que es local y común a los tres árboles; se escriben al integrar:

- **motor**: `pdf_lines.py` deduce lo que el PDF no dice de sus líneas; `lay_columns` acuesta la hoja solo al analizar, nunca al
  dibujarla. `pdf_scan.py` arregla la página antes del OCR. `uncover` quita la foto de un escaneado que ya trae su texto.
  `translate/meaning.py` avisa y nunca bloquea. `Book.skipped` con `DAMAGED` es una página rota.
- **ventana**: `learning.py`, y la tabla de traducción mira el sentido por tandas de 20 ms.
- **pruebas**: `benchmarks/` no se importa desde `lnc/`; `tests/test_benchmarks.py` lo vigila.

## Comprobaciones

| Qué | Resultado |
|---|---|
| Pruebas nuevas, con el motor anterior | Fallan todas: protegen el cambio |
| Pruebas nuevas, con el motor de la rama | Pasan |
| Compilación | `construir.py`: Chromium `ok`, ventana en 2 s, ningún proceso al cerrar |
| Suite entera | 1725 pruebas, 0 FAIL: 1045 de una primera pasada y las 680 de los módulos que tocó el último arreglo |
| EPUBCheck 5.4.0 | 42/42 |
| Ruff y `git diff --check` | Limpios |
| «Lo aprendido de tus correcciones» en pantalla real | Sin fallos en los dos temas: apagar, volver a usar, olvidar, recuperar y cerrar |

Dos fallos de esta rama que el laboratorio **no** vio:

- **El .exe no arrancaba.** `pdf_scan.py` usaba `PIL.ImageMath`, excluido a propósito por CVE-2026-137940. Lo vio la compilación.
  Ahora la división se hace con tablas; se aparta 3,6 de 255 como mucho. La exclusión sigue igual.
- **Se perdía la lámina que tapa la etiqueta de su sección** («Ilustraciones Adicionales Sin Texto»): se tomaba por un escaneado con
  su texto. Lo vio `test_pdf_full_page_plate_with_illustration_section_label_is_kept`. El laboratorio aún no tiene ese caso.

## Seguir

```powershell
$py = "../../../.venv/Scripts/python.exe"
$env:PYTHONUTF8 = 1
& $py -m benchmarks.runner run --engine all --level standard --seed 42017 --workers 3 --resume --out <carpeta>
& $py -m benchmarks.runner compare --before benchmarks/baselines/2026-12-29-master-78bab7b-standard --after <carpeta> --out <carpeta>
& $py -m benchmarks.runner run --engine all --level extreme --seed 9001 --workers 3 --time-limit 1500 --resume --out <otra carpeta>
```

Siguiente tarea: guardar en git cuando la persona lo pida, y después una semilla nueva (no 42017, 7 ni 9001) por cada tanda de
arreglos, que es lo que más fallos nuevos ha sacado.
