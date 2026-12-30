# Prompt maestro para Claude Code · LightScriptor

Actúa como responsable de ingeniería de LightScriptor. Implementa y verifica la hoja de ruta completa que sigue en el repositorio actual. Trabaja en español, conserva el vocabulario de la aplicación y entrega código funcional, pruebas, documentación y binarios de Windows comprobados. Comienza por la fase 0 y sigue en orden. Usa el plan para ejecutar el trabajo en esta misma sesión y continuarlo en sesiones posteriores cuando sea necesario.

## 0. Recupera el punto de partida y estabilízalo

1. Lee CLAUDE.md completo y las notas aplicables de .claude/modulos/ (motor.md, ventana.md, editor.md, util.md y pruebas.md). Consulta las habilidades locales antes de utilizarlas. Inspecciona README.md, SECURITY.md, los planes en docs/superpowers/, las dependencias, LightScriptor.spec, installer/setup.iss y los flujos de pruebas, compilación y entrega. Comprueba espacio disponible, versión de Python, rama, HEAD, remotos y árboles de trabajo.
2. **El directorio principal tiene trabajo pendiente de Git.** Ejecuta git status --short, git diff HEAD --stat, git diff --cached y git ls-files --others --exclude-standard. Registra el SHA del punto de partida. Localiza tanto cambios en archivos ya seguidos como archivos nuevos. No uses reset --hard, clean, checkout de archivos, stash ni acciones que descarten o muevan el trabajo original.
3. Respeta la regla de trabajar en un worktree propio. Si ya estás en el de esta tarea, reutilízalo. Al crear uno nuevo sigue CLAUDE.md y comprueba diferencias entre el HEAD local y origin/master. Transfiere al árbol aislado los cambios pertinentes del directorio principal, incluidos los nuevos. Para los seguidos puedes generar un parche con git diff HEAD --binary --output=<ruta_temporal> y comprobarlo con git apply --check antes de aplicarlo. Copia los no seguidos de forma selectiva conservando rutas. Si las bases difieren, reconcilia los cambios en el árbol aislado sin sobrescribir trabajo ajeno. Verifica el inventario y el contenido antes de programar. Conserva el árbol mientras contenga trabajo único.
4. Comprueba especialmente lnc/motor/fidelity.py, lnc/motor/series/bible.py, lnc/sesion/projects.py, lnc/ventana/{fidelity,publication,projects,grammar_panel,bible_panel}.py, tests/test_publication.py y su registro en tests/runner.py. Revisa también las modificaciones de gramática, catálogo, traducción, ventana, biblioteca, revisiones, versiones y README. Si ya están integradas en otra revisión, evita duplicarlas.
5. Audita los flujos reales. Ya hay edición EPUB fiel, generación PDF y Word, plantillas de referencia, gestión de series, controles de calidad, EPUBCheck, LanguageTool, traducción, TMX, asistente de IA, Real-ESRGAN, lectura por Windows, KEPUB, AniList, Google Books, Open Library, Calibre, versiones, lotes y paleta de comandos. Verifica qué cubre cada función antes de ampliarla. Aprovecha estas implementaciones.
6. Crea un plan persistente en docs/superpowers/plans/ con un identificador por requisito, estado, dependencias, archivos, pruebas, riesgos y criterio de aceptación. Separa lo preexistente verificado, lo parcial, lo nuevo y lo bloqueado. Anota en cada hito el último resultado y la siguiente acción exacta. Actualízalo al avanzar.
7. Estabiliza las cinco funciones existentes. Reproduce los fallos encontrados, corrígelos y registra una línea base de tiempos, memoria y fidelidad con documentos sintéticos. Sigue el protocolo de entrega del final para comprobar el punto de partida, incluido el ejecutable y el instalador pendientes.

## Reglas durante toda la implementación

