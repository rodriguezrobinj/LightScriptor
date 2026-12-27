# LightScriptor · Auditoría de motores distintos de traducción

27 de diciembre de 2026 · Revisión de referencia `83981c9` · Auditoría de código y pruebas, sin cambios de producción.

## Decisión técnica

Conservar los motores especializados actuales. El mayor beneficio inmediato está en impedir que un fallo deje una exportación mezclada, que una revisión antigua se considere vigente y que un servicio incompleto se interprete como éxito. Después conviene compartir tres piezas pequeñas entre motores: publicación de archivos relacionados, resolución de referencias EPUB y ejecución recuperable de operaciones largas.

El árbol contiene ocho paquetes adicionales (`convert`, `faithful`, `export`, `artwork`, `design`, `typeset`, `quality`, `series`) y tres módulos auxiliares (`grammar`, `online_metadata`, `upscale`). Se revisaron rutas concretas de los once. En conversión se distinguieron PDF, OCR, párrafos y validación EPUB. No se volvió a auditar la traducción.

## Evidencia y límites

**Selección automatizada del repositorio.** 751 pruebas en tres procesos durante 567 segundos. Pasaron 750. La prueba de rendimiento `test_pdf_frames_many_separate_strokes_are_fast` falló una vez y pasó al repetirla sola con el ejecutor del proyecto. No se repitió toda la selección ni se ejecutó la suite completa de la aplicación.

**Marcos PDF.** En `tests/test_pdf_structure_engine.py:194–208`, 2.000 trazos deben producir cero marcos en menos de 300 ms. La primera ejecución produjo el resultado funcional correcto en 401,4 ms. Después de la repetición individual satisfactoria medí cinco ejecuciones más de `_frames`: 95,0, 101,4, 102,3, 151,8 y 100,3 ms. Mediana de 101,4 ms. Había otros procesos de prueba concurrentes durante la primera tanda. Los datos son compatibles con sensibilidad a la carga, sin establecer la causa. Mantener la aserción funcional y añadir un contador de trabajo para la rejilla de `pdf_layout.py:457–498`. Medir el tiempo por separado en condiciones controladas antes de cambiar el umbral.

Los casos de integración más lentos de esta selección incluyeron enlaces HTML sobre cajas de color (65,4 s), menú de exportación y relectura (62,2 s), panel de series (40,4 s), ilustración que identifica el título de capítulo (37,6 s) y presupuesto de arte con ambos escritores EPUB (36,1 s). Son tiempos de pruebas enteras con carga concurrente. No equivalen a la latencia de una función ni justifican por sí solos reescribir el motor.

Pruebas complementarias ejecutadas con libros, archivos, PNG o respuestas sintéticas, temporales y sustitutos locales de servicios. Se inyectaron fallos de escritura, OCR y salida de Real-ESRGAN. Los casos adicionales se ejecutaron fuera de la suite. Se documentan abajo para convertirlos en regresiones. No se midieron servidores reales, GPU, reconocimiento óptico sobre una colección de escaneos ni lectores físicos. No se ejecutó una campaña de conversión de novelas reales ni se compiló el instalador. Los resultados de la auditoría del 25 de diciembre pertenecen a otra ejecución.

**Prioridad alta** indica riesgo para datos, resultados publicados o confianza en una revisión. **Media** corresponde a fallos localizados o recuperables. **Baja** cubre degradación cosmética o casos infrecuentes. «Reproducido» significa que se observó el comportamiento indicado en la función o flujo especificado. Una consecuencia posible en otra capa se identifica por separado.

## 1. Exportación HTML, Markdown, Word y texto

### E1 · Alta · Reproducido en dos formatos

En `lnc/motor/export/files.py:32–46`, `markdown_writer.py:195–204` y `html_writer.py:227–241`, cada ilustración se publica al construir el documento. El reemplazo atómico posterior cubre únicamente el archivo principal.

**Prueba.** Exporté un libro con una ilustración roja. Lo exporté de nuevo con una azul al mismo destino, forzando un error de permisos solo en el reemplazo final del HTML o Markdown. En ambos casos el documento conservó exactamente sus bytes anteriores y la imagen referenciada cambió. El problema afecta a Markdown con exportación de imágenes y HTML con imágenes externas. No se demostró para HTML autocontenido ni DOCX.

