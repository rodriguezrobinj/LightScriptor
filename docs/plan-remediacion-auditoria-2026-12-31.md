# LightScriptor · Plan de corrección de la auditoría del 31 de diciembre de 2026

Objetivo: que el lector pueda confiar en la procedencia del programa y que el editor detecte cambios de significado, texto e imágenes antes de exportar. La referencia es la [auditoría](auditoria-2026-12-31.md) de `920a209` y su [CSV de 272 casos](auditoria-2026-12-31.csv). Las prioridades y condiciones de cierre siguientes son propuestas para esta ejecución.

## 0. Preparar una referencia reproducible

- [ ] **BASE**. Leer los documentos originales desde el árbol principal antes de crear el worktree. Conservarlos intactos. Registrar SHA de partida, versión de Windows, Python, recursos OCR, dependencias, configuración y equipo. Si la rama ha avanzado, comprobar primero qué se resolvió y evitar duplicarlo.
- [ ] Repetir la campaña rápida antes de editar. Guardar resultados fuera del repositorio. La referencia histórica tiene 262 casos aprobados, ocho fallidos y dos bloqueados. Los ocho fallos ya existían el 30 de diciembre. Comparar por ID y huella, separar casos nuevos, modificados y bloqueados. La suite de 1.865 pruebas se ejecuta en la fase 5 según el orden del proyecto.

## 1. Prioridad alta · Distribución, licencias y privacidad

| ID | Trabajo | Evidencia de cierre |
|---|---|---|
| DIST | Corregir README y guía portable. Retirar la indicación de ignorar SmartScreen. Explicar cómo verificar origen, versión e integridad y cuándo detenerse. Actualizar formatos admitidos, límites de conservación del EPUB y ubicación de datos. | Instrucciones reproducibles con instalación limpia y ZIP. Ambas guías concuerdan con los artefactos. |
| FIRMA | En el flujo de publicación, firmar y sellar temporalmente el EXE antes de empaquetar y el instalador antes de generar sumas y atestaciones. Mantener compilaciones locales de desarrollo. En el actualizador comprobar identidad del editor y validez de firma mediante Windows, además del SHA-256, antes de ejecutar. Planificar rotación de certificado y transición desde versiones anteriores. | Probar firma válida, ausente, editor distinto, verificación no disponible y suma incorrecta con dobles de prueba. Ante fallo, no ejecutar y conservar la versión instalada. Para cerrar la distribución real, verificar ambos binarios finales con el editor autorizado. |
| LIC | Inventariar los componentes realmente distribuidos, incluidas bibliotecas nativas, Qt/PySide, Chromium, PyMuPDF, Pillow, mobi, fontTools, fuentes, diccionarios y OCR. Contrastar versiones, licencias y avisos con las fuentes oficiales y metadatos del paquete. Generar avisos accesibles en la aplicación y en ambos paquetes. Vincular cada versión con su código fuente correspondiente y scripts. | Una comprobación automática inspecciona el ZIP y la instalación resultante y falla al retirar un aviso requerido. Registrar componentes sin licencia aclarada para revisión especializada. Incluir en la entrega del libro un recordatorio sobre traducción, publicación, imágenes y fuentes importadas. |
| DEP | Revisar el aviso de Pillow CVE-2026-137940 en los requisitos y el entorno resuelto. Si hay versión corregida compatible, actualizar y retirar la excepción en ambos flujos. Si sigue pendiente, comprobar automáticamente que ImageMath y su extensión quedan fuera del paquete. | Adjuntar auditoría sin filtros, excepción acotada con condición de retirada y revisión de componentes nativos. Ningún hallazgo adicional queda silenciado. |
| PRIV | Centralizar por función los datos enviados, destino, proveedor o CLI, costes, almacenamiento, eliminación y enlaces de conservación. Mostrar la información actualizada antes del envío y distinguir un intermediario local de un procesamiento íntegramente local. Revisar temporales de edición, sincronización y conversión. | Con datos ficticios, cambiar de proveedor y comprobar el aviso, cancelar sin tráfico y revisar registros. Probar cierre normal, cancelación, caída y reapertura. Limpiar solo temporales propios obsoletos y conservar recuperaciones y sesiones concurrentes. |

Iniciar pronto la identificación del editor y el acceso al servicio de firma. Si faltan certificado, identidad autorizada o infraestructura, completar las pruebas simuladas, documentar la configuración pendiente y continuar con el resto. Nunca incluir claves en el código ni dar por verificada una firma simulada.

## 2. Prioridad alta · Cambios de sentido en traducciones

