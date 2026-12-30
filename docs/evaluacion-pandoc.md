# Evaluación de Pandoc

Pandoc 3.15 (Windows x86-64), medido el 2026-12-29 con un libro sintético de 20 capítulos: 1220 párrafos con cursiva y negrita, notas, separadores y una ilustración por capítulo. Cada salida se volvió a leer y se comparó con el Word de LightScriptor mediante `lnc/motor/compare`.

| Desde | A | Tiempo | Texto | Cursivas y negritas | Ilustraciones |
|---|---|---|---|---|---|
| Word | ODT | 2,3 s | 100 % | 100 % | 100 % |
| Word | FB2 | 1,3 s | 100 % | 100 % | 100 % |
| Word | LaTeX | 0,9 s | 100 % | 100 % | 0 % (no van en el archivo) |
| Word | reStructuredText | 1,0 s | 100 % | 100 % | 0 % (no van en el archivo) |
| Word | Typst | 1,5 s | 100 % | 100 % | 0 % (no van en el archivo) |
| Página web | ODT | 1,2 s | 100 % | 99,9 % | 95 % |
| Página web | FB2 | 1,0 s | 100 % | 100 % | 95 % |
| EPUB | ODT | 0,9 s | 100 % | 99,9 % | 91 % |
| EPUB | FB2 | 0,9 s | 100 % | 100 % | 91 % |

No se midieron las alineaciones, los colores ni el tipo de letra. De la página web, Pandoc no pudo volver a leer su propio Typst.

## Decisión

- **No se incluye.** El ejecutable ocupa 251 MB (46 MB comprimido) y su licencia es GPL 2 o posterior. EPUB, KEPUB, PDF, Word, web, Markdown y texto ya salen del motor propio, con más diseño del que Pandoc conserva.
- **Sirve para lo que LightScriptor no escribe.** El complemento de ejemplo `docs/complementos/pandoc` añade ODT y FB2 a «Exportar como» si Pandoc está instalado en el equipo (`winget install JohnMacFarlane.Pandoc`).
- **El origen es el Word** que ya escribe LightScriptor: es el único que conservó todo lo que se midió.
- Se llama con `--sandbox`: así Pandoc no lee más archivos que el que recibe. LaTeX, reStructuredText y Typst quedan fuera del ejemplo: no llevan las ilustraciones dentro del archivo.
