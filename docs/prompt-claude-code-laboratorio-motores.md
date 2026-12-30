# Prompt para Claude Code · Estabilidad y evaluación extrema de los motores de LightScriptor

## Encargo y resultado esperado

Trabaja como responsable de calidad e ingeniería de los motores de LightScriptor. Implementa en el repositorio un laboratorio reproducible de evaluación, úsalo para encontrar errores reales, corrige los motores y demuestra las mejoras frente a una línea base. El objetivo principal es que un libro no pierda ni duplique contenido silenciosamente. Después prioriza fidelidad, recuperación ante fallos, precisión, velocidad y memoria.

Ejecuta las fases 0 a 12. Empieza por inspeccionar y medir. Continúa con código, pruebas y resultados dentro de la misma sesión mientras sea posible. Divide el trabajo en entregas verificables y conserva el estado para reanudarlo. Una propuesta de arquitectura, un generador sin evaluación o un panel con cifras simuladas no completan el encargo.

Este trabajo complementa la hoja de ruta de funcionalidades de docs/prompt-claude-code-lightscriptor.md. Su ámbito es evaluar, entrenar cuando proceda y estabilizar motores. Evita duplicar el desarrollo de interfaces y funciones de esa otra tarea.

## 0. Aislamiento y comprobación inicial

- Lee CLAUDE.md y las notas aplicables en .claude/modulos/ antes de tocar cada área, incluidas pruebas.md y motor.md. Comprueba la ubicación, rama, SHA, git status --short y git worktree list. Identifica otras sesiones, pruebas, compilaciones y cambios locales. La rama feat/hoja-de-ruta puede seguir activa en .claude/worktrees/hoja-de-ruta. Compruébalo de nuevo al ejecutar.
- Si ya estás trabajando en la hoja de ruta, mantén esa tarea separada y sigue las reglas de cambio de tarea de CLAUDE.md. Usa un árbol propio para este encargo, por ejemplo .claude/worktrees/laboratorio-motores, con rama propia y base estable según las instrucciones del proyecto. Si ya existe un árbol de este encargo, verifica su identidad y reanúdalo. No edites, pruebes ni compiles en el árbol de otra sesión. No copies sus cambios en curso ni des por hecho que están integrados en master.
- No descartes, guardes en stash ni sobrescribas trabajo ajeno. Conserva el directorio principal y los archivos personales. No hagas commit, merge, push, publicación ni PR sin autorización expresa. Coordina el uso de dist/, el ejecutable, el instalador y otros destinos compartidos. Si están ocupados, continúa con tareas aisladas.
- Si una función depende de código todavía no integrado, crea el corpus y el contrato de evaluación de forma independiente. Identifica el requisito como pendiente de integración y pruébalo cuando su revisión estable esté disponible. Nunca cuentes una prueba omitida como superada.
- Revisa docs/auditoria-motores-2026-12-27.md, docs/plan-motores-editoriales.md, docs/avance-motores-editoriales.md, docs/plan-traduccion-ia.md, docs/avance-traduccion-ia.md, docs/traduccion-operacion.md y docs/pendiente-integracion-motores/LEEME.md si existen. Contrasta los hallazgos históricos con el código actual. No apliques parches antiguos de forma automática.
- Examina tests/runner.py, tests/helpers.py, tests/test_pdf_structure_stress.py, tests/test_pdf_structure_megavolume.py, tests/test_pdf_structure_engine.py, tests/reference_bench.py, tests/translation_bench.py, tests/translation_quality.py y tests/translation_tools.py. Localiza las capacidades existentes de /nuevo-caso-pdf, /regresion-series, /probar-novela, /verificar-ventana y /usuario-ficticio. Reutiliza sus generadores, simuladores y métricas cuando sean adecuados.
- Crea docs/plan-laboratorio-motores.md y docs/avance-laboratorio-motores.md. Registra por requisito el identificador, prioridad, estado, revisión evaluada, evidencia, caso mínimo, cambios, comandos, resultados, riesgos y siguiente acción. Distingue lo ya resuelto de lo que acabas de implementar.