**Corrección.** Escribir recursos en una generación nueva e inmutable o usar nombres basados en contenido. Publicar el documento al final, conservar la generación anterior hasta el éxito y limpiar solo recursos propios que ya no tengan referencias. Evitar colisiones entre archivos homónimos de distintos formatos. Usar temporales únicos y coordinar escritores por destino.

**Aceptación.** Interrumpir al escribir la primera y última imagen, antes del reemplazo principal y en una reexportación con menos ilustraciones. Los bytes de la publicación previa deben seguir accesibles. Incluir dos documentos que comparten nombre base y una imagen colocada manualmente por el usuario.

## 2. Series, revisión e identidad del libro

### S1 · Alta · Reproducido en archivo y carpeta

En `lnc/motor/series/files.py:31–60`, para archivos se compara tamaño y los últimos 65.536 bytes. Para carpetas se resumen nombres y tamaños. La fecha no interviene en la aceptación, por diseño.

**Prueba.** En un archivo de 70.000 bytes sustituí los primeros 100 sin alterar su longitud. En una carpeta cambié el contenido de un capítulo de `abc` a `xyz`. En ambos casos `same_pdf` devolvió verdadero. Es posible reutilizar una revisión sobre contenido distinto si también coincide el resto de condiciones. No se comprobó daño en un libro real.

**Corrección.** Mantener el filtro rápido para el catálogo. Antes de aplicar cambios, sincronizar o exportar con una revisión guardada, verificar contenido completo por bloques y, en carpetas, por capítulo. Versionar el identificador y distinguir revisión antigua sin verificación de coincidencia verificada. Evitar invalidar solo por cambios de fecha de OneDrive. Conservar ediciones y ofrecer realineación si el origen cambió.

**Aceptación.** Cambiar inicio, mitad y final sin cambiar tamaño, modificar un capítulo, mover un libro idéntico, tocar solo la fecha y cargar una revisión antigua. Las diferencias reales deben detectarse antes de escribir.

### S2 · Riesgo de consistencia en operaciones de serie

En `series/sync.py:36–57,106–126` hay respaldo y reemplazo por tomo. La fuente de diseño se carga con `_load` y los destinos locales tienen una comprobación adicional. Un fallo intermedio puede dejar tomos ya actualizados y otros pendientes. El resultado parcial está contemplado por el contrato. Verificar también la fuente, presentar un resumen previo, registrar los tomos modificados y permitir reintento selectivo o restauración por operación. Probar bloqueo de un tomo intermedio, origen desactualizado y repetición sin duplicar reglas.

## 3. Gramática con LanguageTool

### G1 · Alta · Reproducido

En `lnc/motor/grammar.py:104–135,191–236`, una respuesta sin `matches` equivale a una lista vacía. Con respuesta simulada `{}`, un texto produjo `(1, 0, 0)` y quedó guardado con cero avisos. Al repetir con un segundo servidor usando el mismo archivo de caché se obtuvo `(0, 0, 0)`. Solo hubo una llamada en total.

**Corrección.** Exigir una lista de coincidencias válida y validar tipos, rangos UTF-16, categorías y sugerencias antes de confirmar un lote. Si el resultado es incompleto, conservar el lote como pendiente. Versionar la caché por idioma, reglas, proveedor y perfil funcional sin guardar secretos. Distinguir una revisión limpia de una omitida.

**Aceptación.** `{"matches":[]}` puede guardarse como limpio. Un objeto vacío, valores nulos, offsets inválidos o datos truncados deben generar un diagnóstico y permitir reintento. Cambiar de perfil incompatible obliga a revisar. Incluir emojis y posiciones junto al límite entre párrafos.

### G2 · Rendimiento y cobertura

`review` sí contabiliza párrafos demasiado largos como omitidos. Proponer división por frase con reconstrucción de posiciones, contexto solapado y eliminación de avisos duplicados. `_save` serializa la caché completa por lote y `_index` vuelve a codificar el párrafo por posición. Medir bytes escritos y CPU en documentos con muchos avisos antes de migrar a guardado incremental y mapas de posiciones reutilizables. Permitir cancelar esperas de cuota.

## 4. Conversión PDF, OCR, párrafos y EPUB

### C1 · Alta para escaneos extensos · Reproducido con fallo inyectado

`lnc/motor/convert/pdf_ocr.py:480–506` captura una excepción de todo el recorrido y devuelve `None`. Con un documento sintético de dos páginas, una primera página con texto reconocido y un error simulado en la segunda, el resultado completo fue `None` tras dos llamadas. Se pierde el trabajo intermedio de esa ejecución. El original no se altera.