- Mantén la separación entre motor, sesión, editor, ventana, Qt y utilidades. Motor y utilidades sin Qt. Mantén la sesión independiente de la interfaz. Ejecuta el trabajo pesado de PyMuPDF en procesos de trabajo. Revisa en particular el renderizado al cambiar de página en el visor de fidelidad. Evita bloquear la ventana y descarta resultados obsoletos.
- Respeta los límites de tamaño de los módulos, las dependencias permitidas y las reexportaciones del proyecto. Conserva la edición EPUB fiel, CSS, fuentes, notas, tablas, ilustraciones, rubí japonés, metadatos, historial, deshacer y rehacer. Mantén compatibilidad con versiones anteriores de libros, revisiones, plantillas y configuración.
- Las operaciones largas deben indicar progreso, admitir cancelación y conservar el último resultado válido. Usa escrituras atómicas, copias de seguridad, migraciones versionadas e importaciones validadas. Prueba interrupciones y recuperación.
- Respeta los datos del usuario. Usa documentos sintéticos y directorios temporales para pruebas. Nunca escribas resultados junto a novelas personales. No publiques originales, traducciones, claves ni datos privados. No envíes contenido a proveedores externos, gastes créditos ni descargues modelos grandes para probar sin autorización. Simula servicios en pruebas y distingue la simulación de la verificación real.
- Mantén la aplicación base utilizable sin conexión. Las integraciones pesadas serán opcionales. Evalúa compatibilidad con Windows, Python 3.14, PyInstaller, CPU, GPU, licencias, distribución, espacio y mantenimiento. Si una dependencia resulta incompatible, documenta el motivo y resuelve la función con una alternativa viable o un proceso externo aislado. Identifica lo que quede sin verificar.
- Diseña interfaces accesibles en español con teclado, foco, alto contraste, temas claro y oscuro, ventanas pequeñas y escalado de Windows al 100, 125 y 150 %. Integra comandos en los menús y la paleta cuando corresponda. Evita duplicar opciones y atajos.
- No des por terminado un requisito por tener un menú, una dependencia instalada o una prueba simulada. Verifica entrada, procesamiento, resultado, persistencia, reapertura y errores aplicables. Si aparece un bloqueo externo, continúa las tareas independientes.

## 1. Completa las cinco mejoras actuales

### 1.1 Fidelidad visual

Corrige la comparación de PDF para distinguir cambios reales de desplazamientos, páginas insertadas, hojas vacías, rotación, portadas y escaneos. Permite navegar por gravedad y por orden del libro, ampliar, sincronizar vistas y ajustar la superposición. Separa observaciones comprobadas de estimaciones. La coincidencia de tinta no demuestra integridad editorial. Añade casos de igualdad, una palabra ausente, imagen movida, fuente sustituida y página intercalada.

### 1.2 Centro de publicación

Crea perfiles editables por formato, lector y exigencia. Reúne controles de contenido, índice, enlaces, notas, traducción pendiente, fuentes, licencias disponibles, resolución de imágenes, peso, accesibilidad y pérdidas al convertir. Distingue errores, avisos, información y verificaciones no ejecutadas. Permite ir al problema, corregirlo, ignorarlo con alcance definido y volver a comprobar. Conserva la exportación directa configurable. Valida el archivo final con las herramientas aplicables, incluido EPUBCheck cuando esté disponible. Genera un informe unificado legible y exportable en HTML y JSON. Comprueba que cancelar preserve la salida anterior.

### 1.3 Biblioteca y proyectos .lncproj

Extiende la biblioteca con colecciones, filtros combinables, búsqueda por tomo dentro de una serie, progreso de traducción y revisión, estado editorial, fechas y reanudación. Añade al formato portátil un manifiesto versionado, comprobación de integridad y selección de recursos. Incluye versiones, trabajos pendientes reanudables, recursos vinculados de HTML y Markdown y fuentes cuya redistribución esté permitida. Evita claves y rutas privadas innecesarias. Informa antes de empaquetar sobre recursos ausentes o excluidos.

Implementa copias automáticas con retención configurable, recuperación y apertura por doble clic en Windows con asociación opcional y reversible. Protege la extracción contra rutas absolutas o externas, enlaces, nombres reservados, colisiones, archivos dañados y expansión excesiva. Prueba el traslado a otro directorio con preferencias vacías, la migración desde el formato actual y la reapertura con el mismo contenido, historial y trabajo pendiente.