## 1. Laboratorio reproducible y línea base

Construye una herramienta de desarrollo independiente de la aplicación distribuida. Propón una distribución de archivos coherente con el repositorio, preferentemente benchmarks/ con generators/, corpus/, evaluation/, baselines/, reports/ y runner.py. Evita duplicar los módulos de tests/. Excluye de Git y de PyInstaller los artefactos grandes, modelos de desarrollo, registros y documentos generados. Versiona código, manifiestos, muestras sintéticas mínimas y referencias revisadas.

Implementa una CLI documentada. Usa estos ejemplos como contrato funcional o proporciona equivalentes precisos.

```powershell
$py = "../../../.venv/Scripts/python.exe"
& $py -m benchmarks.runner list
& $py -m benchmarks.runner run --engine pdf --level quick --seed 42017
& $py -m benchmarks.runner run --engine translation --level standard --offline
& $py -m benchmarks.runner run --engine all --level extreme --seed 42017 --resume
& $py -m benchmarks.runner replay --case <identificador>
& $py -m benchmarks.runner compare --before <informe-base> --after <informe-nuevo>
```

Comprueba la ruta de Python según el árbol real. Los comandos nuevos deben funcionar al terminar. Añade selección por motor, categoría, dificultad y semilla, salida configurable, límite de tiempo, cantidad de casos, trabajadores, memoria y espacio temporal. Los niveles serán rápido, estándar, extremo, resistencia, nocturno y comparativo. El nocturno debe poder ejecutarse bajo demanda sin instalar tareas programadas en el equipo.

Cada caso debe contener un identificador estable, semilla, versión del generador, idioma, familia documental, dificultad, transformaciones aplicadas, resultado esperado y tolerancia justificada. Genera primero una representación conocida del libro y después produce PDF, EPUB, DOCX, imágenes o pares bilingües. La respuesta correcta debe ser independiente del motor evaluado. Comprueba que el generador realmente introdujo el defecto previsto.

Implementa controles sanos junto a ejemplos con fallos, variaciones de una sola característica y combinaciones reproducibles. Incluye pruebas de invariantes, por ejemplo cambiar los márgenes no debe cambiar las palabras. Reduce automáticamente los fallos a un ejemplo pequeño cuando sea viable. Conserva la semilla y los recursos mínimos para reproducirlos.

Produce JSON o JSONL para máquinas, CSV y un informe HTML local con filtros, ejemplos, diferencias visuales, denominadores, errores y comparación de revisiones. Registra versión de dependencias, sistema, CPU, memoria, fuentes, modelo OCR, idioma, caché, paralelismo, tiempos y consumo máximo. Distingue aprobado, fallido, omitido, bloqueado, cancelado y no evaluable. Proporciona códigos de salida utilizables por integración continua.

### Volumen objetivo del corpus

| Área | Casos objetivo |
|---|---:|
| Extracción PDF | 5.000 |
| Párrafos | 20.000 |
| Capítulos | 10.000 |
| OCR | 10.000 |
| Traducción | 20.000 |
| Gramática y tipografía | 10.000 |
| Maquetación PDF | 5.000 |
| EPUB | 5.000 |
| Ilustraciones | 5.000 |
| Recuperación y estabilidad | 2.000 |
| Total | 92.000 |

Son objetivos de cobertura progresiva. Genera bajo demanda y por lotes. Cuenta por separado casos diseñados, únicos, generados, ejecutados y aprobados. Evita inflar la cobertura cambiando únicamente nombres, metadatos o semillas equivalentes. Comienza con una muestra representativa de cada familia y aumenta la escala según los recursos medidos. No llenes el disco. Conserva puntos de reanudación y registra lo que no se haya ejecutado.

### Primera entrega verificable

