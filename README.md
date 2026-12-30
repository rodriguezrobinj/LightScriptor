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

**LightScriptor** transforma archivos **PDF**, **Word (`.docx`)**, texto plano (`.txt`), **Markdown (`.md`)** y **HTML** de novelas ligeras (especialmente traducciones al español) en libros **EPUB** con texto fluido que se adaptan con limpieza a cualquier pantalla —celular, e-reader, tablet o computadora—, y también permite **abrir y editar archivos EPUB existentes sin pérdida** de su maquetación original.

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
- **Análisis automático de PDF**: detecta capítulos, subtítulos, ilustraciones, separadores de escena, cursivas, negritas, texto centrado y recuadros, eliminando encabezados, pies de página, números de página e índices impresos redundantes. Conserva las láminas de capítulo, los retratos de las fichas de personajes y las notas a pie de página.
- **Novelas y cómics escaneados**: la novela sale como texto con sus láminas en su sitio, y el cómic conserva cada página como ilustración.
- **OCR integrado en español**: reconoce automáticamente títulos de capítulo incrustados como imagen usando Tesseract (`tessdata_fast` en español) a través de PyMuPDF.
- **Edición fiel de EPUB (sin pérdida)**: abre archivos `.epub` ya maquetados (por ejemplo, creados en Sigil o Calibre) y parchea únicamente el texto, los títulos, las secciones o los metadatos modificados, conservando intactos el CSS, las fuentes, el *furigana* y los recursos no editados. Al pasarlo a EPUB 2, Word, Markdown o web se mantienen las láminas, los iconos, las notas y los enlaces internos. Si prefieres rehacerlo con el estilo, los títulos y los separadores de la aplicación, elige **Estilo de la aplicación** en *Opciones → Aspecto → Diseño de EPUB importados* (o `--estilo-epub app` en la línea de comandos); se puede volver al original cuando quieras.
- **Soporte para EPUB japoneses**: convierte el texto vertical en lectura horizontal de izquierda a derecha y respeta capítulos e ilustraciones del original.
- **Idioma del texto**: el EPUB declara el idioma en que está escrito el libro, aunque el archivo de origen diga otro; así el lector usa su diccionario y su voz.

### Editor visual tipo Word, Código HTML y Vista previa en Chromium
- **Tres modos sincronizados**: edita en una hoja visual con cinta de formato (`Normal`, `Capítulo`, `Subtítulo`, `Título 3`, `Título 4`, `Cita`), en la **Hoja web** editable renderizada con el CSS real del libro o directamente en **Código HTML** con cabecera editable.
- **Panel lateral configurable**: compara en tiempo real con la página **Original**, la vista previa **EPUB** renderizada en Chromium (`QtWebEngine`) o la **Hoja web**, con soporte para modo oscuro y notas emergentes.
- **Herramientas editoriales completas**: explorador de archivos internos del EPUB, notas al pie o al final del libro, tablas, recuadros temáticos (incluyendo estilo *Pantalla de juego*), gestión de ilustraciones (dividir o girar láminas dobles, recortar márgenes blancos, reemplazar y exportar), control de cambios, panel de navegación (`F9`), modo concentración (`F11`) y deshacer/rehacer por capítulo o en todo el libro.
- **Ortografía y sinónimos en español**: verificación con diccionario Hunspell `es_ES`, subrayado al escribir, diccionario compartido por serie y menú contextual de **Sinónimos** (OpenThesaurus).

### Informe de calidad y validación oficial W3C
- **Diagnóstico visual con nota sobre 100**: anillo de puntuación, barras filtrables por tipo de aviso y mapa por capítulo.
- **Más de 70 tipos de aviso**: detecta texto omitido, caracteres rotos, saltos de numeración de capítulos, párrafos partidos o duplicados, números sueltos, texto sin traducir, signos sin pareja, discrepancias con el glosario, variantes de nombres propios, honoríficos inconsistentes, ecos y enlaces residuales.
- **Corrección asistida y exportación**: botón **«Arreglar todos»** con selección por casillas y exportación del informe en **HTML** o **CSV**.
- **Validación con EPUBCheck**: verifica el cumplimiento del estándar oficial del W3C directamente desde la app (descarga opcional bajo demanda; requiere Java).

### Publicación y proyectos

En **Herramientas → Publicación y proyectos** se encuentran las siguientes funciones.