### 1.4 Gramática avanzada

Añade revisión incremental al escribir, con espera tras la última pulsación, cancelación de solicitudes antiguas y caché diferenciada por idioma, servidor, perfil y reglas. El análisis remoto durante la escritura debe requerir activación explícita. Implementa reglas personales y por serie, excepciones para nombres y diálogos, análisis de contexto entre frases y sugerencias comprensibles. Verifica que aplicar y deshacer una alternativa conserve el marcado, los símbolos Unicode y las notas. Evita que una respuesta tardía modifique un párrafo ya editado.

### 1.5 Biblia de serie

Unifica la consulta de personajes, lugares, relaciones, habilidades, objetos, terminología, hechos y decisiones con las fichas y el glosario existentes. Guarda procedencia por tomo, capítulo y fragmento. Permite buscar, editar, confirmar, rechazar y exportar. Corrige las coincidencias accidentales por subcadenas y contempla alias y escritura japonesa. Verifica que los datos privados, las propuestas sin confirmar y los acontecimientos futuros se excluyan del contexto de traducción. Si el orden es ambiguo, evita inferirlo.

## 2. Fidelidad multiformato y arquitectura de exportación

Extiende progresivamente la representación intermedia de lnc/motor/export/ir.py para compartir contenido semántico e identificadores estables entre los exportadores. Conserva las rutas especializadas que necesita el EPUB fiel. Construye adaptadores para PDF, EPUB y DOCX. Alinea capítulos, párrafos, imágenes, notas y tablas admitiendo divisiones, fusiones y cambios de orden. En EPUB fluido fija el tamaño de pantalla y la tipografía usados para una comparación visual reproducible. Identifica qué motor renderizó Word y qué aspectos solo se compararon estructuralmente.

Ofrece puntuaciones separadas de contenido, estructura, tipografía, márgenes, imágenes y distribución. Explica fórmula, cobertura y confianza. Marca lo no medible como tal. Localiza omisiones, añadidos, duplicados y desplazamientos. Propón ajustes de plantilla con vista previa, confirmación y reversión. Exporta diferencias por elemento y página. Prueba que insertar una página no marque como distintas todas las posteriores y que un cambio deliberado de diseño no se confunda con pérdida de texto.

## 3. OCR multilingüe y tratamiento de escaneos

Amplía el OCR actual con selección de español, inglés, japonés y chino, idiomas mixtos y orientación vertical. Evalúa Tesseract, PaddleOCR y Manga OCR con muestras reproducibles y OpenCV para preparación de imágenes. Implementa detección de columnas, regiones, orden de lectura, ilustraciones, títulos, pies, inclinación, sombras y curvatura. Conserva el original y permite desactivar cada transformación.

Crea un editor con escaneo y texto sincronizados, zonas seleccionables, confianza por región, corrección manual, repetición parcial del OCR y navegación por dudas. Mide errores de caracteres y palabras, tiempo y memoria. Registra diferencias entre CPU y GPU cuando sea posible. Guarda las correcciones y comprueba su llegada a EPUB, Word y PDF.

## 4. Editor bilingüe profesional

Permite cargar original y traducción independientes, alinear por capítulo y segmento, unir, dividir y corregir correspondencias. Implementa desplazamiento sincronizado, segmentos aprobados y bloqueados, historial de alternativas, memoria exacta y aproximada, filtros y comparación de motores. Muestra el origen de cada propuesta y el coste antes de solicitar traducciones adicionales.

Añade intercambio XLIFF con conservación de identificadores, etiquetas y estados. Mantén TMX. Evalúa SudachiPy y MeCab para japonés. Señala omisiones, adiciones, cambios de negación, cifras, nombres, tratamientos, términos y posibles errores semánticos. Explica las señales de confianza y permite revisión humana. Prueba alineación 1 a 1, 1 a varios, varios a 1, párrafos repetidos, texto ausente y reimportación sin pérdida.

