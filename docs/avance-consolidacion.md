# Avance · Consolidación, fidelidad visual y experiencia de usuario

## Estado

| Fase | Estado | Detalle |
|---|---|---|
| 1. Fidelidad visual | Hecha | [Cómo se mide](fidelidad.md) |
| 2. Interfaz | Hecha | [Auditoría](auditoria-ux.md) |
| 3. Laboratorio de conversiones | Hecha | [Guía](../benchmarks/LEEME.md), «Conversiones entre formatos» |
| 4. Contexto narrativo | Hecha | Más abajo |
| 5. Rendimiento | Revisado en cada fase | Más abajo |
| 6. Validación | Hecha | Suite completa sin caché: 1.845 correctas, 0 fallos |

## Decisiones

- **Medida visual tolerante**: tinta de una hoja sin tinta de la otra a un píxel, a 960 px, contada por celdas de 24 px, tras corregir
  desplazamiento y escala. Es la única de cinco que separa 9 cambios inofensivos de 10 reales ([tabla](fidelidad.md)).
- **La nota global no halaga**: nunca supera a la del texto, y no se da si se midió poco.
- **Modo sencillo oculta, no quita.** Quien ya usaba la aplicación sigue como estaba.
- **La ventana principal conserva su distribución.** Solo recuerda su sitio si no ocupaba la pantalla.
- **El laboratorio lee con lectores propios**, no con los de la aplicación: si no, un error de los dos lados no se ve.
- Sin dependencias nuevas: todo con Pillow y PyMuPDF.

## Problemas encontrados y resueltos

Cada uno tiene una prueba que falla sin el arreglo.

| Problema | Cómo se vio |
|---|---|
| PDF a dos columnas con pocas líneas: se leía de lado a lado | Laboratorio |
| Los enlaces web de un PDF se perdían (3 de las 17 novelas de muestra) | Laboratorio |
| Un PDF hecho por la aplicación no recuperaba las llamadas de sus notas | Laboratorio, vuelta doble |
| EPUB a Word: las notas salían como texto suelto y la portada, como un capítulo | Laboratorio |
| Word: el texto de los cuadros de texto y las formas desaparecía | Libro real |
| Coreano: una palabra partida entre líneas contaba como pérdida | Laboratorio |
| Biblia de serie: «Kaito» no traía a «Kaito Tanaka»; «Ana María» traía también a «Ana»; apóstrofos, acentos y saltos de línea | 23 casos difíciles: 14 bien antes, 23 después |
| Unos 45 avisos con el error de Windows en inglés | Auditoría |
| Herramientas ocultas que no respondían desde la paleta | Auditoría |
| Listas y campos sin nombre para el lector de pantalla | Auditoría |
| Las ventanas no recordaban su tamaño | Auditoría |

### Cierre de golpe en las pruebas

`test_websheet_closed_while_loading_does_not_paint_marks` cerraba el proceso con `0xC0000005` de vez en cuando (una vez en el CI del PR #125 y
otra en la primera suite completa de esta rama, que dejó 74 pruebas sin hacer). Reproducido 1 vez en 78 vueltas, con volcado nativo: la prueba
borraba la ventana dentro de la señal `loadFinished` de su propia página y, al volver, `QMetaObject::activate` leía memoria liberada. La
aplicación borra con `deleteLater`, fuera de la señal, y no le pasa. La prueba lo hace ahora igual; sin la protección de la aplicación sigue
fallando por lo mismo que antes. Con ese cambio, 88 vueltas sin cierre.

## Resultados del laboratorio

30 de diciembre de 2026, equipo de desarrollo (4 núcleos), con otras tareas en marcha: los tiempos son orientativos.

- **Antes y después**: los mismos 236 casos de 17 familias (semilla 42017) con el código de antes y con el de ahora.

