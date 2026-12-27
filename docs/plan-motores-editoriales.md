# LightScriptor · Plan de implementación de los motores editoriales

27 de diciembre de 2026 · Base de la auditoría `83981c9` · Pendiente de ejecución

[Auditoría de referencia](auditoria-motores-2026-12-27.md) · [Instrucciones para Claude Code](prompt-claude-motores-editoriales.md)

## 1. Objetivo y alcance

Proteger publicaciones y revisiones, recuperar operaciones largas por unidad, unificar la interpretación de recursos EPUB, reducir avisos incorrectos y medir rendimiento en libros extensos. Mantener las interfaces de conversión, edición, ventana, línea de órdenes y exportación. Cubrir los 19 apartados de la auditoría de los ocho paquetes y tres módulos auxiliares distintos de traducción.

La sesión de traducción ya implementa su propio plan. Quedan fuera de este encargo sus solicitudes, claves, presupuestos, perfiles, memoria narrativa, tablas, interfaz, modelos y pruebas nuevas. La integración futura de tareas de traducción con una vista de progreso común requiere una decisión posterior basada en los contratos terminados. Este plan puede completarse sin esa integración.

**Cómo usar el plan.** Cada casilla representa trabajo pendiente. Marcarla en la copia del árbol de implementación al adjuntar evidencia al registro de avance. Cada apartado reproducido requiere primero una prueba de regresión con control positivo. Para hipótesis de rendimiento, recoger línea base antes de elegir una optimización. Si el defecto ya se corrigió, demostrarlo y conservar la cobertura.

## 2. Coordinación con trabajos existentes

Al preparar este plan se observaron estos árboles. Son una fotografía local y pueden haber cambiado. Volver a comprobar antes de crear el árbol propio, al inicio de cada fase y antes de cualquier integración.

| Área | Trabajo observado | Límite operativo |
|---|---|---|
| Traducción | `feat/traduccion-por-lotes`, árbol `.claude/worktrees/traduccion-ia`. Incluye planificador, ejecutor, presupuesto, contexto y sesión de traducción. | No modificar `lnc/motor/translate/`, `lnc/sesion/translation/`, `lnc/ventana/translation/`, pruebas o documentación de traducción. No importar código pendiente desde el árbol vecino. |
| Archivos transversales | En traducción se observaron cambios en `lnc/util/sidefiles.py`, `lnc/qt/theme.py`, `lnc/ventana/app/core.py`, `editing.py` y `tests/runner.py`. | Usar API pública de la base propia. Añadir casos a módulos de pruebas ya registrados cuando tengan el mismo ámbito. Aplazar cambios de registro o infraestructura que se solapen. |
| Editor y CSS | Árbol `.claude/worktrees/editor-css-marco`. Se observaron cambios en editor, `convert/{__init__,markup,model}.py`, `export/tables.py`, `faithful/{markup,reader,writer}.py`, `quality/{engine,spelling}.py`, `sesion/review.py` y `tests/test_faithful_epub.py`. | Preparar contratos, ejemplos y módulos independientes. Para los archivos compartidos, verificar primero la versión integrada o que su propietario haya liberado la ruta y exista una base compatible. No revertir las correcciones del editor. |

- [ ] Crear un árbol propio según las normas de Claude Code, por ejemplo `feat/motores-editoriales`. Leer los tres documentos desde la raíz original si aún no pertenecen al commit. No copiar archivos de implementación de otras sesiones.
- [ ] Mantener una tabla de propiedad por ruta con fecha, base, propietario y estado de integración. Tratar los archivos nuevos sin seguimiento como cambios. Un árbol separado previene sobrescritura directa pero no elimina conflictos posteriores.
- [ ] Respetar la exclusión de escritura de la skill `orquestar` en todo el repositorio. Mientras otro agente escribe, limitarse al análisis de solo lectura. No ejecutar simultáneamente suite, compilación o pruebas de ejecutable que compartan recursos. No detener procesos ajenos.
- [ ] Si una ruta está ocupada, continuar con otra tarea independiente permitida. Para desbloquear la integración, contrastar el contrato con la base disponible, revisar el diff y repetir pruebas. Si depende de código aún no disponible, dejar un caso reproducible con ruta, dependencia y paso exacto de reanudación. No marcarlo como resuelto.

## 3. Arquitectura y decisiones comunes