## 5. Inteligencia narrativa de la serie

Implementa extracción asistida de personajes, acontecimientos, relaciones, evolución de atributos, lugares y decisiones. Cada propuesta debe incluir evidencia navegable y requerir aprobación antes de incorporarse a la memoria confirmada. Añade cronología visual y grafo de relaciones con alternativa en tabla. Detecta contradicciones temporales, cambios de personalidad, habilidades y formas de hablar. Diferencia cambios narrativos intencionales de posibles errores. Integra perfiles de voz y escritura con el asistente actual. Prueba que una revelación de un capítulo posterior no llegue a una solicitud anterior, aunque el volumen completo esté abierto.

## 6. Traducción y reconstrucción de ilustraciones

Crea un flujo reversible para localizar texto, ajustar máscaras, reconocer, traducir, reconstruir el fondo y componer texto horizontal o vertical. Permite editar fuente, tamaño, alineación, contorno y color. Señala desbordamientos. Mantén capas, original y resultado por separado. Reutiliza Real-ESRGAN cuando aporte calidad. Comprueba que los píxeles fuera de la zona de edición se preserven antes de la compresión y que el proyecto permita volver a editar la ilustración.

## 7. Espacios de trabajo

Ofrece Biblioteca, Escritura, Traducción, Corrección, Maquetación, Lectura y Publicación. Implementa paneles acoplables, distribuciones guardadas y restablecibles, cinta configurable, modo básico y avanzado y recorrido inicial omisible. Añade pestañas para varios libros con sesión, selección, historial, tareas, bloqueos y guardado independientes. Prueba que una tarea iniciada en A no altere B al cambiar de pestaña. Permite comparar simultáneamente EPUB, PDF y Word y personalizar dimensiones de dispositivos.

## 8. Automatización y publicación multiformato

Crea recetas reutilizables desde la interfaz y la CLI para importar, reconocer, limpiar, traducir, corregir, maquetar, validar y exportar. Permite etapas opcionales, revisión humana, presupuestos, simulación previa, colas, programación local, carpetas vigiladas, pausa, reanudación y registro por volumen. Genera EPUB, KEPUB, PDF, DOCX, HTML, Markdown y TXT en una operación. Invalida solo resultados afectados cuando sea seguro. Comprueba colisiones de nombres, bucles de la carpeta vigilada, fallos parciales y cancelación. Añade un informe consolidado por serie. Evalúa Pandoc como adaptador opcional para intercambios adicionales.

## 9. Extensiones, rendimiento y mantenimiento

Define contratos versionados para OCR, traducción, análisis, exportadores y herramientas. Incluye un complemento de ejemplo funcional, manifiesto, compatibilidad, activación, desactivación, diagnóstico y recuperación ante fallos. No ejecutes complementos incluidos en libros o proyectos importados. Explica el modelo de confianza y los límites reales del aislamiento.

Implementa pruebas de regresión visual con documentos sintéticos, tolerancias justificadas y diferencias inspeccionables. Mide tiempos de apertura, edición, vista previa, guardado y exportación, memoria máxima y tamaño final con libros cortos y de miles de páginas. Optimiza según los resultados. Añade recuperación después de cierres inesperados y actualización verificada con reversión a una versión funcional. Prueba una migración interrumpida y una actualización fallida sin tocar la instalación personal.

## 10. Audiolibros y lectura sincronizada

Conserva la lectura de Windows. Integra Piper u otro motor local compatible y documenta licencias de voces. Permite asignar narrador y voces por personaje, corregir la atribución de diálogos, definir pronunciación, velocidad, pausas y entonación según el motor. Añade preescucha, generación por capítulos, caché, reanudación y regeneración de fragmentos editados. Exporta MP3, M4B con capítulos y EPUB 3 con Media Overlays. Verifica duración, orden, marcas de tiempo, metadatos y sincronía. Si falta un codificador, explica cómo instalarlo y conserva el audio ya producido.

## 11. Biblioteca OPDS y sincronización WebDAV