**Corrección.** Distinguir motor ausente, error de página, cancelación y error de almacenamiento. Conservar la imagen de la página fallida con su número, marcar que requiere revisión y ofrecer reintento. Guardar puntos de recuperación por grupos de páginas y validar que no cambien cantidad, orden ni geometría. Si el fallo es sistémico, detenerse con un mensaje accionable. No dar por completo un libro con páginas omitidas.

### C2 · Media · Falso positivo reproducido en el validador EPUB

En `convert/epub_checks.py:435–448` se compara el fragmento del enlace con los identificadores sin decodificarlo. Un EPUB generado sin problemas recibió un elemento con `id="café"`. El enlace `#café` pasó y `#caf%C3%A9` produjo «enlace roto». El destino fue idéntico.

**Corrección.** Resolver componentes de ruta y fragmento por separado y decodificar cada componente una vez. Probar caracteres no ASCII, espacios, porcentajes literales, referencias entre capítulos, fragmentos vacíos y destinos realmente ausentes. Mantener una prueba negativa para no ocultar enlaces rotos.

### C3 · Estructura y unión de párrafos

`convert/pdf_paragraphs.py:147,218–256` separa decisiones, muestras de edición y umbral aprendido. Conservar esta arquitectura. No se confirmó un defecto adicional del aprendizaje en esta revisión. Antes de cambiar los umbrales, separar muestras por tipo de maquetación, medir cortes perdidos y uniones falsas sobre páginas distintas a las usadas para ajustar y conservar la explicación de cada decisión. Añadir diálogos con raya, guiones de fin de línea, columnas, títulos ilustrados, páginas mixtas y saltos de página. Perfilar análisis, rasterización y extracción por página por separado.

## 5. EPUB fiel y composición PDF

### F1 · Media · Divergencia reproducida en resolución de recursos

`lnc/motor/faithful/markup.py:155–168` resolvió `other.xhtml?v=1#x` desde `OPS/page.xhtml` como `OPS/other.xhtml?v=1`. `typeset/composer.py:96–102` también conserva la consulta en el nombre y interpreta `//example.org/a` como ruta del libro. En cambio, `convert/epub_checks.py:53–56` elimina consultas en algunas comprobaciones. Se verificó la diferencia en las funciones de resolución. No se demostró pérdida del archivo XHTML original en una reexportación fiel.

### T1 · Media · Pérdida de CSS reproducida en el compositor

En `typeset/composer.py:132–148`, un ZIP sintético con `OPS/style.css` devolvió el estilo al enlazar `style.css` y una cadena vacía con `style.css?v=1`. La lectura fallida se almacena como vacía. Esto puede modificar la composición del PDF. La prueba se hizo antes de renderizar las páginas.

**Corrección conjunta para C2, F1 y T1.** Crear una función sin Qt que distinga recurso interno, externo y datos incrustados. Separar consulta, ruta y fragmento antes de decodificar. Resolver contra el directorio del documento, preservar referencias externas sin descargarlas y conservar el texto original cuando el EPUB se copie sin cambios. Unificar lectores, escritor, comprobador y compositor con una tabla común de ejemplos. Registrar los recursos ausentes con su archivo de origen.

**Aceptación.** Mismo destino en navegación, notas, SVG, CSS, fuentes y enlaces del PDF. Verificar contenido binario idéntico para entradas EPUB sin editar y comparar número de páginas, marcadores, enlaces, notas y texto extraído tras maquetar. Perfilar paginación y composición por separado antes de cachear.

## 6. Diseño y compatibilidad de lectores

### D1 · Media · Reproducido con una regla compartida

En `lnc/motor/design/compile_css.py:209–228`, si un selector de la lista es una capitular flotante, se modifican las declaraciones de todos. Con destino EPUB 2, `p::first-letter, img { float:left; margin: 3em; }` se convirtió en `p:first-letter, img { font-size: 1.6em; }`. La imagen pierde flotación y margen. Separar los grupos afectados antes de degradar, respetando orden, especificidad e importancia.

### D2 · Baja · Reproducido con texto CSS literal

En `design/compile_css.py:120,230`, al adaptar para EPUB 2 una declaración de color y un `content` que contenían el mismo `rgba(0, 0, 0, 0.5)`, ambos acabaron en `#808080`. La cadena entre comillas debía permanecer literal. Transformar únicamente valores de color fuera de cadenas, comentarios y URL. Probar idempotencia, propiedades personalizadas, reglas anidadas y pares de selectores. Se observó en el transformador directo. No se concluye que todas las plantillas lo activen.