| Capa | Responsabilidad |
|---|---|
| `lnc/motor` | Algoritmos sin Qt, validadores y resultados tipados. Cada motor decide qué constituye éxito, fallo recuperable o error global. |
| `lnc/sesion` | Coordinación de operaciones recuperables sobre un libro, versiones de entrada, artefactos, cancelación y reanudación. Reutilizar `work.py`, `conversion.py` y `series.py`. |
| `lnc/ventana` | Mostrar progreso y decisiones, sin procesar imágenes ni escribir grandes conjuntos en el hilo Qt. Reutilizar `app/workers.py` y los diálogos actuales. |
| Adaptadores y CLI | Mantener firmas y tipos actuales cuando exista un consumidor. Traducir resultados enriquecidos a la interfaz antigua de forma explícita e informar los parciales. |
| Pruebas | Casos sintéticos deterministas, directorios temporales, reloj y procesos sustituibles. Separar integración local y mediciones de la suite reproducible sin red. |

### Contrato de operaciones recuperables propuesto

- **Trabajo** con ID, motor, versión de esquema, huella de origen, opciones pertinentes sin secretos, orden de unidades y fecha. **Unidad** con ID estable dentro de la revisión, entrada, intento, estado, diagnóstico y referencia al artefacto. Usar números de página, claves de imagen o rangos de texto según corresponda.
- Estados de unidad: pendiente → ejecutando → validada → guardada. Salidas alternativas: omitida con motivo, requiere revisión, reintento, fallida o cancelada. Una unidad interrumpida se reconcilia con el artefacto guardado antes de repetirla. El trabajo puede quedar parcial aunque la barra llegue al final.
- Guardar artefactos grandes en archivos locales de trabajo y metadatos en un manifiesto versionado o en almacenamiento incremental si las mediciones lo justifican. Escribir a un temporal único, validar, publicar y después confirmar la unidad. Al reiniciar comprobar integridad y correspondencia con la entrada. No usar la caché descartable como único ejemplar de una edición manual.
- Diseñar una interfaz pequeña para progreso, cancelación, persistencia y resumen. Reutilizar la ejecución actual en proceso separado para PyMuPDF. Mantener `done`, `progress`, `error` y `log` compatibles. No crear otro ejecutor de traducción, un servidor, un proceso permanente o una base obligatoria compartida por toda la aplicación.
- Una pausa impide iniciar más unidades. Cancelar libera solo los procesos hijos del trabajo propio y conserva lo confirmado. Al cerrar, comunicar qué es recuperable. Limpiar exclusivamente artefactos identificados como propios, sin borrar publicaciones, respaldos ni rutas del usuario.

## 4. Itinerario y dependencias

| Entrega | Fases | Condición para iniciar |
|---|---|---|
| A · Proteger publicaciones y decisiones | P0, P1, P2, P3 | Línea base disponible. E1, S1 y G1 se pueden abordar independientemente. |
| B · Recuperar operaciones largas | P4, P5, P6 | Casos de fallo de G1, C1 y U1 definidos. Validar el contrato en un motor antes de extenderlo. |
| C · Coherencia en EPUB, PDF y diseño | P7, P8 | Tras P0 puede adelantarse trabajo sin solapamientos. Integrar EPUB fiel cuando estén libres sus rutas. |
| D · Calidad, estructura y catálogo | P9, P10, P11 | P10 y P11 pueden adelantarse. P9 depende de las rutas compartidas del editor. |
| E · Integración y distribución | P12 | Pruebas de cada área, compatibilidad de contratos y revisión de cambios concurrentes. |

### P0 · Descubrimiento, pruebas y línea base

- [ ] Revisar instrucciones del proyecto, mapa de importaciones, exportaciones públicas y consumidores en ventana, CLI, editor, versiones, procesos y ejecutable. Localizar cada función por nombre en la revisión real.
- [ ] Crear `docs/avance-motores-editoriales.md` en el árbol propio. Registrar por ID hipótesis, prueba inicial, acción, prueba final, archivos, riesgo residual y estado. Anotar revisión, intérprete, dependencias, opciones y concurrencia del entorno.
- [ ] Preparar datos sintéticos con semilla fija: archivos y carpetas del mismo tamaño, ilustraciones rojas y azules, EPUB con notas y enlaces, PDF mixto, texto con emojis, capítulos activos y omitidos, CSS agrupado y respuestas de catálogo. Trabajar en temporales con preferencias aisladas.
- [ ] Medir por separado CPU, duración, memoria máxima del proceso y sus hijos, bytes escritos, progreso y tiempo de cancelación. Reutilizar mediciones del proyecto. Para rendimientos usar al menos tres repeticiones comparables y distinguir caché fría de caliente.
- [ ] Ejecutar la selección de referencia cuando el entorno esté disponible. La auditoría encontró 750 éxitos entre 751 casos y una prueba de 2.000 trazos que pasó aislada. Es una referencia histórica. Conservar cualquier fallo previo con diagnóstico.

