# Fidelidad visual: cómo se mide

«Comparar dos PDF» (`lnc/motor/fidelity/`, ventana en `lnc/ventana/fidelity.py`) compara un original con su resultado. Este documento dice
qué mide cada nota, cómo se calcula y qué no puede asegurar.

## Pasos

1. **Leer** cada página: líneas, letra, imágenes, encabezados y pies repetidos (`sheet.py`).
2. **Emparejar** las páginas por su contenido, no por su número (`align.py`): aguanta hojas añadidas, retiradas, unidas, divididas y
   libros repaginados. Las páginas sin texto se emparejan por su imagen, y se dice.
3. **Repartir** las diferencias de texto entre las páginas (`audit.py`): perdido, añadido, repetido y movido.
4. **Mirar** el aspecto de las parejas que comparten al menos el 80 % del texto (`ink.py`). Una página repaginada no se puntúa por su
   aspecto: no hay nada que comparar.

Las páginas se dibujan de una en una y no se guardan.

## Comparación tolerante y estricta

| Modo | Qué hace | Para qué |
|---|---|---|
| Estricta | Resta las dos imágenes tal cual | Comprobar que dos PDF son el mismo |
| Tolerante | Corrige el desplazamiento y la escala, y cuenta solo la tinta que no tiene otra a un píxel, en celdas de 24 px | Comprobar una conversión |

Cambiar de modo es inmediato: no repite la comparación, solo la gravedad.

### Por qué esa medida

Se probó con 19 parejas de páginas dibujadas para esto. Una medida sirve si ninguna nota de las primeras baja hasta las de las segundas.

- **9 cambios inofensivos**: escaneo a 120 ppp, escaneo a 90 ppp en JPG, escaneo con ruido, medio punto de desplazamiento, desplazamiento de
  2,3 y −7,5 puntos, escala 0,97 y 1,03, y la misma página en una hoja A4.
- **10 cambios reales**: falta una línea, la imagen, el encabezado o la capitular; otra letra; cuerpo un 5 % mayor; interlineado un 6 % mayor;
  margen 8 puntos mayor; otro párrafo; otro texto.

| Medida | Peor nota de un cambio inofensivo | ¿Los separa? |
|---|---|---|
| Diferencia de píxeles | 22,4 % (y un cambio real llega a 99,2 %) | No |
| Diferencia tras encajar | 33,1 % | No: queda el suavizado de las letras |
| Diferencia borrosa (gaussiana) | 43,6 % | No: también borra la línea que falta |
| SSIM por bloques | 27,6 % al escaneo de 120 ppp de la misma página | No: con letra fina sobre blanco, medio píxel cambia la varianza de cada bloque |
| **Tinta sin pareja a un píxel, por celdas** | **100 %** (y ningún cambio real pasa de 98,7 %) | **Sí** |

Sin dependencias nuevas: Pillow y PyMuPDF.

## Notas

Cada nota va de 0 a 100, se redondea hacia abajo (100 es de verdad 100) y lleva su cobertura (qué parte del libro se midió) y su confianza.

| Nota | Peso | Fórmula |
|---|---|---|
| Texto | 35 | palabras del original que siguen ÷ (palabras del original + repetidas de más) |
| Ilustraciones | 20 | las que siguen y en su orden ÷ las del original; con menos resolución, la mitad |
| Estructura y paginación | 15 | páginas con una sola pareja y al menos el 80 % de su texto en ella ÷ páginas de la edición más larga |
| Aspecto | 10 | media de lo que coincide en las páginas comparables a la vista |
| Tipografía | 10 | palabras comunes que conservan familia, cuerpo y énfasis, a partes iguales |
| Márgenes y distribución | 10 | lo que se conserva ÷ lo comprobado (hoja, márgenes, interlineado, encabezado, pie, sitio de las imágenes) |

**Global**: media con esos pesos de lo que se pudo medir. Dos reglas evitan notas halagadoras:

- Nunca supera a la nota del texto.
- Sin texto comprobado, o con menos de 60 puntos de peso medidos, **no hay nota global**: se dice el motivo.

Una nota que solo cubre menos del 20 % del libro no se da.

## Qué está comprobado y qué está estimado

- **Comprobado** (sale de los datos del PDF): texto, número y orden de las imágenes, tamaño de hoja, márgenes, letra.
- **Estimado** (sale de la imagen dibujada): aspecto, desplazamiento, escala, zonas distintas.

Cada diferencia lo dice en el informe y en el archivo exportado (HTML o JSON).

## Límites

- Un original escaneado no tiene texto que comparar: no hay nota de texto ni global, salvo que lleve una capa de OCR.
- Japonés, chino y coreano se comparan letra a letra.
- La nota de tipografía compara nombres de familia: dos fuentes con el mismo dibujo y otro nombre cuentan como distintas.
- Que la tinta coincida no demuestra que el texto esté entero, y al revés. Por eso son notas aparte.

## Coste medido

El 30 de diciembre de 2026, en el equipo de desarrollo: una novela real de 60 páginas a la que se quitó una, 0,10 s de CPU por página y
263 MB de memoria como máximo. Señaló la página que faltaba.