## 7. Ilustraciones, portadas y presupuesto de tamaño

### A1 · Media · Reproducido con datos ilegibles

En `lnc/motor/artwork/budget.py:116–121,168–172` la portada se clasifica por su clave sin pasar por la inspección inicial. Una portada con bytes ilegibles lanzó `ArtworkError` al procesar el presupuesto. Los mismos bytes como ilustración ordinaria se conservaron y el informe indicó que cabía. Separar explícitamente «cabe por tamaño» de «imagen legible». Inspeccionar también la portada y elegir una política explícita de bloqueo o conservación con aviso. No sustituir la imagen dañada sin intervención.

### A2 · Riesgo de memoria y precisión del presupuesto

`artwork/budget.py:123–167` conserva versiones codificadas con una caché sin tope durante la búsqueda. Su vida está acotada a la operación, pero puede retener varias copias por ilustración además de los originales. Se procesan hasta cuatro imágenes simultáneas. La búsqueda binaria supone un peso suficientemente monótono. El peso de texto, fuentes y demás recursos se estima en `text_overhead`.

Medir memoria máxima con portadas grandes, manga, imágenes repetidas, transparencias y PNG. Comparar retener solo pesos y la mejor solución frente a la caché actual. Limitar paralelismo por píxeles decodificados y memoria disponible. Comprobar el tamaño final del EPUB ya cerrado antes de afirmar que cumple el límite. Si no cabe, mostrar diferencia y opciones, sin seguir recomprimiendo indefinidamente.

## 8. Ampliación de imágenes con Real-ESRGAN

### U1 · Media · Reproducido con proceso simulado

En `lnc/motor/upscale.py:92–143` simulé un ejecutable que termina con código cero y escribe una salida ilegible. La lectura lanzó `FzErrorFormat` de PyMuPDF en lugar de `UpscaleError`. El bucle de `upscale_many` no aísla ese error. En una tanda puede impedir que el llamador reciba la lista de éxitos anteriores.

**Corrección.** Validar salida, dimensiones, transparencia y canales. Devolver un resultado por imagen con éxito, omitida, limitada o fallida. Guardar las ya completadas y reintentar individualmente. Si falta el dispositivo o falla el entorno completo, detener el lote. Probar salida ausente, corrupta y un fallo entre dos imágenes correctas.

**Capacidad.** `scale_for(100,90,1200)` devuelve 4 por diseño. Una ampliación nominal de 4× se queda en 400 píxeles de lado mayor. Comunicar la resolución efectiva. Medir el coste de lanzar un proceso por imagen antes de evaluar un modo de carpetas que preserve el mapeo de originales. No se midieron tiempos ni calidad de una GPU real.

## 9. Control de calidad editorial

### Q1 · Media · Diferencia reproducida entre capítulos activos y candidatos

En `lnc/motor/quality/engine.py:216–232` las reglas de capítulos cortos y confianza consultan `book.candidates`. Otras reglas de coherencia usan la selección activa `chapters`. En libros sintéticos con 50, 100 y 200 títulos candidatos, un único capítulo activo y «Hola.» bajo cada título, se emitieron respectivamente 50, 100 y 200 avisos de capítulo corto. Si el objetivo es advertir sobre candidatos descartados, conviene separarlos de los avisos del libro exportable.

**Corrección.** Definir una lista única de límites activos para revisar el resultado final y un modo diagnóstico aparte para candidatos. Mantener `chapters=None` como valor por defecto y distinguirlo de una lista vacía. Probar cambio a subtítulo, capítulo manual, título omitido y último capítulo. El control de uno, dos y tres capítulos activos sí incluyó el último.

### Q2 · Coste de recorrido y cachés

La búsqueda del siguiente candidato empieza al principio de `heads` para cada título. Con todos los títulos activos, ese recorrido crece cuadráticamente. La pertenencia a una lista de candidatos también repite comparaciones. Construir una secuencia ordenada de límites más el final del libro y recorrer parejas consecutivas. Usar un conjunto para pertenencia.