**Salida.** Registro reproducible, rutas en conflicto identificadas y lista de casos que fallan en la base propia. Diferenciar defecto confirmado, decisión de producto y riesgo pendiente de medición.

### P1 · Publicaciones consistentes de HTML y Markdown · E1

**Inicio.** `lnc/motor/export/files.py`, `html_writer.py`, `markdown_writer.py`, consumidores de exportación y `tests/test_export_engine.py`.

- [ ] Publicar una versión roja y reexportar en azul. Inyectar errores al escribir recursos y al sustituir el documento principal. Verificar documento y bytes de cada imagen referenciada, no solo existencia.
- [ ] Elegir una estrategia de recursos inmutables por contenido o generación nueva con rutas relativas únicas. Preservar nombres públicos cuando sea posible. Si una primera exportación usa nombres numerados, no reutilizar una ruta cuyo contenido ya difiere. Verificar coexistencia de HTML y Markdown con el mismo nombre base.
- [ ] Escribir temporales únicos en el volumen de destino. Resolver duplicados, codificar correctamente caracteres especiales y validar todas las referencias. Publicar el documento principal una vez estén disponibles sus recursos. Serializar o rechazar publicaciones simultáneas al mismo destino.
- [ ] Si falla antes del reemplazo, mantener intacta la versión anterior. Tras el éxito limpiar solo temporales y recursos propios cuya falta de referencias esté demostrada. Ante duda conservarlos y ofrecer limpieza explícita. Proteger archivos ajenos y publicaciones de otra extensión.
- [ ] Repetir con imágenes repetidas, menos imágenes, salida bloqueada, cancelación, EPUB de entrada, HTML incrustado, texto y DOCX. Revisar que la CLI sigue impidiendo sobrescribir el original.

**Aceptación.** Después de cada fallo el documento anterior abre con todos sus recursos anteriores. Después del éxito todos los enlaces resuelven a los recursos correctos. Ningún archivo ajeno se altera.

### P2 · Identidad de originales y sincronización de series · S1, S2

**Inicio.** `lnc/motor/series/files.py`, `sync.py`, `lnc/sesion/series.py`, lectura de revisiones, aplicación, exportación y `tests/test_series_engine.py`.

- [ ] Reproducir sustitución de los primeros 100 bytes de 70.000, cambio intermedio, modificación al final y carpeta con un capítulo cambiado sin variar el tamaño. Añadir control por simple cambio de fecha.
- [ ] Separar filtro rápido del catálogo y verificación completa al guardar la identidad de referencia o usar una revisión para modificar, sincronizar o publicar. Leer secuencialmente por bloques con progreso. Para carpetas incluir nombres relativos, orden de lectura y contenido de cada entrada pertinente. Detectar una modificación durante la lectura.
- [ ] Mantener campos heredados necesarios para lectores existentes. Versionar la nueva identidad y distinguir coincidencia comprobada, incompatibilidad y revisión antigua sin evidencia suficiente. No sellar automáticamente como verificada una revisión antigua solo por coincidir el tamaño. Ofrecer copia, inspección y realineación.
- [ ] Validar tanto la fuente como los destinos de sincronización. Tratar archivos de nube no disponibles como pendientes. Revalidar bajo bloqueo antes de escribir. Preparar vista previa de cambios por volumen, con reglas de sustitución, estilos usados y glosarios que se verían afectados.
- [ ] Guardar respaldo por volumen y registro de operación con estados. Reintentar solo destinos pendientes. Restaurar un volumen únicamente si su estado sigue siendo el generado por esa operación. Respetar ediciones posteriores. No rediseñar el contenido de los glosarios de traducción.
- [ ] Simular bloqueo del segundo tomo de tres, fuente desactualizada, cambio externo entre previsualización y escritura, falta de disco y repetición de una operación. Verificar estado de EPUB desactualizado solo cuando corresponde.

**Aceptación.** Nunca se aplica silenciosamente una revisión incompatible. Los originales idénticos movidos conservan sus datos. Una sincronización parcial informa éxitos, fallos y opciones de recuperación sin duplicar reglas.

### P3 · Integridad de respuestas y caché de gramática · G1

**Inicio.** `lnc/motor/grammar.py`, `lnc/ventana/app/grammar_tools.py`, consumidores del editor y pruebas de herramientas externas.