Haz funcionar primero un recorrido completo con un PDF sintético, un par de traducción alterado, un control sano y un fallo de guardado simulado. Demuestra que una alteración intencional produce un informe fallido, que el control pasa y que el caso se reproduce por identificador. Fija una línea base antes de cambiar los motores. Continúa inmediatamente con la fase 2.

## 2. Auditoría de integridad de extremo a extremo

Crea un inventario de contenido y procedencia con identificadores estables para capítulos, bloques, imágenes, pies, tablas, notas, enlaces, estilos y metadatos. Compara fuente conocida, análisis, edición, guardado, reapertura, exportación y reimportación. Aprovecha la representación intermedia y el comparador existentes si están disponibles.

- Conserva por separado el texto literal y una normalización documentada para comparación. No ocultes cambios de cifras, signos, negaciones, acentos, nombres o palabras partidas.
- Reconoce bloques divididos, fusionados, reordenados, repetidos y eliminaciones explícitas. Diferencia una exclusión del usuario de una pérdida involuntaria. Señala la primera etapa donde aparece el daño y enlaza la página o bloque correspondiente.
- Evalúa documento sin editar, edición de una palabra, cambio exclusivo de diseño y exportación a otro formato. Define las pérdidas esperadas de cada formato y advierte antes de exportar cuando sean relevantes.
- Introduce defectos de prueba de uno en uno y combinados. Debe detectarse una nota perdida aunque el número total de palabras coincida. Una página insertada no debe convertir el resto del libro en falsos positivos.

## 3. Extracción PDF y reconstrucción de párrafos

Amplía los grupos de estrés actuales sin repetir sus casos. Construye familias independientes y una prueba combinada de principio a fin.

- Tipografía con ligaduras, espacios ausentes, letras separadas, fuentes parciales, mapas Unicode ausentes, falsas versalitas y caracteres combinados.
- Geometría con rotaciones, recortes, márgenes desiguales, columnas, páginas mixtas, texto diagonal y orden de dibujo diferente al de lectura.
- Páginas digitales, escaneadas e híbridas con OCR invisible, texto duplicado, ilustraciones fragmentadas, transparencias, títulos sobre imágenes, fondos decorativos y texto vectorial.
- Índices equivocados, anuncios, cabeceras variables, páginas vacías, recursos ausentes y marcadores contradictorios. Usa archivos sintéticos de tamaño acotado y comprueba una recuperación comprensible.
- Japonés vertical, furigana, chino tradicional, coreano, español e inglés en la misma edición. Verifica que eliminar duplicados no elimine repeticiones narrativas legítimas.
- Párrafos entre páginas, guiones de partición frente a compuestos reales, rayas con incisos, diálogos consecutivos, puntos suspensivos, monólogos, silencios intencionales, cartas, poemas, mensajes, estadísticas, habilidades, onomatopeyas y texto alrededor de ilustraciones.
- Evalúa orden de lectura, precisión de espacios, palabras omitidas, texto duplicado y F1 de los límites de párrafo. Implementa selección de estrategia por página cuando los resultados lo justifiquen. Ante una lectura dudosa conserva la evidencia y señala el fragmento.

## 4. Aprendizaje local de correcciones

Estudia lnc/motor/convert/pdf_paragraphs.py, edit_samples, los perfiles de grupo y los límites vigentes. Comprueba cuándo se aceptan cinco muestras y qué umbral cambia. Conserva la compatibilidad con perfiles antiguos.

Registra únicamente decisiones verificables de unir o separar. Distingue cambios de texto, edición estilística, corrección estructural y deshacer. Evita aprender dos veces al guardar, volver a abrir, rehacer o importar una revisión. Incluye decisiones confirmadas y controles para evitar sesgo hacia los errores corregidos.