**Medición reproducida.** Instrumenté una subclase de lista que contabiliza cuántas posiciones debe visitar una búsqueda de pertenencia según la posición del elemento. Con 100, 200 y 400 títulos candidatos en orden se contabilizaron 10.199, 40.399 y 160.799 posiciones respectivamente en el informe de capa estructural con un capítulo activo. Es trabajo de búsqueda estimado por posiciones, no milisegundos ni tiempo total. Añadir una prueba de crecimiento con un contador equivalente y mantener fijo el conjunto de avisos esperado.

En `convert/memo.py:6–22` una caché llena se vacía entera a las 50.000 entradas. `quality/engine.py:71–91` transfiere cachés entre proceso y ventana. Medir pausas, memoria y tiempo de serialización alrededor del umbral antes de sustituirlo por expulsión gradual o transferencia incremental. Evitar invalidar avisos de todo el libro por un cambio local salvo reglas globales.

## 10. Metadatos en línea

### M1 · Media · Identificador de catálogo convertido en ISBN

`lnc/motor/online_metadata.py:138–142,179–195` toma el primer identificador cuando no hay ISBN-13. Inyecté una entrada de Google Books con tipo `OTHER` y valor `catalog-42`. El resultado contenía `isbn="catalog42"`. Es un riesgo de metadatos erróneos si se acepta la ficha.

**Corrección.** Filtrar por tipo, comprobar ISBN-10/13 y su dígito de control, preservar X final cuando corresponda y dejar el campo vacío ante identificadores ajenos o ambiguos. Probar varias ediciones y autores ausentes. Evitar reemplazar metadatos manuales con valores vacíos.

### M2 · Baja · Pérdida de precisión de fecha

En la misma entrada, `publishedDate="2024-09"` pasó a `2024` por `_format_date` en la línea 30. Conservar mes y precisión en el modelo. Si el formato de destino admite solo año, reducir en la exportación. Probar fecha incompleta, fecha inválida, año, mes y día sin inventar datos.

## 11. Orden propuesto y criterios de cierre

| Orden | Trabajo | Evidencia necesaria |
|---|---|---|
| 1 | E1 y S1. Consistencia de archivos y revisiones | Inyección de fallos en escritura, reemplazo y reapertura. Ninguna publicación anterior cambia al fallar. |
| 2 | G1, C1 y U1. Recuperación por unidad | Una respuesta incompleta no equivale a éxito. Se conservan unidades correctas y se pueden repetir solo las fallidas. |
| 3 | C2, F1 y T1. Referencias EPUB y PDF | Pruebas compartidas de enlaces válidos y rotos, EPUB fiel sin cambios y PDF con CSS y marcadores. |
| 4 | Q1, D1, D2, A1, M1 y M2. Exactitud editorial | Casos anteriores convertidos en pruebas negativas y positivas con resultados esperados explícitos. |
| 5 | S2, G2, A2 y Q2. Rendimiento y operaciones largas | Comparativa reproducible, tres ejecuciones por tamaño, mismas entradas y entorno. Tiempo mediano, pico de memoria, escritura y cancelación. |

**Arquitectura recomendada.** Extraer utilidades de publicación por generación y resolución de recursos dentro de las capas existentes. En `lnc/sesion` compartir progreso, cancelación, resultado por unidad y reanudación para OCR, gramática y ampliación. Conservar las políticas de error de cada dominio. Mantener PyMuPDF en procesos de trabajo y las interfaces de motor sin Qt. No trasladar cada módulo a un servicio separado ni añadir bases de datos a todos sin medición previa.

**Próxima comparación.** Medir calidad en 100, 500 y 2.000 capítulos, gramática en 10.000 y 50.000 párrafos y arte en 25, 100 y 300 ilustraciones con límites de memoria. Para PDF registrar páginas por minuto y fallos por página. Para exportación registrar duración, bytes producidos, imágenes huérfanas y consistencia tras interrupción. Fijar umbrales con la línea base. No atribuir mejoras porcentuales a cambios aún no implementados.

## Repetir la selección de pruebas del repositorio

Desde la raíz en PowerShell:

```powershell
.\.venv\Scripts\python.exe test_convert.py --solo "test_architecture,test_pdf_*,test_artwork_engine,test_epub_*,test_design_engine,test_faithful_epub,test_docx_input,test_ebook_input,test_text_and_export,test_export*,test_quality*,test_series_engine,test_external_tools" --paralelo 3
```

El selector del proyecto acepta nombres de módulos y de funciones. Esta orden cubre las pruebas existentes que coinciden con esos patrones. Las reproducciones adicionales se describen por separado en cada hallazgo.