- [ ] Simular `{}`, `{"matches":null}`, `{"matches":[]}`, tipos inesperados, datos truncados, índices negativos, rangos fuera del texto y emojis. Distinguir lista válida vacía de respuesta incompleta.
- [ ] Validar esquema mínimo, unidades UTF-16 y límites de cada párrafo antes de confirmar. Registrar coincidencias no aplicables sin proponer sustituciones sobre etiquetas o en otro párrafo. Un lote inválido queda pendiente y conserva resultados previos.
- [ ] Versionar la caché por idioma, perfil funcional del servidor, reglas y versión del cliente. Excluir claves y datos de cuenta. Migrar o invalidar únicamente resultados de diagnóstico inseguros. Conservar preferencias y correcciones humanas.
- [ ] Probar reinicio tras fallo, servidor diferente con el mismo idioma y repetición del mismo perfil. El resumen debe separar revisado, limpio, con aviso, omitido y pendiente.

**Aceptación.** Solo una respuesta válida permite confirmar una revisión. Una entrada incompleta no evita la próxima consulta. La corrección propuesta coincide con el texto visible, incluso con caracteres fuera del plano básico.

### P4 · Recuperación de trabajos y gramática por fragmentos · G2

**Inicio.** `lnc/sesion/work.py`, `lnc/ventana/app/workers.py`, `grammar.py`. Considerar un módulo pequeño en `lnc/sesion/` para el contrato común. Mantener la compatibilidad con `App.run` y su proceso actual.

- [ ] Implementar el contrato de la sección 3 con un primer consumidor de gramática. Identificar cada unidad por revisión de entrada y perfil. Simular cierre antes de enviar, tras recibir, al guardar, tras confirmar y antes de notificar.
- [ ] Dividir párrafos largos en límites de frase compatibles con el máximo de unidades UTF-16. Mantener desplazamientos absolutos y contexto solapado limitado. Eliminar duplicados por regla y rango. Si un caso indivisible no se revisa, informar cuántos y por qué.
- [ ] Medir coste de recodificación por coincidencia y reescritura de caché. Introducir mapas de posiciones reutilizables y escrituras incrementales cuando la comparación demuestre ventaja. Mantener exportación legible por las rutas existentes.
- [ ] Permitir pausa y cancelación durante espera de cuota. Respetar plazos del servidor, acotar reintentos y distinguir credenciales inválidas de fallos transitorios. No registrar contenido sensible ni cabeceras.
- [ ] Probar dos ventanas sobre el mismo trabajo, un trabajo cancelado y otro que debe continuar, disco lleno y reanudación con opciones distintas. Incluir lectura de resultados antiguos.

**Aceptación.** La reanudación no repite unidades confirmadas compatibles. El informe incluye las unidades dudosas y no ofrece correcciones desplazadas. Desactivar el nuevo flujo recuperable mantiene la lectura de datos anteriores.

### P5 · OCR recuperable por página · C1

**Inicio.** `lnc/motor/convert/pdf_ocr.py`, `pdf_input.py`, trabajo de análisis y pruebas de estructura PDF.

- [ ] Reproducir fallo en la segunda página de un documento sintético. Añadir fallos en primera y última página, modelo ausente, archivo temporal ilegible, OCR sin texto, cancelación y disco lleno.
- [ ] Separar reconocimiento de página, almacenamiento y ensamblado. Conservar número, orientación, dimensiones, recortes y alineación con el original. Evitar duplicar texto cuando ya existe una capa legible. Conservar la imagen cuando el reconocimiento sea insuficiente.
- [ ] Persistir resultado por página o grupos pequeños con índice individual. Invalidar si cambian origen, motor, idioma, resolución u opciones relevantes. Reconstruir en orden sin depender de que una página posterior termine bien.
- [ ] Distinguir fracaso de una página de un error sistémico. En fallo localizado conservar el original de esa página, señalarla en el resumen y permitir reintento. Ante modelo ausente o avería general detener con diagnóstico. El usuario debe poder identificar las páginas que requieren revisión.
- [ ] Permitir idioma por documento y excepciones por página cuando los datos de idioma estén instalados. Mostrar confianza solo si el motor la proporciona o etiquetar explícitamente cualquier indicador heurístico. Mantener el tratamiento de portadas y láminas.
- [ ] Verificar ejecución en proceso, consumo máximo y limpieza al cancelar. Ensayar con un PDF sintético mixto, dobles páginas, títulos ilustrados, tablas y una página girada. Separar pruebas con OCR real disponible de las simuladas.