Extrae sangría, separación, geometría, posición en página, tipografía, puntuación, clase de bloque y contexto local. Usa perfiles independientes por diseño o grupo y una alternativa general para libros desconocidos. Aprende localmente con datos mínimos, con posibilidad de inspeccionar, desactivar, restablecer y revertir. No uses el texto privado para entrenamientos externos.

Compara reglas actuales, umbral calibrado y un clasificador ligero. Evalúa correcciones accidentales, perfiles escasos y cambios de diseño dentro de una serie. Un perfil nuevo solo debe activarse si mejora datos reservados sin degradar los casos críticos. Si no hay evidencia suficiente, conserva el comportamiento anterior.

## 5. Traducción, gramática y tipografía

Reproduce la medición histórica mediante python -m tests.translation_quality en el árbol aislado. En una medición anterior se detectaron 12/14 traducciones parciales, 11/19 omisiones, 13/22 adiciones, 18/19 repeticiones y 0/3 casos por cada categoría de género, tratamiento y sentido. Hubo 0/35 falsas alarmas. Comprueba la revisión y los denominadores actuales. Es una muestra pequeña de los detectores, no una estimación general de la calidad de los proveedores.

Construye pares sanos y alterados en español, inglés y japonés, ampliables a otros idiomas. Incluye traducciones libres válidas y varias respuestas aceptables. Separa validación estructural, lingüística, terminológica, semántica y narrativa.

- Cubre omisión, invención, duplicación, negación, sujeto, interlocutor, género, parentesco, honoríficos, cantidades, monedas, unidades, tiempo verbal, incertidumbre, tratamiento, modismos y contradicciones con el canon.
- Distingue «casi murió» de «murió», «podría volver» de «volveré», «hermana mayor» de «hermana menor» y «tres días» de «tres años». Incluye controles de sujeto omitido legítimo en español y ambigüedad real en japonés.
- Conserva HTML, notas, tablas, ilustraciones, espacios significativos, glosarios, nombres, números y símbolos. Los defectos estructurales que destruyen contenido impiden aplicar el segmento. Los juicios semánticos inciertos se presentan para revisión humana con evidencia.
- Prueba las reglas con y sin contexto de serie. Excluye datos privados, propuestas sin confirmar, revelaciones futuras y capítulos posteriores, incluso al procesar un tomo entero. Registra exactamente qué contexto recibe el proveedor simulado.
- Amplía gramática y tipografía con rayas, comillas anidadas, interrogaciones, voseo, tuteo, regionalismos, nombres inventados, poesía, mensajes y cambios de idioma. Incluye índices UTF-16, emojis, combinaciones Unicode y etiquetas intercaladas. Verifica aplicar, deshacer y reabrir. Una respuesta tardía no debe modificar texto nuevo.
- Usa FakeTransport, FakeBatches, Clock y offline() o sus equivalentes actuales. Simula tiempos de espera, cuotas, respuestas incompletas, cambios de orden, reintentos, cancelación, reanudación y costes con caché. Comprueba que un reintento no duplique texto ni ignore los topes. No hagas solicitudes reales de pago.

Mide precisión, exhaustividad, F1 y falsos positivos por categoría, idioma y dificultad. Evalúa por separado reglas, modelo local y revisión humana. No deduzcas la corrección semántica únicamente de la longitud o similitud entre textos.

## 6. Detección avanzada de capítulos

Combina señales tipográficas, geométricas, semánticas, de secuencia, índice, marcadores y similitud visual. Registra por candidato las señales a favor y en contra. Distingue portadilla, capítulo, subtítulo, punto de vista, interludio y material adicional.

Genera capítulos 0, -1, 1.5, romanos, duplicados, ausentes y sin título, EX 01, prólogos múltiples, epílogos alternativos, historias paralelas, 第十二章, プロローグ y 幕間. Añade títulos en varias páginas, a mitad de hoja, como imagen o dibujo, índices desplazados y recopilaciones que reinician la numeración. Incluye gritos centrados, logotipos y nombres que parecen títulos. Mide precisión y exhaustividad de límites, nivel jerárquico y texto reconocido por separado. Permite revisar candidatos dudosos sin inventar capítulos.