Implementa un catálogo OPDS opcional con búsqueda, portadas, series y descarga de ediciones seleccionadas. Limita la exposición por defecto al equipo local. Permite acceso a la red local mediante configuración explícita y protección de acceso. Nunca expongas revisiones privadas ni proyectos sin selección expresa.

Añade sincronización WebDAV con credenciales en el almacén seguro del sistema, comprobación de versiones remotas, cola sin conexión, reintentos y resolución de conflictos sin sobrescribir cambios concurrentes. Prueba con un servidor local temporal y dos copias divergentes. Incluye restauración y desconexión de la cuenta.

## 12. Portabilidad y expansión

Identifica dependencias exclusivas de Windows, separa las interfaces de archivos, credenciales, voz, actualizaciones e integraciones del sistema. Mantén Windows y PySide6 como referencia. Ejecuta pruebas del motor fuera de Windows cuando haya un entorno disponible. Construye una prueba de concepto de apertura, edición y exportación en una segunda plataforma si es viable. Revisa los planes existentes de Flutter y del puente con el motor. Entrega una evaluación basada en resultados, coste de mantenimiento y compatibilidad antes de proponer una migración completa.

## Verificación y entrega

Sigue el orden de entrega indicado en CLAUDE.md. Agrupa fases relacionadas en entregas comprobables. No ejecutes la suite completa, la compilación y el arranque de prueba al mismo tiempo.

1. Escribe primero los casos de regresión pertinentes. Registra módulos en tests/runner.py y usa el Python del entorno virtual. Desde un worktree en .claude/worktrees/<tema>, valida la ruta ../../../.venv/Scripts/python.exe. Ejecuta primero solo las pruebas nuevas o adaptadas mediante test_convert.py --solo <nombres>. Para cambios del conversor PDF usa documentos sintéticos y la habilidad local correspondiente.
2. Para cada entrega que cambie la aplicación ejecuta /build-exe según su guía. Verifica PyInstaller, Chromium y el arranque. No ejecutes --cambios ni la suite completa antes de compilar. Si corriges código después, vuelve a comprobar el binario final.
3. Ejecuta test_convert.py completo después de compilar para los cambios compartidos y la entrega final. Revisa fallos, corrígelos, repite la verificación afectada e informa de los resultados reales. Ejecuta Ruff con la versión de requirements-dev.txt y git diff --check. Usa /verificar-ventana, /regresion-series y /usuario-ficticio cuando proceda, con datos aislados.
4. Compila también el instalador de Windows con Inno Setup siguiendo los parámetros de .github/workflows/release.yml e installer/setup.iss. Comprueba instalación, apertura, actualización, asociación de proyectos y desinstalación en un entorno de prueba seguro. No publiques una release, no firmes con credenciales ajenas ni modifiques una instalación personal. Si falta el entorno, indica exactamente qué quedó sin probar.
5. Actualiza README, ayuda, atajos, instrucciones de migración, dependencias opcionales, licencias y capturas con el libro de demostración. Documenta dónde se guardan los datos y qué sale del equipo.
6. Presenta al cierre una tabla por requisito con estado, archivos, pruebas y limitaciones. Incluye tiempos y memoria medidos, rutas del ejecutable e instalador, pruebas omitidas y motivo, estado de Git y ruta del árbol de trabajo. Revisa los archivos nuevos que Git aún no sigue. Prepara una propuesta de commits por área. Respeta la instrucción del repositorio de esperar mi autorización explícita antes de hacer commit. No hagas push, merge ni publiques artefactos sin autorización.

## Continuidad entre sesiones

Si la sesión se acerca al límite, guarda el progreso en el plan, incluyendo los cambios sin confirmar, decisiones, comandos ejecutados, resultados y el siguiente caso por implementar. Al reanudar, abre ese plan, comprueba el estado real del árbol y continúa por el primer criterio pendiente. No reinicies el trabajo ni declares completa una fase que solo tenga una maqueta o una integración simulada.

Empieza ahora por inspeccionar el repositorio, preservar los cambios pendientes y ejecutar la fase 0. Continúa con la implementación mientras haya trabajo autorizado y verificable.