**Aceptación.** Un fallo en la página 498 de una simulación de 500 conserva las 497 confirmadas. El documento provisional respeta orden y cantidad de páginas y queda indicado como parcial. Tras reanudar se recalculan solo unidades pendientes o incompatibles.

### P6 · Portadas, ilustraciones y ampliación por lotes · A1, A2, U1

**Inicio.** `lnc/motor/artwork/{budget,analyze,raster,prepress}.py`, `lnc/motor/upscale.py`, `lnc/ventana/app/images.py`, escritores EPUB y pruebas de arte y herramientas externas.

- [ ] Pasar portada e ilustraciones por una validación común. Reproducir bytes ilegibles en ambas posiciones. Separar legibilidad, dimensiones, estado de compresión y cumplimiento del peso. Una portada inválida debe permitir identificar el problema antes de publicar.
- [ ] Preservar formato, canal alfa, escala de grises, orientación y dimensiones acordadas. Validar imágenes con paleta, CMYK, PNG transparente y páginas dobles. Desduplicar por contenido y opciones sin perder su posición ni textos alternativos.
- [ ] Medir memoria máxima con 25, 100 y 300 imágenes. Comparar caché actual contra conservar pesos, mejor candidato y un máximo de bytes. Limitar tareas simultáneas según píxeles decodificados y memoria disponible. Revisar casos en que el peso no desciende de manera monótona.
- [ ] Evaluar el EPUB cerrado antes de anunciar que cabe. Si el tope es estricto y no se logra respetando calidad y resolución mínimas, conservar la publicación previa, mostrar diferencia y ofrecer ajustes. Evitar recomprimir indefinidamente. Probar EPUB generado y fiel.
- [ ] Simular Real-ESRGAN con código cero y salida dañada, salida ausente, tiempo agotado, controlador no disponible y resultados de tamaño inesperado. Traducir fallos internos a diagnósticos por imagen. Validar salida antes de sustituir la imagen activa.
- [ ] Reutilizar P4 para conservar éxitos y continuar con imágenes independientes. Si falla el dispositivo completo detener y conservar lo guardado. Mostrar tamaño efectivo cuando el factor máximo no llegue al objetivo. Ejemplo de 100 × 90 a objetivo 1.200 con límite 4×, lado previsto 400.
- [ ] Medir coste de iniciar el ejecutable y comparar ejecución por archivo con lotes si la instalación admite ese modo. No activar concurrencia GPU ni sesiones persistentes sin evidencia y control de memoria. No instalar herramientas ni modificar controladores como parte de la prueba.

**Aceptación.** Con tres imágenes y fallo intermedio, las otras dos quedan utilizables y el reintento incluye solo la fallida. Las salidas válidas conservan sus propiedades. El tamaño comunicado corresponde al archivo real y las mediciones distinguen CPU, GPU real y simulación.

### P7 · Recursos EPUB, validación y maquetación PDF · C2, F1, T1

**Inicio.** `lnc/motor/convert/epub_checks.py`, `faithful/{markup,reader,writer}.py`, `typeset/{composer,paginate}.py`. Revisar la propiedad de archivos antes de tocar EPUB fiel.

- [ ] Diseñar un módulo sin Qt ni dependencias circulares para distinguir recursos internos, externos, embebidos y referencias inválidas. Conservar cadena original, ruta interna normalizada, consulta y fragmento por separado. Mantener los adaptadores existentes que devuelven una tupla o una ruta.
- [ ] Separar componentes antes de decodificar. Decodificar una sola vez, resolver respecto al documento base, tratar `//host` como externo y no descargarlo. Una consulta no pertenece al nombre del archivo ZIP. Preservar signos literales codificados y diferencias de mayúsculas. No reescribir un recurso intacto.
- [ ] Preparar tabla común con `#café`, `#caf%C3%A9`, `#nota%2520a`, `style.css?v=1`, `other.xhtml?v=1#x`, referencias relativas, espacios, `%23`, solo consulta, rutas de red, datos incrustados, destino ausente y ancla realmente rota.
- [ ] Integrar primero el comprobador y el compositor. Validar también referencias detectadas por la rutina de recursos sin uso para evitar retirar archivos necesarios. Al liberar la ruta del editor, adaptar lectura, navegación, notas, fuentes, imágenes, SVG y reescritura fiel.
- [ ] Comparar EPUB original y reexportado sin editar por bytes de cada entrada conservada. Editar una sección y verificar que los recursos ajenos quedan intactos. Ejecutar el comprobador interno y EPUBCheck cuando esté disponible.
- [ ] Componer dos PDF equivalentes con y sin consulta en la ruta CSS. Comparar texto, páginas, marcadores, vínculos, notas, destinos y una muestra visual. Diagnosticar estilos ausentes sin ocultar el motivo en la caché. Perfilar composición y paginación por separado.