## 7. OCR y documentos degradados

Genera las páginas limpias con transcripción y coordenadas conocidas. Aplica transformaciones individuales y combinaciones elegidas para cubrir interacciones, evitando el producto cartesiano completo.

| Variable | Valores de referencia |
|---|---|
| Resolución | 72, 96, 150, 200, 300 y 600 DPI |
| Inclinación | 0 y ambos signos de 0,5°, 1°, 3°, 5° y 10° |
| Calidad JPEG | 10, 25, 50, 75 y 95 |
| Imagen | Ruido, desenfoque, manchas, bajo contraste, inversión y sombras |
| Página | Curvatura, recorte, fondo amarillento, papel texturizado e ilustraciones |
| Escritura | Horizontal, vertical, mixta, furigana y columnas |

Evalúa confusiones I/l/1, O/0, rn/m, cl/d, S/5, B/8, tipos de guion, signos de apertura y caracteres japoneses parecidos. Compara OCR directo y con preprocesamiento reversible. Calcula CER y WER con normalización declarada, métricas de regiones, orden de lectura, latencia y memoria. Para japonés y chino usa métricas por carácter y explicita cualquier segmentador. Comprueba que el texto invisible previo no se duplique. Identifica paquetes de idiomas ausentes como requisito pendiente.

## 8. Composición PDF y regresión visual

Extiende tests/reference_bench.py y las pruebas de maquetación. Cubre párrafos de más de veinte páginas, palabras de centenares de caracteres, títulos de página completa, múltiples notas, notas más largas que una página, tablas gigantes, capitulares, transparencia, escritura bidireccional, fuentes sin glifos, orientación variable y márgenes de encuadernación.

Detecta desbordamientos, recortes, texto invisible, solapamientos no intencionados, hojas vacías, viudas y huérfanas, títulos aislados, imágenes deformadas, notas alejadas de su llamada e índices erróneos. Prueba que el paginador avance incluso con un elemento más grande que el área disponible.

Fija fuentes, resolución y versión del renderizador para la referencia. Distingue cambios de tipografía y antialiasing de pérdidas reales. Compara inventarios y geometría además de píxeles. Conserva ejemplos de diferencias. No actualices imágenes patrón automáticamente para ocultar regresiones.

## 9. EPUB, Word y conservación de recursos

Ejecuta ciclos de apertura, edición mínima, exportación, reapertura y comparación con EPUB 2 y 3, diseño fijo y fluido, CSS en cascada, SVG, MathML, tablas anidadas, notas emergentes, fuentes incrustadas, rubí, escritura vertical, enlaces relativos, WebP, miles de recursos y referencias incompletas.

En edición fiel compara el contenido de cada recurso y distingue los cambios permitidos de diferencias irrelevantes del ZIP. Comprueba manifiesto, spine, navegación, destinos de enlaces, estilos y metadatos. Valida con el comprobador interno y EPUBCheck si está disponible. Registra compatibilidad por lector solo con evidencia real. Incluye DOCX con secciones, estilos heredados, notas, encabezados, imágenes flotantes y tablas. Prueba que una conversión fallida conserve todos los archivos anteriores, incluido el directorio de imágenes de Markdown.

## 10. Recuperación y estabilidad

Crea puntos de fallo controlados en proyectos temporales para interrumpir antes, durante y después de guardar, sustituir archivos, migrar revisiones, exportar, empaquetar y aplicar traducciones. Simula disco lleno mediante un adaptador que devuelva el error correspondiente. Simula archivos bloqueados, sincronización de OneDrive, dos ventanas, recurso eliminado, original modificado, proyecto incompleto, pérdida de conexión y respuesta parcial. Interrumpe solo procesos de prueba que hayas creado. No reinicies Windows ni llenes la unidad real.

