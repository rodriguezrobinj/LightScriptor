# Rendimiento

Cifras del 30 de diciembre de 2026 con libros sintéticos: un capítulo cada 15 páginas y una ilustración cada 60. Se repiten con

    .venv/Scripts/python.exe -m tests.roadmap_bench 30 300 3000

El equipo hacía otras cosas a la vez: el mismo paso tarda a veces el doble de una vuelta a otra. Sirven para ver qué crece con el libro, no para comparar décimas. No hay cifras de la versión anterior con este mismo banco.

## Tiempos, en segundos

Entre paréntesis, el rato más largo en que la ventana no atendió, si pasó de una décima.

| Paso | 30 páginas | 300 | 3000 |
|---|---|---|---|
| Abrir el PDF | 3,1 (0,3) | 17,1 (0,5) | 152 (3,1) |
| Terminar el informe de calidad | 0,1 | 0,2 (0,2) | 2,5 (2,5) |
| Vista previa de un capítulo | 0,1 | 0,2 (0,1) | 0,2 |
| Cambiar un párrafo | 0,2 | 0,2 (0,1) | 1,2 (0,8) |
| Deshacer | 0,7 (0,6) | 1,1 (0,8) | 3,4 (1,8) |
| Guardar la revisión | 0,1 | 0,2 (0,1) | 0,4 (0,3) |
| Abrir «Editar texto…» | 2,2 (1,9) | 4,0 (3,6) | 6,6 (6,2) |
| EPUB | 2,8 | 3,9 (0,2) | 9,6 (1,0) |
| PDF maquetado | 4,7 | 17,7 (0,1) | 118 (1,0) |
| Word | 3,1 | 4,8 (0,1) | 10,8 (0,7) |

Analizar cuesta entre 40 y 60 ms por página y crece en línea recta. El editor tarda sobre todo en arrancar Chromium.

## Memoria máxima, en MB

| | 30 páginas | 300 | 3000 |
|---|---|---|---|
| Ventana, con Chromium aparte | 334 | 361 | 663 |
| Trabajo: analizar | 241 | 248 | 367 |
| Trabajo: EPUB | 140 | 146 | 235 |
| Trabajo: PDF maquetado | 126 | 306 | 2126 |
| Trabajo: Word | 78 | 88 | 212 |

## Tamaños con 3000 páginas

PDF de partida, 1,8 MB. EPUB, 0,4. Word, 0,3. PDF maquetado, 10,2.

## Qué se cambió con estas medidas

- **La vista previa se paraba 9 s al acabar de abrir un libro de 3000 páginas.** No era la vista: el primer autoguardado copiaba los 47 000 párrafos sin que hubiera ningún cambio, y la lista de palabras de la ortografía se sacaba de una vez en la ventana. Ahora no se copia nada hasta el primer cambio, y las palabras se sacan en un hilo, párrafo a párrafo.
- La lista contaba las palabras del libro entero después de cada edición, un segundo con 3000 páginas. Ahora se recuerdan las de cada párrafo.
- Encender un servidor en la red local podía parar la ventana 9 s, porque Python preguntaba al DNS el nombre del equipo. Afectaba también a «Enviar al móvil».

## Segunda vuelta, 31 de diciembre de 2026

El mismo libro de 3000 páginas. Mediana de 3 repeticiones, con la versión anterior y la nueva alternadas. Estas cifras sustituyen a las de arriba en estos pasos.

| Medida | Antes | Ahora |
|---|---|---|
| Pausa al abrir «Editar texto…» | 4,2 s | 1,5 a 2,3 s; de 0,7 a 0,8 s si ya estaba hecho |
| Pausa al deshacer | 1,2 s | 0,4 s |
| Pausa del informe de calidad | 0,37 s | 0,11 s |
| Memoria del PDF maquetado | 2178 MB | 865 MB |
| Tiempo del PDF maquetado | 65 s | 69 s |

- **PDF maquetado.** Pasadas 400 páginas, el dibujo de cada sección se suelta al paginarla y se rehace al pintarla. El PDF sale igual y tarda un 6 % más.
- **Editor.** La ventana se hace por partes 2,5 s después de abrir el libro, en ratos libres, y espera oculta.
- **Deshacer.** La lista de capítulos cambia solo las celdas distintas, y la clave del informe se calcula una vez.
- **Hilos de cálculo.** El informe y la lista de palabras ceden el paso mientras la ventana va con retraso (`qtk.Pace`). A cambio, el informe de 3000 páginas puede tardar unos segundos más en acabar: de 10 a 15 s antes y de 10 a 19 s ahora, justo después de abrir el libro.
- **Libros de más de 10 000 párrafos.** El recolector de memoria de Python deja de recorrerlos en mitad de una edición.

## Qué se dejó como está

- El PDF en vivo del editor guarda el dibujo de todas sus páginas: lo necesita para repintar solo lo que cambia.
- El editor sigue parando la ventana más de un segundo con 3000 páginas si se abre nada más cargar el libro.

Estas cifras no se comprueban solas: el banco no es parte de la suite.
