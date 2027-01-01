# Revisión posterior a la auditoría del 31 de diciembre de 2026

Punto de partida `52bf78a`. Esta revisión complementa el [informe original](resultado-auditoria-2026-12-31.md). Las mediciones son locales.

## Escaneos reales

Se usaron dos libros ilustrados de Andersen de 1884 digitalizados por Google y alojados en Wikimedia Commons. Para repetir la prueba, descargar los archivos originales de [La campana, La sombra y otros cuentos](https://commons.wikimedia.org/wiki/File:La_campana,_La_sombra_y_otros_cuentos_(1884).pdf) y [El último sueño del roble y otros cuentos](https://commons.wikimedia.org/wiki/File:El_%C3%BAltimo_sue%C3%B1o_del_roble_y_otros_cuentos_(1884).pdf), en ese orden. Guardarlos fuera del repositorio como `campana.pdf` y `roble.pdf`.

```powershell
.\.venv\Scripts\python.exe -m benchmarks.illustrated_scans C:\pruebas\campana.pdf C:\pruebas\roble.pdf
```

La prueba verifica las sumas de ambos libros, renderiza cada hoja y ejecuta el OCR en español con los ajustes de fábrica. No extrae texto de la capa de búsqueda. Se eligieron las páginas mirando sus miniaturas. Los números corresponden al PDF, desde 1.

| Libro | Páginas con dibujo y texto | Dibujo localizado antes | Después |
| --- | --- | --- | --- |
| La campana | 11, 16, 17, 19, 23, 35, 47, 57, 62, 65, 68, 71, 77, 81, 87 | 10 de 15 | 15 de 15 |
| El último sueño del roble | 11, 17, 21, 22, 23, 33, 37, 43, 60, 70, 75, 81, 83, 87 | 14 de 14 | 14 de 14 |

En cinco páginas de *La campana* los puntos de tinta unían el texto y el grabado. Ahora se buscan los huecos alrededor de la franja de dibujo tolerando pequeñas manchas. El borde negro de la hoja también ocultaba párrafos en la página 22 de *El último sueño del roble*. El OCR pasó de 2 a 641 caracteres en esa página.

Antes, tres encabezados contaban como ilustraciones adicionales. Ahora se conservan como texto. Las páginas de control 12, 27, 44 y 67 de cada libro quedaron sin ilustraciones en ambas pasadas.

Después del ajuste se leyeron otras veinte páginas de texto, las 13, 15, 18, 24, 29, 32, 40, 49, 58 y 73 de cada libro. Las veinte devolvieron texto sin ilustraciones. La prueba incluye ahora las 57 páginas.

Para pasar la comprobación automática debe haber texto y una sola región de ilustración que cubra un punto interior del dibujo, o ninguna en los controles. Una región demasiado grande aún podría pasar. No se midió el error por letra ni se validó el recorte en un EPUB completo. Ambas ediciones pertenecen a la misma colección y sirvieron para ajustar el algoritmo.

## Traducción

En `benchmarks/corpus/translation.json` las nuevas reglas añadieron indicios en 6 de 6 alteraciones de género, 2 de 2 de interlocutor y 3 de 5 de tiempo. La muestra es pequeña. Se comparó la salida de `translate.hints` con las reglas de `voice_hints` activas y desactivadas, sin llamar a ningún proveedor. Los avisos fuertes siguen iguales. Los dos cambios de duración de `translation_fresh.json` no activan estas reglas de tiempo verbal.

Entre las 683 variantes correctas de los cuatro archivos `translation*.json` no aparecieron indicios nuevos en la última pasada. Una versión intermedia que comparaba presente y pasado sin una referencia temporal añadió uno. Se limitó esa regla para admitir el presente histórico. El recuento incluye ejemplos de desarrollo y medidas repetidas, por lo que no estima el rendimiento en libros nuevos.

## Componentes que se reparten

- **Mesa y LLVM.** Las cadenas de `opengl32sw.dll` indican Mesa 11.2.2 y LLVM 3.6.2. La DLL del paquete y la de PySide6 tienen la misma suma SHA-256, registrada en [el inventario](../licencias/componentes.json). Si cambia, el empaquetado pide revisar sus avisos. Se usaron `docs/license.html` y `src/mesa/main/context.c` de [Mesa 11.2.2](https://archive.mesa3d.org/older-versions/11.x/11.2.2/) y la [licencia NCSA de LLVM 3.6.2](https://releases.llvm.org/3.6.2/LICENSE.TXT).
- **mobi 0.4.1.** El paquete declara GPL-3.0-only. Se incluyen también la atribución de KindleUnpack y los avisos BSD de `compatibility_utils.py` y `unipath.py`. El artículo 13 de [GPLv3](https://gcc.gnu.org/onlinedocs/libstdc++/manual/appendix_gpl.html) y de [AGPLv3](https://spdx.org/licenses/AGPL-3.0-only.html) contempla la combinación y conserva los términos de cada parte. Mantener accesibles los fuentes correspondientes y los avisos al distribuir.
- **Qt WebEngine.** En PySide6-WebEngine 6.12.0.140, Chromium 140.0.7339.225, se consultó `canPlayType` en una página local. Devolvió una cadena vacía para H.264 (`avc1.42E01E`) y AAC (`mp4a.40.2`), y `probably` para VP9, Opus y MP3. Esta prueba de reproducción no identifica todas las bibliotecas compiladas ni resuelve patentes. Revisar la [configuración de códecs](https://doc.qt.io/qtforpython-6/overviews/qtwebengine-features.html) y los [avisos de Qt y Chromium](https://doc.qt.io/qt-6/qtwebengine-licensing.html) con el distribuidor.
- **Visual C++.** El paquete local incluye bibliotecas v14 de las versiones 14.44.35211.0 y 14.51.36247.0. Queda por confirmar qué términos permiten al responsable redistribuir las copias concretas que llegan con Python y Qt, así como la aplicación de la excepción de bibliotecas del sistema. Consultar las [condiciones de redistribución de Microsoft](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-180).
- **LightScriptor.** Se conserva `AGPL-3.0-only` tal como figura en el inventario. El titular debe confirmar si también autoriza versiones posteriores. No se modificó la licencia.

Este inventario documenta las comprobaciones técnicas. No certifica el cumplimiento jurídico. Para el certificado de identidad del editor y el ensayo de publicación, ver [Firma y publicación](firma-y-publicacion.md).