**Aceptación.** Los tres consumidores resuelven el mismo recurso y las dos formas del enlace a café funcionan. Las pruebas negativas aún fallan como corresponde. El EPUB fiel preserva originales y el PDF no pierde estilos por una consulta.

### P8 · Compilador CSS de diseño · D1, D2

**Inicio.** `lnc/motor/design/compile_css.py`, `cssrules.py`, `compat.py` y `tests/test_design_engine.py`.

- [ ] Separar selectores afectados por una adaptación conservando el orden de cascada. En `p::first-letter, img { float:left; margin:3em; }` la capitular se adapta y la imagen mantiene sus reglas. Probar también pseudo-elementos en listas, reglas repetidas y selectores con comas dentro de funciones.
- [ ] Transformar colores únicamente en tokens de color reales. Proteger cadenas de `content`, comentarios, URL, secuencias escapadas y literales. Probar colores válidos en sombras y degradados, propiedades personalizadas y valores con `!important`.
- [ ] Reutilizar el analizador existente. Comparar EPUB 3, EPUB 2, ADE, Kindle y vista previa. Verificar idempotencia de la degradación, fidelidad del CSS original importado y coherencia entre el diagnóstico de compatibilidad y la transformación aplicada.
- [ ] Mostrar qué se ha adaptado cuando la conversión cambia la presentación. Comparar muestras de temas existentes con títulos, capitulares, imágenes y cajas de color. No tocar la implementación activa del editor CSS.

**Aceptación.** Los cambios afectan solo a las propiedades y selectores previstos. Una segunda compilación no vuelve a alterar el resultado. El perfil que conserva CSS permanece idéntico en los casos garantizados.

### P9 · Calidad editorial e informes incrementales · Q1, Q2

**Inicio.** `lnc/motor/quality/{engine,structure,coherence}.py`, `convert/memo.py`, `lnc/ventana/app/quality.py` y pruebas de calidad. Verificar primero la base integrada del editor.

- [ ] Definir vista del libro publicable con capítulos activos y diagnóstico separado de candidatos originales. Diferenciar `None` de selección vacía. Probar último capítulo, subtítulos, encabezado eliminado, capítulos manuales, prólogo y candidatos visibles pero inactivos.
- [ ] Construir límites ordenados una vez, añadir final del libro y recorrer parejas consecutivas. Usar conjuntos para pertenencia. Respetar la regla de título que corresponda a cada modalidad. Comparar avisos esperados antes y después.
- [ ] Reproducir 100, 200 y 400 títulos con contador de posiciones examinadas. Registrar también 500 y 2.000 títulos. Probar que el trabajo de buscar los límites tras ordenarlos crece linealmente. No utilizar solo tiempo de pared como criterio.
- [ ] Separar reglas de párrafo, vecinos, capítulo y libro. Registrar dependencias por versión de texto, idioma, diccionario, glosario, capítulos y reglas activas. Invalidar vecinos y agregados afectados. Mantener recálculo completo como referencia y alternativa segura.
- [ ] Comparar informe incremental con el completo después de insertar, corregir, mover y borrar párrafos, cambiar idioma, aceptar avisos y modificar diccionario. Deben coincidir tipo, ubicación, propuesta y severidad. Comprobar que cambios tardíos de un trabajo anterior no sustituyan un informe nuevo.
- [ ] Medir antes y después de 50.000 entradas por caché, tiempo de transferencia entre procesos y pausas. Elegir expulsión gradual, transferencia selectiva o persistencia solo si mejora el resultado medido. Separar avisos por confianza y mostrar resumen por capítulo y serie.
- [ ] Incorporar preferencias explícitas para ignorar o aceptar patrones editoriales con alcance limitado y reversible. No generalizar una decisión a todos los libros ni cambiar automáticamente el texto. Probar inconsistencias entre capítulos y seguimiento de avisos nuevos, corregidos y pendientes.

**Aceptación.** Un capítulo activo no produce avisos de longitud por otros 199 candidatos descartados en la vista de publicación. El diagnóstico conserva capacidad de inspeccionar candidatos. La ruta incremental reproduce el informe completo con el mismo estado.

### P10 · Estructura PDF, párrafos y pruebas de rendimiento · C3