- [ ] **TRAD**. Reproducir los seis casos de `translation.minimos-diseno`, `translation.minimos-reserva` y `translation.sentido`. En los 26 pares alterados hubo cero avisos nuevos evaluados y 14 pistas nuevas. Examinar `meaning()`, `hints()`, el evaluador y la vista de filas. Ajustar con ejemplos de diseño y controles sanos. Mantener la reserva exclusivamente para evaluar.
- [ ] Mejorar la detección contextual de negación, certeza e incertidumbre. Añadir filtro opcional «Posibles cambios de sentido», contador y comparación del original con la traducción. Actualizar al editar, deshacer, cambiar de libro o idioma. Mantener separadas las pistas y las incidencias fuertes. Evitar corrección automática, reenvíos y costes adicionales.
- [ ] **Cierre**. Verificar desde la lista que se puede localizar cada alteración relevante y entender el motivo. Medir por separado avisos fuertes, pistas visibles y falsas alarmas frente al texto correcto. Objetivo de 26/26 alteraciones localizables sin aumentar falsas alarmas en los mismos controles. Conservar el resultado del evaluador original y explicar cualquier discrepancia. Una pista genérica, una prueba debilitada o modificar la reserva no cuentan como solución.

## 3. Prioridad media · Calidad editorial y OCR

| ID | Trabajo | Evidencia de cierre |
|---|---|---|
| PAR | Reproducir `paragraphs.sangria-francesa.42017.1` con PDF sintético. Diferenciar continuación de párrafo, listas, diálogo, citas y cambio de página. | F1 de límites de 0,903 a 1 en el caso defectuoso y conservar el otro ejemplo. Mantener 27/27 conversiones. |
| ORT | Seguir el recorrido de `grammar.errores-sembrados.42017.1` hasta el comprobador activo. Detectar transposiciones como «bilbioteca» mediante el diccionario y las reglas del proyecto. | Aviso y sugerencia correctos, sin sustitución silenciosa. Probar nombres, glosario, palabras aceptadas y texto sano. |
| OCR | Mostrar idiomas instalados antes de empezar. Identificar recursos opcionales ausentes. Ejecutar por separado los casos de inglés y japonés con modelos compatibles de origen, licencia e integridad verificados cuando estén disponibles. | Mantener los 17 casos aprobados. Reportar cada idioma como probado o bloqueado con motivo. Comprobar que español funciona sin conexión. |
| IMG | Investigar por qué `ocr.pagina-con-dibujo.42017.0` conserva directamente 1/3 dibujos. Mejorar la conservación sin duplicar ilustraciones ni convertir texto en imágenes. Distinguir conservadas, recuperables y perdidas, con acceso a la página y recuperación antes de exportar. | Verificar el EPUB final y la revisión visual de las tres imágenes. Registrar cuántas se preservan automáticamente y cuáles requieren acción. Mantener los controles de páginas sin dibujos. |

## 4. Rendimiento y pulido de interfaz

- [ ] **PERF**. Medir antes y después en el mismo equipo, sin suite simultánea, al menos cinco repeticiones por escenario. Usar los tres identificadores del informe para OCR con dibujos, maquetación extrema y escaneo a EPUB. Registrar mediana, rango, memoria y calidad de salida. Los tiempos aislados históricos de 9,514, 4,888 y 2,387 s son orientativos.
- [ ] Separar tiempos de reconocimiento, tratamiento de imágenes y maquetación. Medir arranque en frío y en caliente, escritura, cambio de capítulo, memoria del árbol de procesos con Chromium y tamaño del paquete. Optimizar cuellos de botella reproducibles. Justificar cualquier aumento de tamaño o tiempo. Evitar retirar componentes necesarios por su peso.
- [ ] **UX**. Verificar progreso y cancelación durante OCR lento, ausencia de bloqueos y conservación del trabajo. Probar los flujos modificados en el EXE con Chromium, teclado, foco, escalado alto, temas claro y oscuro y textos en español. Documentar lo pendiente si falta un entorno gráfico adecuado.

## 5. Validación, entrega y decisión de publicación

1. Seguir el orden de pruebas del proyecto indicado en el [prompt de ejecución](prompt-claude-code-auditoria-2026-12-31.md). Verificar Chromium, lectura y escritura de proyectos anteriores, recuperación y actualización. Validar EPUB de muestra con EPUBCheck cuando esté disponible.
2. Repetir campañas rápida y estándar. Clasificar también los fallos históricos de PDF y OCR degradado que reaparezcan. Corregir los reproducidos dentro del alcance y documentar el resto individualmente. Exigir cero regresiones en casos comparables. Conservar los fallos y bloqueos visibles hasta resolverlos.
3. Comprobar instalación, actualización, desinstalación y modo portable en entorno limpio y aislado. Verificar que los libros y preferencias del usuario se conservan según lo documentado. Registrar SHA, cambios locales, huellas de binarios, versiones de herramientas y resultados.
4. Entregar una tabla por ID con estado, cambio, prueba, resultado y riesgo residual. Separar «corregido y verificado», «implementado sin verificar», «bloqueado» y «pendiente». No recomendar publicación mientras falten garantías de procedencia, avisos requeridos o comprobaciones críticas de conservación del trabajo. La revisión técnica no certifica cumplimiento jurídico.