- **Comparar dos PDF** ordena las páginas por coincidencia visual y permite alternar entre el original, el resultado, la superposición y las diferencias en rojo. También se puede iniciar desde el resultado de la exportación PDF. La comparación usa el número de página y la diferencia de color relativa a la tinta de ambas hojas. Un cambio de paginación reduce la coincidencia. El recuento de palabras usa el texto extraíble del libro completo y no demuestra por sí solo que se haya perdido contenido.
- **Centro de publicación** filtra los avisos por gravedad, reúne las advertencias del formato elegido y permite ir al texto con doble clic. La casilla de revisión automática se aplica a las exportaciones individuales de la ventana principal. La comprobación del archivo EPUB generado se mantiene en el resumen de salida.
- **Estado editorial** asigna una etapa al tomo. En la biblioteca se puede buscar por estado, título, serie o archivo. **Guardar copia portátil** crea un archivo `.lncproj` con la fuente, la revisión actual y las imágenes y archivos añadidos que gestiona la aplicación. Incluye las notas privadas de la revisión. No incluye el historial completo de versiones, los trabajos de traducción, las fuentes externas ni los archivos externos enlazados desde HTML o Markdown. **Abrir proyecto portátil** crea una copia en una subcarpeta nueva. Los cambios posteriores se guardan en esa copia. Para trasladarlos, vuelve a empaquetarla.
- **Gramática avanzada** muestra los avisos de LanguageTool y permite aplicar una de sus alternativas cuando se conserva el marcado. La revisión intensiva solicita el nivel `picky` y guarda su propia caché. El servidor se elige en Opciones → Ortografía. Los servidores remotos reciben el texto que se revisa.
- **Biblia de serie** muestra el contexto del capítulo y permite registrar hechos y decisiones. Guarda la serie y el número en los datos de cada tomo. Solo los hechos marcados para traducción se incorporan al contexto de tomos posteriores numerados cuando se menciona el tema. La casilla está desactivada por defecto. Si se utiliza un traductor remoto, ese contexto puede enviarse al proveedor.

### Traducción integrada párrafo a párrafo
- **Múltiples motores**: **Google Translate** (gratuito, sin clave), **Google Cloud**, **DeepL**, **OpenAI (ChatGPT)**, **DeepSeek**, **Claude**, **Gemini**, **OpenRouter** y servidores locales compatibles con OpenAI (**Ollama**, **LM Studio**, etc.).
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
- **Interfaz moderna**: tema Fluent claro u oscuro (sincronizado con Windows), colores de acento configurables y ventana centralizada de **Opciones** (`Ctrl+,`) con buscador. Cabe en pantallas pequeñas y con el zoom de Windows al 125 y al 150 %.

---

## Descargar y usar

> Compatible con **Windows 10 y Windows 11 (64 bits)**. No requiere Python.