**Inicio.** `lnc/motor/convert/{pdf_layout,pdf_paragraphs,pdf_structure_rows,pdf_structure_blocks,pdf_title_art}.py`, `tests/test_pdf_structure_engine.py` y pruebas de estrés.

- [ ] Medir 2.000 trazos separados, superpuestos y fuera del recorte, además de marcos auténticos y tablas. Instrumentar celdas visitadas, candidatos e intersecciones. Conservar la prueba de resultado y medir el tiempo de la función por separado del armado del PDF.
- [ ] Repetir el caso sensible al tiempo al menos cinco veces en condiciones controladas. Registrar mediana y rango. No aumentar el umbral de 300 ms ni eliminar la prueba para ocultar variación. Optimizar solo si hay regresión reproducible o exceso de trabajo demostrado.
- [ ] Crear corpus etiquetado por maquetación con rayas, sílabas partidas, sangrías, diálogos, columnas, cuadros, tablas, cambios de página, títulos como imagen y páginas mixtas. Separar entrenamiento y evaluación por documento.
- [ ] Comparar cortes perdidos y uniones indebidas, títulos omitidos, orden y texto reconstruido. Preservar explicación de cada unión y posibilidad de revertir el umbral aprendido. Medir extracción, clasificación, rasterización y recomposición por separado.
- [ ] Si no hay mejora demostrada con muestras independientes, mantener los umbrales actuales y entregar los casos y mediciones. Ejecutar regresión de conversión sobre copias autorizadas antes de aceptar cambios de heurística.

**Aceptación.** No introducir falsos marcos en los 2.000 trazos, perder capítulos ni alterar texto para reducir tiempo. Informar por separado precisión y velocidad. El aprendizaje era un área de evaluación en la auditoría, sin defecto adicional confirmado.

### P11 · Metadatos en línea y catálogo · M1, M2

**Inicio.** `lnc/motor/online_metadata.py`, selección de fichas de la ventana, escritura de metadatos EPUB y pruebas de herramientas externas.

- [ ] Reproducir `OTHER/catalog-42`. Permitir solo tipos bibliográficos pertinentes. Validar longitud y dígito de control de ISBN-10 e ISBN-13, conservar X final válida, distinguir ediciones y excluir identificadores ambiguos. No inventar un ISBN para completar un campo.
- [ ] Conservar la precisión original de año, año y mes o día completo. Verificar meses, días, años bisiestos, fechas compactas y valores incompletos. Adaptar la representación solo al escribir en un destino que lo exija.
- [ ] Mantener procedencia por candidato y proponer coincidencias por título, serie, tomo, autor, idioma y edición. Separar sugerencia de confirmación. Evitar combinar ISBN y fecha de ediciones distintas o borrar datos manuales con vacíos.
- [ ] Incorporar caché de consultas con caducidad, proveedor, consulta normalizada e idioma. Diferenciar respuesta vacía válida, servicio caído y respuesta inválida. No persistir secretos ni URL con credenciales. Mantener intacta la traducción de sinopsis y sus preferencias.
- [ ] Ejecutar pruebas mediante muestras sintéticas de Google Books, Open Library y RanobeDB, con duplicados, campos ausentes y cambios de edición. Comprobar la ficha aplicada y el EPUB generado.

**Aceptación.** Un identificador de catálogo ajeno deja vacío el ISBN. La fecha `2024-09` se preserva mientras el destino lo admita. Una ficha incompleta no elimina cambios humanos.

### P12 · Integración, medición, distribución y reversión

- [ ] Revisar rutas compartidas y contratos públicos contra la base vigente. Si traducción ya se integró, ejecutar sus regresiones existentes sin modificar su motor y con red simulada. Si sigue aislada, identificar la combinación pendiente de verificar y no declarar validación cruzada.
- [ ] En los diálogos existentes mostrar progreso por unidad, éxitos guardados, omitidos, fallos y motivos. Probar pausa, cancelación, cierre y reapertura, reintento selectivo, teclado, foco y temas. Mantener separadas publicaciones terminadas y trabajo parcial. La CLI debe comunicar resultados parciales de forma verificable sin romper su contrato público.
- [ ] Realizar prueba de caída en cada frontera de escritura y verificación de respaldo. Probar nombres Unicode, rutas largas admitidas por el entorno, archivo ocupado, trabajo duplicado y dos libros con el mismo nombre. Revisar limpieza, aislamiento del perfil y registros sin datos privados.
- [ ] Ensayar reversión sobre copias. Preservar lectores antiguos, publicación anterior y respaldo de revisiones. Los formatos ampliados deben ser versionados. Si una versión anterior no puede expresar un cambio, conservar la copia completa y advertir antes de exportar con pérdida.
- [ ] Integrar nuevas pruebas en el descubrimiento del runner y en sus filtros cuando la ruta esté libre. Verificar el número de casos recogidos y los nombres nuevos. Ejecutar análisis estático, selección de motores, comprobaciones de ventana y regresiones pertinentes. Compilar solo en turno exclusivo, respetando el destino compartido de distribución. Ejecutar después la suite completa.
- [ ] Entregar guía de uso y recuperación, documentación de compatibilidad, tabla de métricas, incidencias pendientes, cambios de comportamiento, artefactos temporales y limitaciones del entorno. Mantener el trabajo sin publicar.

