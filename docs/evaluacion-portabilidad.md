# Evaluación de portabilidad

30 de diciembre de 2026. Windows con PySide6 sigue siendo la referencia y lo único que se distribuye.

**Conclusión:** no conviene migrar. El motor ya funciona en Linux, y la ventana actual también, con lo que ya hay. Si algún día se quiere publicar para Linux, el camino corto es PySide6, no Flutter: falta resolver Chromium, el paquete y la integración continua. Una migración a Flutter obliga a reescribir unas 64 000 líneas de interfaz sin que el usuario de Windows gane nada.

## Qué se probó y dónde

Una máquina virtual de Ubuntu 24.04 (x86_64), con Python 3.14.11, PyMuPDF 2.2 y PySide6 6.12 instalados con `requirements.txt` sin cambiar nada. La máquina era temporal y se borró. No se probó macOS ni ARM: PyMuPDF publica paquetes para macOS arm64 y Linux aarch64, pero nadie los ha ejecutado aquí.

### Prueba de concepto

Con la ventana de verdad sobre una pantalla X virtual, y con un PDF sintético de 30 páginas:

| Paso | Resultado |
|---|---|
| Abrir el PDF y ver los capítulos | bien |
| Cambiar un párrafo y guardar la revisión | bien |
| Exportar EPUB, PDF y Word | bien; `check_epub`, sin problemas |
| Abrir «Editar texto…» | bien, con la hoja de Qt |
| Reabrir el EPUB exportado, con el cambio dentro | bien |
| `main.py convertir` a los tres formatos | bien |

La ventana, la cinta y la hoja se ven como en Windows, con otra letra de sistema.

### Pruebas del motor

Se ejecutaron 908 pruebas: el motor entero, `lnc/sesion` y las herramientas nuevas con su ventana. Pasan 904. Las cuatro que no:

| Prueba | Por qué |
|---|---|
| `test_websheet_draws_titles_as_the_epub`, `test_html_links_stay_readable_on_coloured_boxes` | piden Chromium |
| `test_window_open_file_with_too_long_path` | comprueba el límite de 260 letras de Windows, que allí no existe |
| `test_table_row_taller_than_a_page_goes_on_at_the_top` | mide la altura de una palabra con otra letra, 4 puntos en vez de 3 |

No se pasaron las del editor ni las de la hoja web (`test_editor_*`, `test_web_*`), ni la ventana principal más allá de la prueba de concepto.

La primera pasada, con dos tercios de esas pruebas, dio 47 fallos: 40 eran el primero de esta lista. Los tres primeros arreglos sirven también a Windows:

- **Se perdían las ilustraciones de los PDF.** `_ImageClips` leía el recorte de cada imagen de memoria que MuPDF ya había soltado. En Windows seguía allí por suerte.
- **Un EPUB con una imagen cortada no se abría.** Según la biblioteca de compresión, el error es `BadZipFile` o `zlib.error`, y el segundo no se esperaba. Ahora el libro se abre sin esa imagen, y un proyecto portátil dañado lo dice en español.
- **Los nombres reservados de un proyecto portátil** se miraban con las reglas del sistema donde se abre. Ahora son siempre las de Windows, para que un proyecto hecho en Linux se pueda abrir allí.
- Los procesos de trabajo de Linux heredaban el entorno de cuando arrancó su servidor. Ahora cada uno empieza limpio, como en Windows.
- El primer trabajo con el proceso preparado fallaba: la cola de encargos se borraba antes de que el proceso la abriera.
- Los símbolos dibujados como imagen (♡, ■, ♪) se reconocen con DejaVu Sans, a falta de Segoe UI Symbol.

### Lo que impide publicar hoy en Linux

**Chromium.** PySide 6.12 se cae en Linux al abrir una vista web si hay un filtro de eventos de Python puesto en toda la aplicación. Se reproduce con un programa de veinte líneas ajeno a LightScriptor, y aquí hay cinco filtros así. En Linux la aplicación arranca sin Chromium: la vista previa la dibuja MuPDF y el texto se edita en la hoja de Qt. Se pierden la hoja web y la vista fiel del EPUB. Antes de publicar habría que quitar esos filtros o esperar una corrección de PySide.

## Qué depende de Windows

`lnc/util/system.py` y `lnc/util/credentials.py` reúnen lo que cambia de un sistema a otro. El resto del código les pregunta a ellos.

| Qué | Dónde | En otros sistemas |
|---|---|---|
| Carpeta de datos, candados, cerrar procesos, abrir un archivo o su carpeta, unidades USB | `util/system.py` | hecho para Linux y macOS; en Linux, probado con la suite, salvo las unidades |
| Contraseñas y claves de IA | `util/credentials.py`, `motor/translate/crypto.py` | llavero de macOS o Secret Service; sin almacén, no se guardan y se avisa |
| Letras del sistema | `motor/convert/fonts.py` | hecho |
| Leer en voz alta en el editor | `editor/speech.py` | no: usa System.Speech |
| Voces del audiolibro | `motor/audio/voices.py` | solo Piper |
| Ver el documento con Word | `motor/design/word_pages.py` | no: la vista aproximada sigue |
| Doble clic en `.lncproj` | `util/association.py` | no: la opción no se ofrece. Haría falta un `.desktop` |
| Actualizar desde la aplicación | `util/updater.py`, `installer/` | no: abre la página de la versión |
| Barra de título oscura | `qt/theme.py`, `qt/qtk/application.py` | la pone el sistema |
| Memoria máxima en el registro | `util/registro.py` | no se apunta |

## Flutter y el puente

Los planes de diciembre (`docs/superpowers/plans/2026-12-20-*`, solo en este equipo) se llevaron a cabo y se retiraron el mismo día, en `e38ead8`. Lo que enseñaron:

- El puente funcionaba: un proceso que recibe y contesta líneas JSON, con cancelación y con avisos de progreso. Eran 610 líneas y 531 de pruebas.
- La aplicación tenía 1229 líneas de Dart, 782 de pruebas y 1130 del arranque de Windows. Con eso abría un libro, enseñaba los capítulos y las páginas, cambiaba los datos y generaba el EPUB.
- Faltaba lo demás: el editor, la traducción, la revisión, las series, los diseños, el audiolibro. Hoy esa interfaz son 64 000 líneas (`lnc/ventana`, `lnc/editor` y `lnc/qt`), y el motor, 57 000 más.
- De aquel trabajo queda lo que valía por sí solo: `lnc/sesion`, sin Qt, que usan la ventana, la línea de comandos y las recetas.

## Coste comparado

| | PySide6 en Linux | Flutter con puente |
|---|---|---|
| Código que se aprovecha | todo | motor y `lnc/sesion` |
| Código nuevo | arreglar los filtros, un paquete y su prueba en cada cambio | la interfaz entera, el puente y un editor de texto con formato |
| Lenguajes que mantener | Python | Python, Dart y C++ |
| Qué hay que probar en cada versión | dos sistemas | dos interfaces hasta terminar, y luego dos procesos que se entienden |
| Móvil | no | la interfaz sí; el motor no: PyMuPDF y Python tendrían que ir en un servidor |

## Recomendación

1. Seguir con Windows y PySide6.
2. Añadir a la integración continua un trabajo en `ubuntu-latest` con las pruebas del motor. Es barato y habría encontrado los tres fallos de arriba. No se ha añadido: cambia los controles obligatorios del repositorio.
3. Publicar para Linux solo si alguien lo pide, y después de resolver lo de Chromium.
4. No volver a Flutter salvo que el objetivo sea una aplicación móvil de lectura y revisión, que sería otro producto.