Verifica siempre la última revisión íntegra, la salida anterior, la coherencia entre archivo y recursos, las copias recuperables, la idempotencia al reanudar, el desbloqueo posterior y la explicación al usuario. Reabre el proyecto en otro proceso y con preferencias vacías. Comprueba que los proyectos portátiles no mezclen volúmenes o versiones ni pierdan hechos, notas privadas o estados editoriales.

## 11. Ilustraciones, rendimiento y megavolúmenes

Evalúa imágenes casi iguales con texto distinto, portadas con letras pequeñas, márgenes blancos intencionales, dobles páginas, contenido en el lomo, monocromo, transparencia, distintos perfiles de color, imágenes fragmentadas o repetidas y proporciones extremas. Conserva los originales. Ante una coincidencia aproximada recomienda revisión en vez de eliminar automáticamente. Distingue deduplicar bytes de eliminar apariciones narrativas legítimas. Mide recortes indebidos, falsas fusiones, legibilidad y deformación.

Prueba libros de 500, 1.000, 3.000, 5.000 y 10.000 páginas de forma escalonada. Reutiliza el banco de traducción para 10.000, 50.000 y 100.000 segmentos simulados. Define primero presupuestos según el hardware. Interrumpe con diagnóstico y guarda progreso si se superan. No fuerces la ejecución de cargas extremas mientras otra sesión esté midiendo o compilando.

Mide apertura, análisis, navegación, guardado, exportación, cancelación y reapertura. Separa arranque frío y caliente, mediana, percentil 95 con suficientes muestras, memoria máxima del árbol de procesos, crecimiento sostenido, temporales, archivos abiertos y respuesta de la interfaz. Añade ciclos prolongados de abrir, editar, deshacer, guardar y cerrar. Guarda las condiciones del ensayo.

Revisa el antecedente de test_pdf_frames_many_separate_strokes_are_fast en la auditoría de motores. Conserva su aserción funcional. Instrumenta el trabajo real del algoritmo y mide aparte el tiempo en condiciones comparables. No aumentes umbrales ni elimines pruebas solo para obtener una ejecución verde.

## 12. Clasificadores ligeros y entrenamiento verificable

Separa cuatro actividades en código e informes: pruebas deterministas, ajuste de umbrales, entrenamiento supervisado y evaluación de modelos externos. Generar casos y ejecutar pruebas no equivale a entrenar.

- Prioriza párrafos, capítulos, cabeceras y clasificación de páginas. Compara heurísticas, regresión logística y árboles ligeros. Evalúa ONNX solo si aporta ventajas medidas. Conserva algoritmos deterministas para integridad, enlaces, publicación y maquetación.
- Divide los datos por libro, serie, grupo editorial y familia de plantilla antes de generar variantes. Una página y sus degradaciones pertenecen a una sola partición. Reserva un conjunto de prueba congelado y otro de estilos desconocidos. Usa validación para elegir modelo y umbral. Evita ajustar repetidamente sobre la prueba final.
- Mantén un registro de procedencia, permisos, versión del corpus, semillas, características, clases, hiperparámetros, errores, calibración y modelo anterior. Los datos sintéticos permiten evaluar condiciones conocidas. Declara la falta de evidencia sobre novelas reales cuando corresponda.
- Entrena y evalúa al menos un candidato local reproducible si los datos y dependencias lo permiten. Implementa comandos documentados para preparar datos, entrenar, evaluar y volver al comportamiento previo. Conserva la inferencia opcional y el funcionamiento sin modelo. No instales dependencias pesadas en la aplicación base solo para entrenar.
- Activa un candidato únicamente si mejora el criterio fijado antes del ensayo, mantiene la integridad y cumple los límites de rendimiento. Si no supera la línea base, conserva las reglas actuales y documenta el resultado negativo. No entrenes con novelas privadas, servicios remotos o recursos de licencia dudosa sin autorización.

## Metas y criterios de decisión