| | Antes | Ahora |
|---|---|---|
| Casos bien | 201 | 234 |
| Palabras que siguen | 218 700 de 218 864 | 218 857 de 218 864 |
| Palabras de más o repetidas | 231 | 22 |
| Enlaces web | 78 de 132 | 132 de 132 |
| Límites de párrafo acertados | 4547 de 4612 | 4549 de 4565 |
| Capítulos, ilustraciones, notas, cursivas y negritas | todos | todos |

  Los 2 que quedan ya fallaban antes: un escaneo donde el OCR lee «YAa» por «Ya» y una tabla partida entre dos páginas (abajo).
- **Libros grandes** (`largo`, unas 170 000 palabras, 3 rutas dobles): no falta ninguna palabra. De EPUB a PDF, 59 s; leer ese PDF, 81 s y
  541 MB como máximo; las rutas sin PDF, 17 s en total.
- **Libros reales** (24 libros a tres formatos, 72 casos):

| Origen | Palabras que siguen: mínimo · mediana | Segundos: mediana · máximo | Memoria máxima |
|---|---|---|---|
| EPUB (16 libros) | 99,63 % · 100 % | 1,6 a Word y EPUB, 17,5 a PDF · 28,4 | 606 MB |
| PDF (6 libros) | 93,09 % · 99,43 % | 21,5 a 35,2 · 63,7 | 701 MB |
| Word (2 libros) | 91,84 % · 95,92 % | 0,3 y 4,3 a PDF · 5,2 | 158 MB |

  En un PDF, lo que falta incluye cabeceras, folios e índice, que se quitan a propósito. El Word del 91,84 % es el de los cuadros de texto:
  tras el arreglo, 99,8 %. Un cuarto caso fallido avisaba de un «Capítulo vacío» que ya estaba en el original: se corrigió el laboratorio.
- **17 novelas de muestra, antes y después**: los mismos bloques y capítulos en todas, y los mismos tiempos. Única diferencia: los enlaces.

## Validación

- **Suite completa sin caché** (31 de diciembre de 2026, 2011 s, 4 procesos): 1.845 correctas, 0 fallos. Siguen las 1.822 anteriores y hay 23
  nuevas; una de ellas, `test_series_facts_match_whole_subjects`, ya estaba entre los cambios locales.
- `master` sin tocar, en el mismo equipo: 1.818 correctas y 4 con fallo por la carga del equipo; solas, pasan.
- La primera suite de esta rama tuvo 5 fallos y un cierre de golpe: un mensaje de versiones que se perdía (arreglado en `disk_reason`), un
  límite de tamaño de archivo que ya sobraba, tres pruebas con límite de tiempo que solas pasan y el cierre de arriba.
- Ruff 0.14.10 y `git diff --check`, limpios. El .exe corresponde a este código: Chromium y arranque comprobados.

## Contexto narrativo

- Un nombre de pila o un apellido solo cuenta si no es de nadie más de la biblia, y no cuenta si va con otro («Kenji Tanaka» no es «Kaito
  Tanaka»). Gana siempre el nombre más largo.
- La petición no crece: entran los mismos hechos, mejor elegidos. Ninguna prueba llama a un proveedor de pago.

## Límites conocidos

- Word: no se lee el texto de gráficos ni de SmartArt, que vive en otras partes del archivo.
- Biblia: un nombre de pila que también es una palabra corriente puede traer un hecho de más.
- PDF: si de una tabla partida entre dos páginas solo pasa una fila a la segunda, esa fila sale como un recuadro. El texto sigue entero.
- Escaneos: el OCR se come tildes de los títulos. En `Novelas PDF` no hay escaneos ni libros en japonés, chino o coreano: esas rutas solo
  están comprobadas con libros inventados.
- .exe: la ventana de comparar dos documentos se vio en pantalla real desde el código, no dentro del .exe. En dos compilaciones anteriores la
  primera comprobación de Chromium agotó sus 30 s y al repetirla pasó; en la última pasó a la primera. Causa sin demostrar.
- Un PDF muy largo (unas 170 000 palabras) tarda más de un minuto en abrirse.
