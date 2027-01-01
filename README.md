<div align="center">

<img src="docs/logo.svg" alt="LightScriptor" width="112" height="112" />

# LightScriptor

**Aplicación de escritorio para Windows diseñada para convertir, editar, traducir y maquetar novelas ligeras en libros EPUB profesionales.**

[![Plataforma](https://img.shields.io/badge/Windows-10%20%2F%2011%20(64--bit)-0078D6?logo=windows&logoColor=white)](#descargar-y-usar)
[![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)](#ejecutar-y-compilar-desde-el-código)
[![Interfaz](https://img.shields.io/badge/Qt%206-PySide6%20%2B%20Chromium-41CD52?logo=qt&logoColor=white)](#arquitectura-del-proyecto)
[![Licencia](https://img.shields.io/badge/Licencia-GNU%20AGPL%20v3-blue.svg)](LICENSE)
[![Tests](https://github.com/rodriguezrobinj/LightScriptor/actions/workflows/tests.yml/badge.svg)](https://github.com/rodriguezrobinj/LightScriptor/actions/workflows/tests.yml)
[![Releases](https://img.shields.io/github/v/release/rodriguezrobinj/LightScriptor?label=Release&color=success)](https://github.com/rodriguezrobinj/LightScriptor/releases)

[Capturas](#capturas) · [Características](#características-principales) · [Descargar y usar](#descargar-y-usar) · [Perfiles de salida](#perfiles-y-formatos) · [Atajos](#atajos-de-teclado) · [Desarrollo](#ejecutar-y-compilar-desde-el-código) · [Arquitectura](#arquitectura-del-proyecto) · [Apoyar](#apoyar-el-proyecto) · [Licencia](#licencia-y-atribuciones)

</div>

---

**LightScriptor** transforma archivos **PDF**, **Word (`.docx`)**, texto plano (`.txt`), **Markdown (`.md`)**, **HTML**, **FictionBook (`.fb2`)** y **Kindle o Mobipocket sin DRM (`.azw3`, `.azw`, `.mobi`)** de novelas ligeras (especialmente traducciones al español) en libros **EPUB** con texto fluido que se adaptan con limpieza a cualquier pantalla —celular, e-reader, tablet o computadora—, y también permite **abrir y editar archivos EPUB existentes** cambiando solo lo que tocas ([qué conserva y qué no](#qué-conserva-al-editar-un-epub)).

Reúne en un solo flujo todo el proceso editorial de una novela ligera: análisis automático del diseño, OCR para títulos gráficos, edición visual tipo Word con vista previa real en Chromium, corrección ortográfica y de calidad, traducción asistida por IA o traductores clásicos, gestión de series y exportación lista para cada lector.

---

## Capturas

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/principal-oscuro.png">
  <img src="docs/capturas/principal-claro.png" alt="Ventana principal con un libro abierto: lista de capítulos, ilustraciones y separadores, y la misma página en el PDF y en el EPUB" width="100%">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/editor-oscuro.png">
  <img src="docs/capturas/editor-claro.png" alt="Editor de texto: la hoja con la cinta de formato a la izquierda y la página original del PDF a la derecha" width="100%">
</picture>

<table>
<tr>
<td width="50%"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/editor-pdf-oscuro.png">
  <img src="docs/capturas/editor-pdf-claro.png" alt="Editor con la pestaña PDF de salida en tiempo real maquetada con el motor definitivo">
</picture></td>
<td width="50%"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/diseno-impresion-oscuro.png">
  <img src="docs/capturas/diseno-impresion-claro.png" alt="Edición directa sobre páginas reales en el modo Diseño de impresión">
</picture></td>
</tr>
<tr>
<td width="50%"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/calidad-oscuro.png">
  <img src="docs/capturas/calidad-claro.png" alt="Informe de calidad con la nota del libro y un aviso explicado">
</picture></td>
<td width="50%"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/traducir-oscuro.png">
  <img src="docs/capturas/traducir-claro.png" alt="Ventana Traducir con los párrafos pendientes del libro">
</picture></td>
</tr>
<tr>
<td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/ilustraciones-oscuro.png">
  <img src="docs/capturas/ilustraciones-claro.png" alt="Ventana Ilustraciones con las imágenes del libro y su vista previa">
</picture></td>
<td><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/capturas/epub-listo-oscuro.png">
  <img src="docs/capturas/epub-listo-claro.png" alt="Aviso «EPUB listo» tras generar el libro">
</picture></td>
</tr>
</table>

<sub>El libro de las capturas, «El Archivista de Lunaria», está escrito para esta demostración.</sub>

---

## Características principales

### Conversión inteligente de PDF y edición fiel de EPUB
- **Análisis automático de PDF**: detecta capítulos, subtítulos, ilustraciones, separadores de escena, cursivas, negritas, texto centrado y recuadros, eliminando encabezados, pies de página, números de página e índices impresos redundantes. Conserva las láminas de capítulo, los retratos de las fichas de personajes, las notas a pie de página y los enlaces a páginas web.
- **Novelas y cómics escaneados**: la novela sale como texto con sus láminas en su sitio, y el cómic conserva cada página como ilustración.
- **OCR integrado en español**: reconoce automáticamente títulos de capítulo incrustados como imagen usando Tesseract (`tessdata_fast` en español) a través de PyMuPDF.
- **Edición fiel de EPUB**: abre archivos `.epub` ya maquetados (por ejemplo, creados en Sigil o Calibre) y parchea únicamente el texto, los títulos, las secciones o los metadatos modificados, y deja igual los demás archivos del libro: el CSS, las fuentes, el *furigana* y las imágenes ([con estos límites](#qué-conserva-al-editar-un-epub)). Al pasarlo a Word, sus notas son notas al pie de Word. Al pasarlo a EPUB 2, Word, Markdown o web se mantienen las láminas, los iconos, las notas y los enlaces internos. Si prefieres rehacerlo con el estilo, los títulos y los separadores de la aplicación, elige **Estilo de la aplicación** en *Opciones → Aspecto → Diseño de EPUB importados* (o `--estilo-epub app` en la línea de comandos); se puede volver al original cuando quieras.
- **Soporte para EPUB japoneses**: convierte el texto vertical en lectura horizontal de izquierda a derecha y respeta capítulos e ilustraciones del original.
- **Idioma del texto**: el EPUB declara el idioma en que está escrito el libro, aunque el archivo de origen diga otro; así el lector usa su diccionario y su voz.

### Editor visual tipo Word, Código HTML, Vista PDF en vivo y Diseño de impresión
- **Cuatro vistas sincronizadas**: edita en la **Hoja** visual con cinta de formato (`Normal`, `Capítulo`, `Subtítulo`, `Título 3`, `Título 4`, `Cita`), en la **Hoja web** editable renderizada con el CSS real del libro, en **Código HTML** con cabecera editable o directamente sobre las páginas maquetadas en **Diseño de impresión**.
- **Panel lateral configurable con PDF en tiempo real**: compara mientras escribes con la página **Original**, la vista previa **EPUB** en Chromium (`QtWebEngine`), la **Hoja web**, el **PDF** de salida maquetado con el motor real (`lnc/motor/typeset`) o el **Texto original** (cuando hay traducciones). En pantallas anchas se pueden ver simultáneamente el editor, el EPUB y el PDF mediante paneles ajustables o una segunda ventana sincronizada (`↗`).
- **Cómo usar la vista previa PDF en vivo**:
  - **Activarla**: abre el editor (`E`) y pulsa la pestaña **PDF** en el panel derecho (puedes dejarla como predeterminada en *Opciones → Editor → Panel al abrir* y ajustar la espera automática entre 300 y 800 ms, o desactivar **Auto** y refrescar manualmente con **Actualizar**). Funciona con cualquier formato de entrada compatible (PDF, EPUB, Word, TXT, Markdown, HTML), incluso sin Chromium.
  - **Qué implica «Vista provisional»**: en libros extensos, mientras el motor termina la paginación verificada del libro completo, el visor puede mostrar una muestra rápida del capítulo actual etiquetada como **Vista provisional**. Su numeración no es definitiva y se sustituye automáticamente en cuanto finaliza la composición verificada.
  - **Cómo se aplican los ajustes de maquetación**: el botón **Opciones…** del visor abre los ajustes en vivo (papel `A4`, `A5`, `A6`, `B5`, `B6`, `Bunkobon`, `5×8″`, `e-reader 6″`, `Personalizado` y `Como el modelo`, orientación, márgenes, encuadernación, páginas enfrentadas, interlineado, fuente, tamaño, guionado, cabeceras, pies, numeración, inicio en página impar y notas). Mientras previsualizas, el libro no cambia y un aviso indica que la exportación usará el perfil confirmado hasta pulsar **Aplicar al libro** (con **Deshacer ajuste**, **Restaurar valores** y **Cancelar**).
  - **Guías, diagnóstico y comparación**: **Guías** dibuja sobre el visor una capa no destructiva (área segura, caja de texto, márgenes, medianil, líneas base, sangrías, encabezados, pies, imágenes y reserva de notas) junto con incidencias navegables sin alterar jamás el PDF exportado. **Comparar** alinea por contenido el PDF original o un PDF de referencia elegido por el usuario (útil con fuentes EPUB o Word) mediante vista paralela, superposición y diferencias en rojo, permitiendo corregir enlaces dudosos manualmente.
  - **Edición directa en «Diseño de impresión»**: la pestaña **Diseño de impresión** (junto a *Hoja* y *Código HTML*) muestra páginas reales separadas y aplica la escritura, selección entre páginas, pegado con formato, IME, notas y deshacer/rehacer sobre el mismo documento único de la Hoja. Mientras se recalcula el mapa de la revisión actual, permanece en modo de solo lectura seguro con botón directo **Volver a la Hoja**.
  - **Si cierras el editor sin guardar**: descartar cambios cierra la vista previa temporal y deja intactos el libro abierto, su revisión guardada y cualquier PDF exportado previamente (salvo ajustes de maquetación que hayas confirmado explícitamente con **Aplicar al libro**).
- **Herramientas editoriales completas**: explorador de archivos internos del EPUB, notas al pie o al final del libro, tablas, recuadros temáticos (incluyendo estilo *Pantalla de juego*), gestión de ilustraciones (dividir o girar láminas dobles, recortar márgenes blancos, reemplazar y exportar), control de cambios, panel de navegación (`F9`), modo concentración (`F11`) y deshacer/rehacer por capítulo o en todo el libro.
- **Ortografía y sinónimos en español**: verificación con diccionario Hunspell `es_ES`, subrayado al escribir, diccionario compartido por serie y menú contextual de **Sinónimos** (OpenThesaurus).

### Informe de calidad y validación oficial W3C
- **Diagnóstico visual con nota sobre 100**: anillo de puntuación, barras filtrables por tipo de aviso y mapa por capítulo.
- **Más de 70 tipos de aviso**: detecta texto omitido, caracteres rotos, saltos de numeración de capítulos, párrafos partidos o duplicados, números sueltos, texto sin traducir, signos sin pareja, discrepancias con el glosario, variantes de nombres propios, honoríficos inconsistentes, ecos y enlaces residuales.
- **Corrección asistida y exportación**: botón **«Arreglar todos»** con selección por casillas y exportación del informe en **HTML** o **CSV**.
- **Validación con EPUBCheck**: verifica el cumplimiento del estándar oficial del W3C directamente desde la app (descarga opcional bajo demanda; requiere Java).

### Publicación y proyectos

En **Herramientas → Publicación y proyectos**, salvo donde se dice otra cosa.

- **Centro de publicación**: reúne lo que falta antes de publicar, con perfiles por formato, lector y exigencia. Distingue errores, avisos, información y lo que no se pudo comprobar. Lleva al problema, lo deja ignorar en el libro, en el perfil o siempre, y guarda un informe en HTML o JSON.
- **Comparar dos PDF**: pone el original y el resultado lado a lado, superpuestos o en un mapa de diferencias, con el zoom y el desplazamiento a la vez. Da una nota por texto, ilustraciones, estructura, aspecto, tipografía y márgenes, y una global solo si se midió lo bastante. La comparación **tolerante** pasa por alto un desplazamiento o un cambio de resolución; la **estricta**, nada. Filtra por gravedad y tipo, y guarda el informe en HTML o JSON. [Cómo se mide](docs/fidelidad.md).
- **Comparar ediciones**: empareja los párrafos de dos versiones del libro. Como en los PDF, separa lo comprobado de lo estimado.
- **Copia portátil (`.lncproj`)**: el libro con su revisión, sus versiones, la traducción pendiente y los recursos que elijas, con comprobación de integridad. Avisa de lo que queda fuera. **Copias automáticas** guarda y recupera las de cada libro. El doble clic en Windows se activa y se quita en el mismo menú.
- **Biblioteca**: en la pantalla de inicio, colecciones, búsqueda por serie y tomo, y filtros combinables por estado, revisión, traducción y EPUB.
- **Gramática avanzada**: avisos de LanguageTool, reglas propias o de la serie y revisión al escribir, si la activas. Un servidor remoto recibe el texto que se revisa.
- **Biblia de serie** e **Historia y personajes**: hechos, relaciones, cronología y quién habla, con la frase que los prueba. Lo propuesto no entra en la memoria de la serie sin tu aprobación, y al traductor solo llega lo que marcas para traducción y no es de un tomo posterior.
- **Recetas y automatización**: abrir, limpiar, traducir, revisar y exportar a varios formatos en una cola con topes de gasto, horario y carpeta vigilada. Trabaja con la aplicación abierta. Desde la consola, `LightScriptor.exe receta`.
- **Audiolibro**: voces de Windows o Piper, una por personaje, a M4B con capítulos, MP3, WAV o EPUB 3 con el texto sincronizado. [Más detalles](docs/audiolibro.md).
- **Compartir biblioteca (OPDS)** y **Sincronización (WebDAV)**: tu lector descarga los libros que elijas, y la revisión viaja entre tus equipos sin que una pise a otra. [Más detalles](docs/biblioteca-y-sincronizacion.md).
- **Complementos**: programas aparte que añaden formatos o herramientas. Se ejecutan con tus permisos: activa solo los de quien te fíes. [Cómo se hacen](docs/complementos.md).

En **Herramientas** están además **Editor bilingüe** (original y traducción en paralelo, con XLIFF y TMX para OmegaT, Trados o memoQ) y **Escaneo y texto** (corregir el OCR sobre la hoja). En **Ilustraciones**, **Rotular** tapa el texto dibujado y escribe encima su traducción sin tocar la original.

### Espacios de trabajo
- **Modo sencillo** y **modo avanzado**: el sencillo enseña lo de cada día y guarda lo demás tras «Más opciones» y «Mostrar todas las herramientas». Se cambia en **Espacio ▾** o en Opciones, y no toca el libro.
- **Asistente de inicio**: abrir, revisar y convertir el primer libro paso a paso. Es opcional y está en **Ayuda**.
- **Pestañas**: varios libros abiertos a la vez, cada uno con sus trabajos. Tras un cierre inesperado se ofrece recuperarlos.
- **Espacio ▾**: disposiciones para corregir, traducir o maquetar, y las tuyas. **Todas** enseña a la vez el original, el EPUB y el PDF de salida con el tamaño preferido de **Opciones → PDF**; al pasar página en uno, los otros van al mismo párrafo. La pestaña **Word** enseña solo el de salida: el Word se exporta con ese mismo diseño.
- **Recorrido inicial**: enseña las partes de la ventana, desde **Ayuda**.

### Traducción integrada párrafo a párrafo
- **Múltiples motores**: **Google Translate** (vía no oficial sin clave), **[Google Cloud Translation](https://cloud.google.com/translate)**, **DeepL**, **OpenAI (ChatGPT)**, **DeepSeek**, **Claude**, **Gemini**, **OpenRouter** y servidores locales compatibles con OpenAI (**Ollama**, **LM Studio**, etc.).
- **Antigravity, Claude Code y Codex**. En *Opciones → Traducción* selecciona el motor con la etiqueta **(CLI)** para usar la herramienta instalada. Elige **Predeterminado** o un modelo y pulsa **Probar conexión**. El uso puede consumir cuota o saldo. [Configuración de los tres motores](docs/traduccion-operacion.md#motores-cli).
- **OpenCode 2**. En *Opciones → Traducción*, elige **OpenCode (gratuitos)** o **OpenCode (mis proveedores)**, pulsa **Buscar modelos**, elige una ruta y pulsa **Probar conexión**. La prueba envía una frase de ejemplo. La segunda opción utiliza tus cuentas y puede gastar saldo. [Configuración y privacidad](docs/traduccion-operacion.md#opencode-2).
- **Pensada para novelas ligeras**: envía lotes con contexto de párrafos anteriores, protege etiquetas HTML e iconos en línea, aplica el glosario, los personajes y los nombres que ya decidieron los tomos anteriores de la serie (nunca los posteriores), le devuelve a la IA lo que el informe de calidad ve mal, a Google y DeepL les repite con el término ya puesto el párrafo que no respeta el glosario, permite pausar y reanudar guardando cada lote en disco y crea automáticamente una instantánea en **Versiones** antes de aplicar cambios.
- **Coste a la vista**: «Plan y presupuesto…» enseña qué se envía, a dónde y cuántos tokens, con cuatro perfiles de contexto y topes de peticiones, tokens o dinero que no se pasan. «Historial de trabajos…» dice qué se guardó, qué falló y cuánto gastó.
- **Series enteras**: «Traducir la serie…» pone varios tomos en cola, con su orden y sus topes, sin cambiar ningún libro. Con Claude hay además envíos aplazados a mitad de precio.
- Todo el detalle, los archivos que usa y cómo recuperarse de un corte: [Traducción por lotes](docs/traduccion-operacion.md).

### Gestión de series, automatización y envío
- **Memoria de series y AniList**: hereda automáticamente autor, ilustrador, traductor, glosario, diccionario personalizado, reglas de reemplazo, personajes y estilos entre volúmenes; incluye **Panel de serie** y búsqueda de metadatos en **AniList**.
- **Historial de versiones**: guarda, compara y restaura instantáneas del libro sin sobrescribir tu trabajo.
- **Automatización**: conversión por lotes de carpetas completas, **Carpeta vigilada** que convierte automáticamente nuevos PDF y generador de **Volúmenes recopilatorios (Ómnibus)**.
- **Línea de comandos**: `convertir`, `lote`, `calidad` y `omnibus` sin abrir la ventana, a EPUB, Word, página web, PDF, Markdown o TXT, con tema de diseño y peso máximo. Cada libro sale con su revisión guardada, si la tiene, y la orden solo cambia lo que dice. En `cmd`, por ejemplo: `start /wait LightScriptor.exe lote "D:\Novelas" -o "D:\Salida" --theme Pergamino --budget-mb 20 --check-series`. Las opciones de cada orden salen con `-h`.
- **Tipografía y maquetación**: estilos *Clásico*, *Moderno*, *Novela ligera*, *Editorial*, *Novela web* y *Fantasía*, fuentes integradas (**Literata**, **Bitter**, **Liberation Serif** y **Eagle Lake** para títulos) o tipografía propia (`.ttf` / `.otf`), **temas de diseño** de la galería o en archivos `.lnstyle` para compartir con otro tomo o con el equipo, limpieza tipográfica al estilo RAE, página de créditos, sinopsis, índice con tiempo estimado de lectura y envío directo al móvil por **código QR** en red local.
- **Exportación a otros formatos**: Word (`.docx`), página web (`.html`), Markdown y TXT, con los reemplazos, la tipografía, las notas y las tablas del libro.
- **Peso máximo del EPUB**: fija un tope en MB y las ilustraciones ceden lo justo para caber, primero las de blanco y negro.
- **Interfaz moderna**: tema Fluent claro u oscuro (sincronizado con Windows), colores de acento configurables y ventana centralizada de **Opciones** (`Ctrl+,`) con buscador. Cabe en una pantalla de 1366×768, también con el zoom de Windows al 125 %; al 150 % la ventana principal pide unos 1640 px de ancho.

---

## Descargar y usar

> Compatible con **Windows 10 y Windows 11 (64 bits)**. No requiere Python.

Ve a la sección de [**Releases**](https://github.com/rodriguezrobinj/LightScriptor/releases) y elige el formato que prefieras:

### Instalador (recomendado)
1. Descarga **`LightScriptor_<versión>_x64-setup.exe`** y ejecútalo.
2. Por defecto instala para tu usuario (sin pedir permisos de administrador), crea el acceso directo en el Menú Inicio y registra la app en **«Abrir con…»** para archivos PDF, EPUB y Word (`.docx`).
3. Tus preferencias, memoria de series y cachés se guardan en `%APPDATA%\LightScriptor` (migrando automáticamente desde `%APPDATA%\PDF a EPUB` si actualizas desde una versión anterior) y se conservan al actualizar.
4. **Actualizaciones automáticas**: la aplicación comprueba una vez al día si hay una versión nueva en GitHub (configurable en **Opciones › Inicio** y manual en **Ayuda › Buscar actualizaciones…**), verifica su suma `SHA-256` contra `SHA256SUMS.txt` y, desde la primera versión firmada, también quién la firma. Si algo no coincide, no la instala. Si la versión nueva no arranca, el instalador devuelve la anterior.
5. **Desinstalar**: desde *Configuración → Aplicaciones* de Windows. Se borra el programa y se quedan tus libros y la carpeta `%APPDATA%\LightScriptor`; bórrala a mano si no quieres conservar tus ajustes.

### Versión portable (sin instalación)
1. Descarga **`LightScriptor-portable.zip`** y descomprime la carpeta completa en cualquier ubicación (incluida una memoria USB), manteniendo `LightScriptor.exe` junto a su carpeta `_internal`.
2. Ejecuta **`LightScriptor.exe`** y arrastra un libro a la ventana (**PDF**, **EPUB**, **Word**, **Markdown**, **HTML**, **FB2** o **Kindle sin DRM**). Los `.txt` se abren con el botón **Abrir libro…**.
3. Para actualizar, descomprime la versión nueva en otra carpeta y copia dentro tu carpeta `datos`. Para quitarla, borra la carpeta.

### Antes de ejecutarlo: comprueba lo que descargaste

Las versiones publicadas hasta ahora **no llevan firma digital**, así que Windows no puede decir quién las hizo y SmartScreen puede avisar con *«Windows protegió su PC»*. Ese aviso no se debe pasar por alto sin más. Comprueba antes estas tres cosas:

1. **Origen**: descarga solo de [Releases de este repositorio](https://github.com/rodriguezrobinj/LightScriptor/releases). No uses copias de otras páginas, de chats ni de correos.
2. **Integridad**: descarga también `SHA256SUMS.txt` de la misma versión. En PowerShell, en la carpeta de la descarga, compara lo que sale con la línea de tu archivo:
   ```powershell
   Get-FileHash .\LightScriptor-portable.zip -Algorithm SHA256
   Get-Content .\SHA256SUMS.txt
   ```
3. **Procedencia**: con [GitHub CLI](https://cli.github.com/) (`gh auth login` la primera vez), comprueba que lo construyó este repositorio y de qué versión salió. Debe terminar con *Verification succeeded*:
   ```powershell
   gh attestation verify .\LightScriptor-portable.zip --repo rodriguezrobinj/LightScriptor
   ```

Con el instalador es igual: cambia el nombre del archivo por `LightScriptor_<versión>_x64-setup.exe`. En una versión firmada, mira además *Propiedades → Firmas digitales*: el nombre debe ser el que anuncien las notas de esa versión.

> [!WARNING]
> **No lo ejecutes** si la suma no coincide, si la procedencia no se puede comprobar o nombra otro repositorio, si la firma sale como no válida o si tu antivirus lo bloquea. Borra el archivo, vuelve a descargarlo de Releases y, si se repite, [avisa en privado](SECURITY.md).

### Qué conserva al editar un EPUB

Con el diseño **Original del EPUB** (el de fábrica) y salida EPUB 3:

| Qué | Cómo sale |
| :--- | :--- |
| Archivos que no tocas: páginas, CSS, fuentes, imágenes | Con los mismos bytes. El `.zip` que los contiene se vuelve a escribir |
| Página con algo cambiado | Cambian los párrafos editados; el resto de su código sigue igual |
| Metadatos e índice | Se reescriben cuando cambias datos, capítulos o portada |
| Texto japonés vertical | Pasa a horizontal si lo dejas marcado |
| Imágenes | Se tocan solo si pides reducir, recortar, pasar a gris o un peso máximo |

No se conserva todo en estos casos: **Estilo de la aplicación** rehace el libro; las salidas EPUB 2, KEPUB, Word, web, Markdown, TXT y PDF se adaptan a lo que admite cada formato; los libros de maquetación fija y los que usan programas (JavaScript) no están comprobados. Los libros con DRM no se admiten. Trabaja sobre una copia y mira el resultado antes de borrar el original.

### Datos y archivos generados
- **Versión instalada**: guarda las preferencias (`ajustes.json`), la memoria de series, las cachés y el registro (`registro.log`) en `%APPDATA%\LightScriptor`.
- **Versión portable (carpeta `datos` junto al `.exe`)**: guarda toda la configuración dentro de `datos`, así puedes llevar la carpeta completa a otro equipo o USB. Si eliminas `datos`, pasa a usar `%APPDATA%\LightScriptor`. Las claves y contraseñas las cifra Windows para tu usuario: en otro equipo hay que volver a escribirlas.
- Junto a cada libro abierto, el programa guarda su archivo de revisión (`<archivo>.lnepub.json`) y, según lo que uses, la traducción, la gramática y las versiones. Lo que exportas va donde elijas.
- **Temporales**: mientras trabaja, las dos versiones usan la carpeta temporal de Windows (`%TEMP%`, nombres que empiezan por `lnepub-` o `lnc-`) para vistas previas, OCR, audio, sincronización y conversiones; pueden contener texto e imágenes del libro. Se borran al terminar. Si el programa se corta de golpe, el siguiente arranque quita los que tengan más de un día y no sean de otra ventana abierta. En `%TEMP%\LightScriptor` quedan solo los iconos de flechas de la interfaz.
- Las copias automáticas, el audio grabado, la cola de traducción y las recetas van en la carpeta de datos. Las contraseñas y las claves, cifradas por Windows.

### Qué sale del equipo

Nada, salvo que uses una de estas funciones. La primera vez que un texto va a un destino nuevo, la aplicación dice qué envía, a dónde, qué cuesta y qué se guarda, y espera tu permiso. **Ayuda › Qué sale del equipo…** lo enseña todo junto con la política de cada servicio y deja volver a preguntar.

OpenCode vuelve a preguntar si cambias de proveedor en «Mis proveedores» o de modelo en «Gratuitos». En los servidores personalizados de traducción y gramática también cuentan el protocolo, el puerto y la ruta. Al actualizar, los permisos antiguos que no distinguían esos destinos se piden de nuevo. Las recetas automáticas esperan hasta que autorices el envío.

| Función | Qué se envía | A dónde |
| :--- | :--- | :--- |
| Traducir y la ayuda de la IA | El texto, los párrafos de alrededor, el glosario y las notas del perfil. La IA puede recibir capítulos completos de hasta 60.000 caracteres, fichas y datos de otros tomos | Al servicio que elijas |
| … con Ollama o LM Studio | Lo mismo | A ese programa, en tu equipo. Los modelos de Ollama terminados en `cloud` salen a sus servidores |
| … con OpenCode, Antigravity, Claude Code o Codex | Lo mismo | A la herramienta de tu equipo, **que lo reenvía** a su proveedor con tu cuenta |
| … con una pasarela (FreeLLMAPI, OmniRoute) o un complemento | Lo mismo | A un programa de tu equipo que lo reenvía: LightScriptor no sabe a quién ni si lo guarda |
| Gramática avanzada | Los párrafos que se revisan | A LanguageTool en tu equipo o al servidor de *Opciones → Ortografía* |
| Sincronización (WebDAV) | La revisión; el libro original, solo si lo marcas | A tu servidor |
| Compartir biblioteca (OPDS) y «Enviar al móvil» | Los archivos que marques | A los aparatos de tu red local, sin cifrar |
| Datos de la serie y del libro | La serie, el título, el autor y el tomo | AniList, RanobeDB, Open Library o Google Books |
| Letras, extras y actualizaciones | El nombre de la letra o la versión | Google Fonts, GitHub y languagetool.org |

### Programas opcionales

Ninguno viene incluido. La aplicación dice cuál falta y sigue sin él.

| Programa | Para qué |
| :--- | :--- |
| Java | EPUBCheck y LanguageTool en tu equipo |
| Microsoft Word | Ver las páginas de un Word como las pinta Word |
| [Piper](https://github.com/rhasspy/piper) y [ffmpeg](https://ffmpeg.org) | Voces neuronales y audiolibro en MP3, M4B o EPUB |
| Ollama o LM Studio | Traducir e interpretar con modelos en tu equipo |
| Pandoc | ODT y FB2, con el complemento de ejemplo |

### Pasar de una versión anterior

Las revisiones y los ajustes se abren como están. Los `.lncproj` antiguos se leen; los nuevos piden esta versión o una posterior.

---

## Perfiles y formatos

- **Formatos de entrada**: `PDF`, `EPUB` (EPUB 2, EPUB 3 y EPUB japoneses), `Word (.docx)`, Kindle sin DRM (`.mobi`, `.azw`, `.azw3`), `FB2` (`.fb2`, `.fb2.zip`), `TXT`, `Markdown (.md)`, `HTML` y carpetas de capítulos.
- **Formatos de salida**: `EPUB 3`, `EPUB 2`, `KEPUB` (`.kepub.epub` para Kobo), `PDF maquetado` (`A4`, `A5`, `A6`, `B5`, `B6`, `Bunkobon`, `5×8″`, `e-reader 6″`, `Personalizado` y `Como el modelo`; con orientación, márgenes, encuadernación, cabeceras, pies, numeración, páginas enfrentadas, apertura en impar y notas al pie configurables en vivo o en Opciones → PDF), `Word (.docx)`, `TXT`, `Markdown (.md)` y `Página web (.html)`.

| Perfil | Formato | Imágenes | Partición silábica (`pyphen`) | Uso recomendado |
| :--- | :--- | :--- | :---: | :--- |
| **Celular** | EPUB 3 | Color · máx. 1200 px | No | Lectores en Android / iOS |
| **E-reader de tinta** | EPUB 3 | Escala de grises · máx. 1400 px | No | Lectores de tinta electrónica genéricos |
| **Tablet** | EPUB 3 | Color · máx. 2000 px | No | Pantallas grandes e ilustraciones en alta resolución |
| **Kindle** | EPUB 3 | Color · máx. 1600 px | Sí (español) | Envío a Kindle (evita huecos en texto justificado) |
| **Kobo** | KEPUB | Escala de grises · máx. 1400 px | No | Paginación y estadísticas nativas en Kobo |
| **Lector antiguo** | EPUB 2 | Color · máx. 1400 px | No | Dispositivos que no soportan EPUB 3 |

---

### Hacer un PDF con el estilo de otro PDF o Word

Con un libro abierto, entra en **Diseñar plantilla → PDF y Word** y elige **PDF o Word…**. Si tienes las dos versiones del mismo libro, **PDF + Word…** las combina: primero se elige el PDF y luego el Word.

La app mide el modelo y lo guarda en la plantilla:

- la hoja y los márgenes, también si cambian entre páginas pares e impares;
- la letra, el tamaño, el interlineado, el espacio entre letras, la sangría y la separación de los párrafos;
- los títulos, con el número y el nombre del capítulo por separado, su fondo y su adorno, y los subtítulos;
- la letra capital y el separador de escenas;
- los encabezados, los pies y el número de página, con sus logotipos y bandas de color.

A la derecha se ve una página del modelo junto a la misma clase de página de tu libro: inicio de capítulo, página par o página impar. Las páginas de un Word las dibuja Microsoft Word, si está instalado; sin él, el estilo sale igual y solo se ve el resultado. Los textos de encabezados y pies se pueden cambiar; `{title}`, `{chapter}`, `{page}` y los demás campos se rellenan solos.

Después de **Aplicar al libro**, **PDF ▾** ofrece primero **Como el modelo**, con la hoja del documento importado. Los demás tamaños siguen disponibles. Al exportar a Word se conservan también la hoja, los márgenes, los estilos, los encabezados y los pies. El EPUB toma solo los estilos del texto: las páginas las pone el lector.

Límites:

- Si una letra del modelo no está en el equipo, se usa la que traiga el documento, si viene entera y permite instalarse. Si no, la ventana lo avisa, sale la más parecida y **Buscar en Google Fonts** la descarga si es gratuita (solo se envía su nombre). Al exportar a Word, esa letra va dentro del archivo.
- Un PDF escaneado se lee con OCR: se miden sus 20 primeras páginas, puede tardar un par de minutos y la letra es la más parecida del equipo. Con su Word sale más exacto.
- Las líneas pueden partirse en otro punto que en el original.

## Atajos de teclado

<details>
<summary>Ver referencia rápida de atajos (Lista de capítulos, Editor y General)</summary>

#### Lista de capítulos
| Atajo | Acción |
| :--- | :--- |
| `C` / `S` / `X` / `Q` | Marcar fila como **Capítulo**, **Subtítulo**, **Separador** o **Quitar** |
| `I` / `D` / `G` | Marcar como **Ilustración**; en láminas dobles: **Dividir** o **Girar 90°** |
| `F2` (o doble clic) | Renombrar título |
| `E` | Abrir el editor de texto en la fila seleccionada |
| `R` | Marcar o desmarcar como revisado |
| `Alt+↑` / `Alt+↓` | Reordenar filas (también arrastrando) |

#### Editor de texto
| Atajo | Acción |
| :--- | :--- |
| `Ctrl+K` / `Ctrl+I` | Cursiva |
| `Ctrl+N` / `Ctrl+B` | Negrita |
| `Ctrl+S` | Subrayado |
| `Ctrl+T` | Alternar título / párrafo |
| `Ctrl+E` / `Ctrl+D` | Centrar / Alinear a la derecha |
| `Ctrl+J` | Unir con el párrafo siguiente |
| `Mayús+Intro` | Salto de línea dentro del mismo párrafo |
| `Mayús+F3` | Alternar mayúsculas y minúsculas |
| `Ctrl+Alt+-` / `Ctrl+Alt+.` / `Ctrl+Alt+Q` | Insertar raya (`—`), puntos suspensivos (`…`) o comillas (`«»`) |
| `Ctrl+Alt+K` | Insertar enlace |
| `Ctrl+F` / `Ctrl+H` | Buscar / Reemplazar |
| `F7` / `F8` | Ir al cambio siguiente / aviso de calidad siguiente |
| `F9` / `F11` | Panel de navegación / Modo concentración |
| `Ctrl+Intro` | Marcar capítulo como revisado y pasar al siguiente sin revisar |
| `Ctrl+RePág` / `Ctrl+AvPág` | Capítulo anterior / siguiente |
| `RePág` / `AvPág` / `Inicio` / `Fin` (en visor PDF) | Navegar por páginas del PDF de salida |
| `Ctrl++` / `Ctrl+-` / `Ctrl+rueda` (en visor PDF) | Aumentar o reducir el zoom del PDF (25 % – 400 %) |

#### General
| Atajo | Acción |
| :--- | :--- |
| `Ctrl+Z` / `Ctrl+Y` | Deshacer / Rehacer |
| `Ctrl+F` | Buscar en todo el libro |
| `Ctrl+,` | Abrir **Opciones** |
| `Ctrl+T` / `Ctrl+W` | Abrir o cerrar una pestaña |
| `Ctrl+Tab` / `Ctrl+Mayús+Tab` | Pestaña siguiente o anterior |
| `Ctrl+Alt+1` … `8` | Cambiar de espacio de trabajo |

</details>

---

## Ejecutar y compilar desde el código

### Requisitos
- **Windows 10 / 11 (64 bits)**
- **Python 3.14**

### Instalación y ejecución

```powershell
git clone https://github.com/rodriguezrobinj/LightScriptor.git
cd LightScriptor

python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### Pruebas automáticas

La suite incluye más de 1500 pruebas automatizadas en [`tests/`](tests/), un archivo por área (conversión con PDF sintéticos, edición fiel de EPUB, traducción, informe de calidad y pruebas de interfaz Qt *offscreen*):

```powershell
# Ejecución en paralelo (4 procesos)
.venv\Scripts\python.exe test_convert.py

# Ejecución secuencial en un solo proceso
.venv\Scripts\python.exe test_convert.py --paralelo 1

# Solo algunas pruebas: por nombre, módulo o patrón
.venv\Scripts\python.exe test_convert.py --solo test_a,test_b
.venv\Scripts\python.exe test_convert.py --solo "test_pdf_*,test_editor_code"

# Los módulos que aún no pasaron con su código actual
.venv\Scripts\python.exe test_convert.py --si-hace-falta
```

### Compilar el ejecutable, instalador y paquete portable

```powershell
.venv\Scripts\python.exe -m PyInstaller --noconfirm "LightScriptor.spec"
```

- El ejecutable se genera en modo carpeta dentro de `dist\LightScriptor\` (`LightScriptor.exe` junto a `_internal\`, optimizado para el arranque rápido con Chromium).
- **Para compilar el instalador (`setup.exe`)** con [Inno Setup 6](https://jrsoftware.org/isinfo.php):
  ```powershell
  & "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=0.5.0 /DAppNumericVersion=0.5.0.0 installer\setup.iss
  ```
  El instalador queda en `dist\installer\LightScriptor_0.5.0_x64-setup.exe`.
- **Para armar el `.zip` portable**: copia el contenido de `dist\LightScriptor\` junto con `portable\LEEME.txt` y `LICENSE`, crea dentro una carpeta vacía llamada `datos` y comprime la carpeta resultante.
- **Avisos de licencia**: el build los reúne en `_internal\licencias` y falla si falta alguno. Para comprobar un paquete ya hecho, carpeta o `.zip`:
  ```powershell
  .venv\Scripts\python.exe installer\licencias.py comprobar LightScriptor-portable.zip
  ```

### Integración continua y versiones

- **Tests** ([`tests.yml`](.github/workflows/tests.yml)): cada PR y cada push a `master` ejecutan la suite en Windows. Las funciones nuevas y los cambios amplios entran en `master` por PR, con todos los checks en verde; los cambios pequeños y los arreglos urgentes, con push directo.
- **Release** ([`release.yml`](.github/workflows/release.yml)): al empujar un tag `v*`, GitHub fija la versión en `lnc/util/updater.py`, construye el `.exe`, lo firma si hay certificado, comprueba Chromium, compila el instalador `LightScriptor_<versión>_x64-setup.exe` con Inno Setup, arma `LightScriptor-portable.zip`, comprueba los avisos de licencia y el arranque de los dos, genera `SHA256SUMS.txt` y la atestación de procedencia, y publica todo en la release con las notas de los PR. Sin certificado, el tag se detiene salvo que se pida a propósito: [Firma y publicación](docs/firma-y-publicacion.md).
  ```powershell
  git tag v0.5.0; git push origin v0.5.0
  ```
  Ejecutado a mano desde la pestaña *Actions*, deja el instalador, el zip y `SHA256SUMS.txt` como artefactos sin publicar nada.
- **WinGet**: [`installer/winget-manifest.ps1`](installer/winget-manifest.ps1) genera los manifiestos YAML para el primer envío a `microsoft/winget-pkgs` (`rodriguezrobinj.LightScriptor`). Una vez aceptado el paquete y configurado el secreto `WINGET_TOKEN` en el repositorio, el job `winget` de `release.yml` actualiza automáticamente `winget` en cada release estable.
- **Dependabot** ([`dependabot.yml`](.github/dependabot.yml)): cada mes abre PR con versiones nuevas de `requirements.txt` y de las acciones; las tres de PySide6 van juntas. Se fusionan a mano tras probar el `.exe`.
- **Seguridad**: CodeQL analiza el código en cada PR; los fallos se avisan en privado según [`SECURITY.md`](SECURITY.md).

### Diagnóstico y registro

La aplicación guarda un registro rotativo en `registro.log` (junto a los ajustes), accesible desde **Ayuda › Registro de la aplicación**. Para imprimir un resumen de auditoría (errores, congelamientos y operaciones lentas) desde consola:

```powershell
.venv\Scripts\python.exe -m lnc.util.registro
```

---

## Arquitectura del proyecto

El código está en el paquete [`lnc/`](lnc/), por áreas; en la raíz quedan el arranque, el build y las pruebas. Los módulos grandes son subpaquetes de archivos de menos de ~900 líneas cuyo `__init__.py` reexporta sus nombres, así que `convert.analyze` o `app.App` se usan igual que antes.

| Archivo / Carpeta | Responsabilidad |
| :--- | :--- |
| [`main.py`](main.py) | Arranque de la app: `python main.py [libro]`. |
| [`lnc/motor/`](lnc/motor/) | Sin interfaz. `convert/`: análisis de PDF, generación de EPUB 3 / EPUB 2 / KEPUB / PDF, OCR y limpieza tipográfica. `quality/`: ortografía e informe de calidad. `faithful/`: lectura y escritura fiel de EPUB de entrada parcheando solo lo que cambió. `translate/`: traducción por lotes (Google, DeepL, OpenAI, DeepSeek, Claude, Gemini, OpenRouter y APIs locales). `design/`: temas, `.lnstyle` y CSS según el lector. `artwork/`: ilustraciones, portadas y peso del libro. `typeset/`: PDF maquetado. `export/`: Word, Markdown, TXT y página web. `series/`: índice de tomos, canon de nombres y coherencia entre ellos. `grammar.py` (LanguageTool) y `upscale.py` (Real-ESRGAN). |
| [`lnc/sesion/`](lnc/sesion/) | El libro abierto, sin interfaz: `review.py` (la revisión guardada), `conversion.py` (convertir uno, un lote o un ómnibus), `work.py` (proceso de trabajo), `series.py`, `projects.py` y `backups.py` (proyectos y copias), `recipes/`, `opds.py`, `webdav.py` y `sync.py`, y `cli.py` (línea de comandos). |
| [`lnc/ventana/`](lnc/ventana/) | `app/`: ventana principal (`core` con la ventana y un *mixin* por tema), series, lotes, ómnibus, QR y EPUBCheck. Sus diálogos: `options.py` (**Opciones**), `versions.py`, `illustrations.py`, `translation/`, `palette.py` (paleta de comandos) y `report.py` (gráficos del informe de calidad); `rows.py` y `pages.py`, piezas compartidas con el editor. |
| [`lnc/editor/`](lnc/editor/) | **Editar texto…**: `texteditor/` (la ventana), `editor/` (hoja tipo Word y **Código HTML**), `websheet/` (**Hoja web**), `webview/` (Chromium: vista previa del EPUB) y `speech.py` (lectura en voz alta). |
| [`lnc/qt/`](lnc/qt/) | `qtk/`: widgets Qt reutilizables y registro de acciones. `theme.py`: paletas Fluent claro/oscuro y QSS. |
| [`lnc/util/`](lnc/util/) | `sidefiles.py` (archivos junto al libro y ajustes), `registro.py` (registro rotativo, congelaciones y resumen por consola) `updater.py` (actualizaciones desde GitHub Releases), `system.py` y `credentials.py` (lo que cambia de un sistema a otro). [Evaluación de portabilidad](docs/evaluacion-portabilidad.md) · [Rendimiento](docs/rendimiento.md). |
| [`test_convert.py`](test_convert.py) · [`tests/`](tests/) | Lanzador de la suite y las pruebas por área (`test_pdf_*`, `test_epub_*`, `test_window_*`, `test_editor_*`, `test_web_*`…), con sus ayudas en `tests/helpers.py` y el reparto en procesos en `tests/runner.py`. |
| [`fonts/`](fonts/) · [`dict/`](dict/) · [`tessdata/`](tessdata/) | Tipografías SIL OFL, diccionario Hunspell `es_ES` + tesauro de sinónimos y modelo OCR `spa` incluidos. |

---

## Apoyar el proyecto

LightScriptor es gratuito y de código abierto. Si te resulta útil, puedes apoyar su desarrollo con una donación:

[![GitHub Sponsors](https://img.shields.io/badge/GitHub%20Sponsors-Apoyar-EA4AAA?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/rodriguezrobinj)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Invitar%20un%20café-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/rodriguezrobinj)

Dentro de la aplicación: **Ayuda › Apoyar el proyecto**.

---

## Licencia y atribuciones

Este proyecto se distribuye bajo la licencia [**GNU Affero General Public License v3 (AGPL v3)**](LICENSE).

**Ayuda → Motores de traducción y condiciones de uso** reúne las condiciones de cada servicio y los enlaces oficiales. Comprueba la licencia del modelo, el tratamiento del texto y los permisos sobre la obra antes de enviarla o publicarla. Google Translate proporciona la traducción automática de la opción [Google Cloud Translation](https://cloud.google.com/translate). Consulta la [guía de atribución de Google](https://docs.cloud.google.com/translate/attribution) y las [advertencias de publicación de LightScriptor](docs/traduccion-operacion.md#condiciones-y-créditos).

Cada paquete lleva los avisos de lo que incluye en `_internal\licencias` (**Ayuda › Licencias y código fuente**). La lista completa, con versión, licencia y origen, está en [`licencias/componentes.json`](licencias/componentes.json). Los principales:

- [**PyMuPDF / MuPDF**](https://github.com/pymupdf/PyMuPDF) — GNU AGPL v3.
- [**PySide6 / Qt 6**](https://doc.qt.io/qtforpython-6/) — GNU LGPL v3; **QtWebEngine** incluye Chromium y sus componentes, con sus propias licencias.
- [**mobi**](https://github.com/iscc/mobi) (abre Kindle y Mobipocket) — GNU GPL v3.
- [**Pillow**](https://python-pillow.org/), [**fontTools**](https://github.com/fonttools/fonttools), [**loguru**](https://github.com/Delgan/loguru), [**segno**](https://github.com/heuer/segno), [**spylls**](https://github.com/zverok/spylls) y [**Pyphen**](https://pyphen.org/) — licencias libres de cada proyecto; versiones en [`requirements.txt`](requirements.txt).
- [**Python**](https://www.python.org/) y [**PyInstaller**](https://pyinstaller.org/) — PSF y GPL v2 con excepción para lo que empaqueta.
- **Tipografías incluidas** ([`fonts/`](fonts/)): **Literata**, **Bitter**, **Liberation Serif**, **Eagle Lake** y **BIZ UDMincho** (el japonés de los PDF) — SIL Open Font License 1.1.
- **Diccionarios de español** ([`dict/`](dict/)): diccionario ortográfico `es_ES` de [**RLA-ES**](https://github.com/sbosio/rla-es) (GPL v3 / LGPL v3 / MPL 1.1) y tesauro de sinónimos **OpenThesaurus** (LGPL v2.1) — ver [`dict/LICENSE.md`](dict/LICENSE.md).
- **Datos OCR** ([`tessdata/`](tessdata/)): modelo `spa` de [**Tesseract `tessdata_fast`**](https://github.com/tesseract-ocr/tessdata_fast) — Apache License 2.0.
- [**EPUBCheck**](https://github.com/w3c/epubcheck) (W3C, licencia BSD) — validador opcional descargado bajo demanda por el usuario.