## 5. Matriz de verificación

| Área | Casos mínimos | Evidencia de salida |
|---|---|---|
| E1, S1, S2 | Fallo tras cada etapa, original distinto de igual tamaño, carpeta, respaldo y sincronización parcial | Comparación de bytes y referencias. Cero sobrescrituras ajenas o restauraciones sobre ediciones nuevas. |
| G1, G2 | Respuestas válidas e inválidas, emoji, 10.000 y 50.000 párrafos sintéticos, cuota, reinicio | Número real de peticiones falsas, posiciones, bytes escritos, recuperados y omitidos. |
| C1, U1 | Fallo intermedio, salida ilegible, cancelación, dispositivo ausente | Estado por página o imagen. Ninguna unidad guardada se pierde o se repite sin motivo. |
| A1, A2 | Portada dañada, alfa, CMYK, imágenes repetidas y límites imposibles | Pico de memoria, tiempo, peso previsto y final, legibilidad y dimensiones. |
| C2, F1, T1 | EPUB con consultas, caracteres codificados, notas, estilos y destinos ausentes | Misma resolución entre consumidores. EPUB y PDF inspeccionados tras generación. |
| D1, D2 | Selectores agrupados, cadenas, comentarios y perfiles | Estilos esperados, idempotencia y preservación del CSS ajeno. |
| Q1, Q2 | Capítulos activos, candidatos descartados, cambios de diccionario y edición | Igualdad con cálculo completo y conteo de operaciones. Medición cerca del límite de caché. |
| C3 | Páginas con marcos y tablas, diálogos y saltos | Errores de segmentación, operaciones, mediana y rango temporal. |
| M1, M2 | Identificadores válidos y ajenos, ediciones y fecha parcial | Campos resultantes, procedencia y conservación de datos manuales. |

## 6. Órdenes de referencia y cierre

En PowerShell resolver `$python` a la ruta absoluta del entorno virtual principal antes de cambiar al árbol propio. Ejecutar desde la raíz de implementación y comprobar el código de salida de cada orden.

```powershell
& $python test_convert.py --solo "test_export_engine,test_export_and_delivery,test_series_engine,test_window_series"
& $python test_convert.py --solo "test_external_tools,test_artwork_engine,test_logging_and_workers,test_editor_grammar_of_the_chapter"
& $python test_convert.py --solo "test_epub_*,test_faithful_epub,test_pdf_typeset,test_design_engine"
& $python test_convert.py --solo "test_quality*,test_pdf_structure*,test_pdf_images,test_pdf_title_art"
& $python test_convert.py --solo test_pdf_frames_many_separate_strokes_are_fast --paralelo 1
& $python test_convert.py --solo "test_architecture,test_pdf_*,test_artwork_engine,test_epub_*,test_design_engine,test_faithful_epub,test_docx_input,test_ebook_input,test_text_and_export,test_export*,test_quality*,test_series_engine,test_external_tools" --paralelo 3
& $python -m ruff check .
git diff --check
git status --short
```

Ejecutar la suite completa con `& $python test_convert.py` en el turno previsto, después del empaquetado si se realizó. Si Ruff se administra por separado, usar la versión fijada por el proyecto. No repetir toda la matriz tras cada cambio pequeño. Usar primero el caso específico, luego su área y por último la integración.

**Definición de cierre.** Cada ID debe incluir evidencia y estado: corregido, cubierto sin cambio, mejora medida, pendiente de integración o no verificable en el entorno. Los dos últimos mantienen abierta esa parte. Una simulación no sustituye la validación de hardware real y una ejecución aislada satisfactoria no invalida un fallo anterior. No condicionar el cierre de las tareas independientes a la finalización del motor de traducción.