Ve a la sección de [**Releases**](https://github.com/rodriguezrobinj/LightScriptor/releases) y elige el formato que prefieras:

### Instalador (recomendado)
1. Descarga **`LightScriptor_<versión>_x64-setup.exe`** y ejecútalo.
2. Por defecto instala para tu usuario (sin pedir permisos de administrador), crea el acceso directo en el Menú Inicio y registra la app en **«Abrir con…»** para archivos PDF, EPUB y Word (`.docx`).
3. Tus preferencias, memoria de series y cachés se guardan en `%APPDATA%\LightScriptor` (migrando automáticamente desde `%APPDATA%\PDF a EPUB` si actualizas desde una versión anterior) y se conservan al actualizar.
4. **Actualizaciones automáticas**: la aplicación comprueba una vez al día si hay una versión nueva en GitHub (configurable en **Opciones › Inicio** y manual en **Ayuda › Buscar actualizaciones…**), verifica su suma `SHA-256` contra `SHA256SUMS.txt` y aplica el instalador automáticamente.

### Versión portable (sin instalación)
1. Descarga **`LightScriptor-portable.zip`** y descomprime la carpeta completa en cualquier ubicación (incluida una memoria USB), manteniendo `LightScriptor.exe` junto a su carpeta `_internal`.
2. Ejecuta **`LightScriptor.exe`** y arrastra un archivo **PDF**, **EPUB**, **Word (`.docx`)**, **TXT** o **Markdown** a la ventana.

> [!NOTE]
> **Aviso de Windows SmartScreen**: al no estar firmado con un certificado comercial, Windows puede mostrar *«Windows protegió su PC»*. Pulsa **Más información** y luego **Ejecutar de todas formas**. El primer arranque puede tardar unos segundos.

### Datos y archivos generados
- **Versión instalada**: guarda las preferencias (`ajustes.json`), la memoria de series, las cachés y el registro (`registro.log`) en `%APPDATA%\LightScriptor`.
- **Versión portable (carpeta `datos` junto al `.exe`)**: guarda toda la configuración dentro de `datos`, así puedes llevar la carpeta completa a otro equipo o USB. Si eliminas `datos`, pasa a usar `%APPDATA%\LightScriptor`.
- Junto a cada libro abierto, el programa guarda su archivo de revisión (`<archivo>.lnepub.json`) y el EPUB o PDF generado.

---

## Perfiles y formatos

- **Formatos de entrada**: `PDF`, `EPUB` (EPUB 2, EPUB 3 y EPUB japoneses), `Word (.docx)`, Kindle sin DRM (`.mobi`, `.azw`, `.azw3`), `FB2` (`.fb2`, `.fb2.zip`), `TXT`, `Markdown (.md)`, `HTML` y carpetas de capítulos.
- **Formatos de salida**: `EPUB 3`, `EPUB 2`, `KEPUB` (`.kepub.epub` para Kobo), `PDF maquetado` (`A5`, `B6`, `Bunkobon`, `5×8″`, `e-reader 6″`, `A4`; con cabeceras, márgenes espejo y notas al pie si se eligen en Opciones → PDF), `Word (.docx)`, `TXT`, `Markdown (.md)` y `Página web (.html)`.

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

#### General
| Atajo | Acción |
| :--- | :--- |
| `Ctrl+Z` / `Ctrl+Y` | Deshacer / Rehacer |
| `Ctrl+F` | Buscar en todo el libro |
| `Ctrl+,` | Abrir **Opciones** |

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

### Integración continua y versiones

- **Tests** ([`tests.yml`](.github/workflows/tests.yml)): cada PR y cada push a `master` ejecutan la suite en Windows. Las funciones nuevas y los cambios amplios entran en `master` por PR, con todos los checks en verde; los cambios pequeños y los arreglos urgentes, con push directo.
- **Release** ([`release.yml`](.github/workflows/release.yml)): al empujar un tag `v*`, GitHub fija la versión en `lnc/util/updater.py`, construye el `.exe`, comprueba Chromium, compila el instalador `LightScriptor_<versión>_x64-setup.exe` con Inno Setup, arma `LightScriptor-portable.zip`, genera `SHA256SUMS.txt` y publica todo en la release con las notas de los PR:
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
| [`lnc/sesion/`](lnc/sesion/) | El libro abierto, sin interfaz: `review.py` (la revisión guardada), `conversion.py` (convertir uno, un lote o un ómnibus), `work.py` (proceso de trabajo), `series.py` y `cli.py` (línea de comandos). |
| [`lnc/ventana/`](lnc/ventana/) | `app/`: ventana principal (`core` con la ventana y un *mixin* por tema), series, lotes, ómnibus, QR y EPUBCheck. Sus diálogos: `options.py` (**Opciones**), `versions.py`, `illustrations.py`, `translation/`, `palette.py` (paleta de comandos) y `report.py` (gráficos del informe de calidad); `rows.py` y `pages.py`, piezas compartidas con el editor. |
| [`lnc/editor/`](lnc/editor/) | **Editar texto…**: `texteditor/` (la ventana), `editor/` (hoja tipo Word y **Código HTML**), `websheet/` (**Hoja web**), `webview/` (Chromium: vista previa del EPUB) y `speech.py` (lectura en voz alta). |
| [`lnc/qt/`](lnc/qt/) | `qtk/`: widgets Qt reutilizables y registro de acciones. `theme.py`: paletas Fluent claro/oscuro y QSS. |
| [`lnc/util/`](lnc/util/) | `sidefiles.py` (archivos junto al libro y ajustes), `registro.py` (registro rotativo, congelaciones y resumen por consola) y `updater.py` (actualizaciones desde GitHub Releases). |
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

Incluye o utiliza los siguientes componentes y recursos de terceros:

- [**PyMuPDF**](https://github.com/pymupdf/PyMuPDF) — GNU AGPL v3.
- [**PySide6 / Qt 6 y QtWebEngine**](https://doc.qt.io/qtforpython-6/) — GNU LGPL v3.
- [**Pillow**](https://python-pillow.org/), [**segno**](https://github.com/heuer/segno), [**spylls**](https://github.com/zverok/spylls) y [**Pyphen**](https://pyphen.org/) — dependencias Python fijadas en [`requirements.txt`](requirements.txt).
- **Tipografías incluidas** ([`fonts/`](fonts/)): **Literata**, **Bitter**, **Liberation Serif** y **Eagle Lake** — SIL Open Font License 1.1.
- **Diccionarios de español** ([`dict/`](dict/)): diccionario ortográfico `es_ES` de [**RLA-ES**](https://github.com/sbosio/rla-es) (GPL v3 / LGPL v3 / MPL 1.1) y tesauro de sinónimos **OpenThesaurus** (LGPL v2.1) — ver [`dict/LICENSE.md`](dict/LICENSE.md).
- **Datos OCR** ([`tessdata/`](tessdata/)): modelo `spa` de [**Tesseract `tessdata_fast`**](https://github.com/tesseract-ocr/tessdata_fast) — Apache License 2.0.
- [**EPUBCheck**](https://github.com/w3c/epubcheck) (W3C, licencia BSD) — validador opcional descargado bajo demanda por el usuario.