Usa estas metas iniciales para orientar la mejora. No las presentes como resultados alcanzados. Declara fórmulas, denominadores, tamaño mínimo y cobertura por categoría antes de medir.

| Indicador | Meta inicial |
|---|---:|
| Recuperación de texto digital limpio | ≥ 99,9 % |
| Límites de capítulo | F1 ≥ 99 % |
| Límites de párrafo | F1 ≥ 98 % |
| Ilustraciones esperadas conservadas | 100 % |
| Notas y enlaces compatibles conservados | 100 % |
| Exhaustividad de detección de omisiones | ≥ 95 % |
| Exhaustividad de detección de adiciones | ≥ 95 % |
| Falsas alarmas en controles sanos | ≤ 2 % |
| EPUB válidos en casos compatibles | 100 % |
| Pérdidas silenciosas observadas | 0 |
| Fallos de recuperación en escenarios controlados | 0 |
| Regresiones de rendimiento sin justificar | 0 |

Informa resultados por grupo y agregados. Muestra intervalos de confianza cuando proceda, separa ejemplos correlacionados y señala muestras insuficientes. Para cada regresión crítica conserva un caso reproducible. No compenses una pérdida de contenido con una mejor puntuación visual. No bajes la dificultad, excluyas fallos ni cambies etiquetas para cumplir metas. En casos ambiguos documenta la revisión humana pendiente.

## Protocolo de trabajo y entrega

1. Mantén el laboratorio fuera del flujo normal del usuario. Registra las pruebas rápidas de regresión que merezcan permanecer en tests/runner.py y su selección por cambios. Mantén las campañas pesadas fuera de la suite diaria. Usa identificadores en inglés, comentarios y textos de usuario en español, respetando las capas de CLAUDE.md. El procesamiento pesado de PyMuPDF debe ejecutarse en procesos de trabajo.
2. En cada corrección reproduce primero el error en una muestra mínima, demuestra por qué falla, corrige la causa y compara antes y después con la misma semilla y configuración. Para cada cambio de conversión PDF crea el caso sintético requerido por el repositorio. No dejes funciones sin conectar ni pruebas que solo comprueben detalles internos.
3. Respeta el orden de entrega de CLAUDE.md. Primero ejecuta únicamente las pruebas nuevas o adaptadas mediante test_convert.py --solo <nombres>. Si cambia la aplicación, usa /build-exe en una ventana de trabajo sin colisiones, comprueba Chromium y el arranque. Después ejecuta la suite completa para los cambios compartidos y la entrega final. Nunca lances --cambios ni la suite completa antes de la compilación requerida. No solapes compilación, arranque del ejecutable y suite. Si una compilación está bloqueada, registra el motivo y continúa con tareas independientes compatibles.
4. Ejecuta Ruff con la versión fijada en requirements-dev.txt y git diff --check. Documenta cualquier fallo previo por separado. No anuncies que toda la suite pasó si solo repetiste una selección.
5. Entrega en cada hito los archivos modificados, pruebas y escenarios protegidos, mediciones comparables, efectos secundarios, limitaciones y comandos para repetirlo. Incluye las rutas de los informes y del ejecutable cuando se haya construido. Mantén una lista priorizada de los peores casos pendientes y de los cambios que requieren coordinación con la hoja de ruta.
6. Antes de detenerte, actualiza docs/avance-laboratorio-motores.md con rama, SHA, cambios pendientes, semillas, campañas completadas, último resultado, comandos de reanudación y siguiente tarea concreta. Si se agota el contexto, continúa desde ese registro. No sobrescribas la línea base con el resultado de la versión candidata.

Empieza ahora. Verifica el aislamiento de la sesión, inventaría las pruebas actuales y construye el primer recorrido reproducible de la fase 1. Después avanza por las fases restantes. La evidencia de mejora debe poder reproducirse en otro equipo sin utilizar una novela personal, claves de API ni una conexión de pago.
