# Prompt para Antigravity · Vista PDF en vivo y edición paginada en LightScriptor

## Misión

Implementa en LightScriptor, aplicación de escritorio para Windows con Python 3.14, PySide6 y PyMuPDF, una vista previa del PDF de salida que se actualice mientras el usuario escribe. Utiliza el motor real de exportación. Permite revisar y ajustar la maquetación sin guardar el capítulo, cerrar el editor ni crear archivos junto al original. Después incorpora edición paginada directamente sobre el diseño de impresión.

El flujo principal debe ser abrir un libro, editar un párrafo en la Hoja, elegir PDF en el panel derecho y ver el resultado con el tamaño, márgenes, tipografía, ilustraciones, notas y numeración de la edición actual. Al pulsar sobre un párrafo del PDF, el editor debe llevar al usuario a su texto. La vista Original debe seguir mostrando el documento de entrada.

Trabaja en español. Inspecciona, planifica, implementa y comprueba el resultado. No te detengas después del plan. Entrega primero un recorrido funcional completo y continúa por las nueve fases. No reemplaces la aplicación nativa por una web o una maqueta. Conserva el código funcional existente y evita rediseños ajenos a esta función.

## 0. Preparación segura y coordinación

1. Repositorio de referencia en Windows: la carpeta principal. Verifica la raíz con git rev-parse --show-toplevel. Lee las instrucciones aplicables de AGENTS.md, CLAUDE.md y .claude/modulos/editor.md, motor.md, ventana.md, util.md y pruebas.md. Comprueba si existen reglas adicionales del entorno. Lee README, LightScriptor.spec, tests/runner.py y las guías de compilación y verificación. Si una habilidad de Claude no está disponible en Antigravity, consulta su SKILL.md y utiliza los scripts locales equivalentes cuando estén disponibles.
2. Comprueba git status --short, git worktree list, rama, revisión inicial, remotos y procesos de prueba o compilación activos. Hay dos tareas concurrentes conocidas, feat/hoja-de-ruta y feat/laboratorio-motores. Confirma su estado actual. La primera puede estar cambiando window.py, web.py, las opciones y la salida PDF. La segunda puede estar midiendo rendimiento. No edites, pruebes ni compiles en sus directorios.
3. Usa un worktree y una rama propios para esta tarea, por ejemplo .claude/worktrees/pdf-en-vivo y feat/pdf-en-vivo, siguiendo las instrucciones del repositorio y partiendo de una revisión estable. Si ya existe un árbol de esta tarea, comprueba su identidad y reanúdalo. Conserva todos los cambios sin confirmar. No copies trabajo ajeno en curso, no cambies la rama principal, no uses stash, reset destructivo ni clean. No hagas commit, merge, push ni PR sin autorización expresa.
4. Guarda cambios concentrados en módulos nuevos con puntos de integración pequeños. Identifica archivos compartidos y registra cómo reconciliar cambios cuando las otras ramas estén disponibles. En especial, comprueba si ya existe lnc/sesion/render.py y su clase Renderer. Si existe en la base, evalúa reutilizarla. Si solo existe en otra sesión, define una interfaz compatible y usa los mecanismos de procesos disponibles en tu base. No importes módulos de otro worktree ni dependas de rutas absolutas locales.
5. Respeta la separación entre motor, sesión e interfaz. Ni motor ni sesión deben depender de Qt. PyMuPDF y la composición pesada deben ejecutarse en procesos de trabajo. Verifica los límites de tamaño de archivos de tests/test_architecture.py, en particular window.py. Extrae código cuando sea necesario sin aumentar esos límites. Mantén identificadores en inglés, mensajes y documentación en español.
6. Crea docs/plan-pdf-en-vivo.md y docs/avance-pdf-en-vivo.md con estado por fase, decisiones, pruebas, mediciones, riesgos de integración y siguiente acción concreta. No guardes libros personales ni imágenes reales en Git. Usa documentos sintéticos y directorios temporales aislados. No modifiques preferencias ni la biblioteca personal durante las pruebas.

## 1. Pestaña PDF y primera vista fiel

Traza el recorrido actual desde el editor hasta la exportación y documenta qué parte se puede compartir. Revisa como mínimo estos puntos, verificando los nombres en la revisión real.

| Área | Archivos y símbolos orientativos |
|---|---|
| Panel y pestañas | lnc/editor/texteditor/window.py, side_panel.py, show_side, sync_side_controls, WEB_TAB y text_tab |
| Texto sin guardar | chapter_epub, follow_cursor, sincronización de Hoja, Código HTML y Hoja web |
| Exportación | lnc/ventana/app/files.py, generate_pdf, prepare_output, write_options |
| Opciones y conversión | lnc/sesion/conversion.py, _pdf_options, _write_pdf y convert.write_pdf |
| Composición | lnc/motor/typeset/composer.py, layout.py, paginate.py, footnotes.py, reference.py y chrome.py |
| Paginación y ubicación | Paginator, Assembler, PageMap.pages, PageMap.places, PageMap.find |
| Diseño de referencia | lnc/ventana/reference_panel.py y lnc/sesion/reference.py |
| Comparación | lnc/motor/fidelity.py, lnc/motor/compare/ y lnc/ventana/fidelity.py cuando existan |

### Contrato funcional

- Añade la pestaña «PDF» al panel lateral. Distingue claramente «Original» y «PDF de salida» en ayudas y nombres accesibles. Conserva EPUB, Hoja web y Texto original, incluidos los casos en que faltan Chromium o traducciones guardadas. No dependas de que PDF ocupe un índice fijo. Revisa atajos, preferencias antiguas, menús y todas las condiciones que interpretan los índices. El panel debe caber a escala del 150 %.
- La pestaña debe funcionar con cualquier origen que ya admita la generación PDF, incluidos EPUB y Word. Evita activar Chromium solo para dibujar el PDF cuando no haga falta. Si una función depende de un componente ausente, muestra el motivo y permite continuar editando.
- Crea una instantánea independiente de la edición efectiva. Incorpora los cambios aún no confirmados del capítulo, su formato, imágenes, estilos, notas, títulos, capítulos incluidos o excluidos, separadores, metadatos, plantilla y opciones actuales. Revisa cómo chapter_epub usa una copia y convert.edit_section. Protege también objetos anidados mutables. Si cambió el número de bloques, remapea las filas y anclas posteriores.
- Al salir de Hoja web espera a que llegue la última edición asíncrona. Si el HTML está transitoriamente incompleto, conserva la última vista válida y muestra un aviso no modal. No alteres la fuente de verdad del editor.
- Comparte con la exportación la preparación pura del contenido y sus opciones. No invoques directamente un flujo que guarde revisiones, cambie el libro, escriba versiones, abra diálogos, marque el tomo como publicado o modifique su historial. No apliques cambios a la sesión real por el simple hecho de previsualizar.
- En la primera entrega genera en un proceso separado un PDF completo temporal de la instantánea y dibuja la página visible con PyMuPDF. Usa directorios privados por sesión y revisión, nombres sin datos sensibles y cierre correcto de descriptores en Windows. No escribas sobre el original, el PDF exportado ni el directorio del usuario.
- Presenta una barra compacta con tamaño de papel, zoom, navegación, página actual, total, «Actualizar ahora», seguimiento del cursor, guías y opciones. Muestra el estado con texto y no solo con color. Proporciona estados «Preparando», «Actualizando», «Vista provisional», «PDF actualizado» y «No se pudo actualizar».

**Primer hito.** Demuestra que una palabra escrita sin guardar aparece en el PDF, que deshacer la elimina y que cerrar el editor descartando cambios no altera el libro ni su salida anterior. Con el mismo contenido y opciones, compara la previsualización completa con una exportación normal en un entorno aislado.

## 2. Actualización automática y control de concurrencia

- Observa las señales reales de edición, pegado, formato, estilos, imágenes, notas, tablas, capítulos, metadatos, cambio de plantilla, opciones PDF, deshacer y rehacer. Separa los eventos que cambian el contenido de los que solo requieren redibujar la vista, como zoom, selección y desplazamiento.
- Usa un temporizador reiniciable, inicialmente de 500 ms y configurable al menos entre 300 y 800 ms. Permite desactivar la actualización automática y conservar «Actualizar ahora». No recompongas el libro por pulsación. Si la pestaña está oculta, registra que la vista está pendiente y actualiza al volver.
- Identifica cada petición por sesión de editor, libro, revisión de contenido, revisión de opciones y trabajo de renderizado. Agrupa solicitudes pendientes, conserva la intención más reciente y descarta resultados antiguos aunque lleguen después. Un trabajo de zoom no debe invalidar innecesariamente el documento compuesto.
- Evita bloquear el hilo de Qt durante la captura, serialización, composición, lectura y renderizado de libros grandes. Mide el coste de copiar la instantánea. Cuando sea útil, reutiliza recursos inmutables y envía cambios por bloque. Nunca envíes objetos Qt o manejadores abiertos de MuPDF entre procesos.
- Evita monopolizar el proceso de exportación o interferir con traducción, OCR, guardado y otras tareas. Prioriza la acción explícita del usuario. Limita procesos, colas y memoria. Aprovecha la infraestructura existente y comprueba el arranque bajo multiprocessing de Windows y PyInstaller.
- Si falla un proceso, conserva la última vista válida, informa de que está desactualizada y permite reintentar. Ante cambios rápidos, cancelación, cierre de pestaña, cierre de libro o salida del programa, libera temporizadores, señales, procesos y archivos propios. No esperes indefinidamente en el hilo de interfaz.

**Aceptación.** Simula una edición A lenta seguida de B rápida, cambia de libro durante una solicitud y cierra el editor mientras se compone. Nunca muestres A sobre B ni resultados del libro anterior. Verifica que el programa no deje procesos huérfanos ni bloquee el archivo exportado.

## 3. Visor, zoom y navegación

Implementa página individual, doble página, desplazamiento continuo y miniaturas. Reserva la comparación con el original para la fase 8. Añade navegación por número de página, flechas, rueda, teclado, primera y última página, zoom entre 25 % y 400 %, ajuste a página y a ancho. Ofrece tamaño físico real solo si la calibración de pantalla lo permite y explica su precisión.

Respeta portada independiente, hojas pares e impares, páginas vacías intencionales, encuadernación, orientación, dimensiones mixtas y márgenes espejo. Mantén el punto de lectura al cambiar de zoom, redimensionar o alternar vistas. En pantalla de alta densidad usa la escala física correcta. Solicita imágenes acordes con el tamaño visible y evita rasterizar miles de páginas a máxima resolución.

Virtualiza listas y miniaturas. Prioriza páginas visibles y precarga un margen pequeño alrededor. Usa una caché con expulsión por uso y límite en bytes. Muestra un indicador cuando falten páginas por dibujar. No confundas la caché de imágenes con la caché de composición.

**Aceptación.** Comprueba portadas, páginas enfrentadas, salto al final, zoom repetido y navegación continua en documentos pequeños y grandes. Cambiar el zoom no debe recalcular líneas ni alterar la paginación.

## 4. Sincronización bidireccional con el editor

Amplía el mapa real de composición. Comprueba qué contiene PageMap antes de diseñar la extensión. Las anclas existentes pueden indicar un archivo y una altura sin precisar la posición de cada carácter.

- Conserva identificadores de bloque de la instantánea y su correspondencia con capítulo, rango de texto visible, página física y rectángulos en puntos PDF. Admite que un párrafo se distribuya en varias páginas o que una página contenga fragmentos de varios bloques.
- Mantén la relación entre texto fuente, texto visible, índices de Qt en UTF-16, índices de Python y transformaciones tipográficas. Cubre ligaduras, palabras partidas, entidades HTML, caracteres combinados, emojis, espacios normalizados, furigana y texto bidireccional.
- Del editor al PDF, localiza el fragmento del cursor, desplázate lo mínimo y resáltalo temporalmente. Ofrece «Seguir cursor» y una acción para recuperar la posición tras navegar manualmente. Evita saltos durante una selección o composición IME.
- Del PDF al editor, convierte coordenadas contemplando zoom, desplazamiento, rotación, escala de pantalla y doble página. Lleva el foco al bloque o rango correcto, incluidos títulos, notas, tablas e ilustraciones. Si el objeto dispone de editor de propiedades, permite abrirlo mediante una acción explícita.
- Si el destino está en otro capítulo, usa el flujo existente de navegación y protección de cambios. No sobrescribas ni confirmes el borrador sin respetar el contrato actual. Evita ciclos de sincronización y distingue eventos de usuario de movimientos programáticos.
- No busques solo por texto, pues varias páginas pueden contener la misma frase. Para índices, folios, encabezados o contenido generado sin correspondencia precisa, explica el origen y ofrece la opción pertinente. Si solo existe precisión por bloque, indícala y evita seleccionar un carácter incorrecto.

**Aceptación.** Usa tres párrafos idénticos en páginas distintas, un párrafo cortado entre dos páginas, una nota al pie y una ilustración. Comprueba los dos sentidos, cambios de zoom y reubicación después de insertar texto al principio del libro.

## 5. Repaginación incremental con garantía de fidelidad

Optimiza una vez que el recorrido completo sea correcto y medible. Mantén la composición completa como referencia y alternativa segura.

1. Separa invalidación de contenido, estilos, métricas de fuente, geometría, recursos y dibujo. Registra por página las dependencias y el estado necesario para reanudar la composición.
2. Localiza el primer punto seguro anterior al cambio. Considera que un título unido a su primer párrafo, las viudas, las huérfanas y las notas pueden afectar a la página previa.
3. Recompón hacia adelante. Reutiliza páginas posteriores únicamente si coinciden las entradas y el estado de salida relevante, incluidos bloques pendientes, fragmentos de tablas, notas, numeración, paridad, encabezados y estilos. No te bases solo en la igualdad del texto o del número de página.
4. Invalida globalmente ante cambios de papel, márgenes, fuentes globales o plantilla cuando no puedas demostrar equivalencia. Respeta las dos pasadas del paginador, el índice y sus referencias. Comprueba los cambios de 9 a 10 y de 99 a 100 páginas, páginas en blanco y capítulos que deben empezar en recto.
5. Una muestra rápida del capítulo o la zona visible puede servir como vista provisional. Señálala claramente y no inventes numeración definitiva. Sustitúyela por el resultado verificado de la revisión más reciente. Si la reutilización no es segura, vuelve a componer el libro completo.
6. Compara sistemáticamente el resultado incremental con una composición completa independiente de la misma instantánea. Contrasta páginas, textos, posiciones, imágenes, enlaces, notas, folios, índice y renderizado con tolerancias documentadas. Ignora únicamente metadatos volátiles demostrados. No exijas igualdad binaria de archivos PDF si contienen marcas de tiempo distintas.

**Aceptación.** Crea secuencias deterministas de inserción, borrado, cambio de estilo y deshacer. No debe acumularse deriva tras múltiples ediciones. Muestra cuántas páginas se recalcularon en una edición local y por qué se invalidó el resto cuando proceda.

## 6. Ajustes de maquetación en vivo

Reutiliza las opciones del libro y del diseñador de plantillas. Ofrece tamaño de papel A4, A5, A6, B5, personalizado y modelo importado, orientación, márgenes superior e inferior e interior y exterior, encuadernación, páginas enfrentadas, interlineado, fuente, tamaño, separación de palabras, guionado, encabezados, pies, numeración, inicio de capítulo y posición de notas.

Comprueba primero qué parámetros acepta el exportador. Cuando falte una capacidad prevista, impleméntala en el modelo compartido, composición, exportación, validación, persistencia y migración correspondiente. Evita controles que solo cambien la apariencia del visor. Reproduce el comportamiento de diseños importados desde PDF, Word o escaneos. Valida combinaciones imposibles, como márgenes que eliminan el área útil, y ofrece soluciones comprensibles.

Distingue ajustes locales del visor de cambios editoriales persistentes. Permite previsualizar, aplicar, cancelar y restaurar valores. Conserva el historial y evita aplicar dos veces un cambio. La exportación definitiva debe reflejar el estado editorial confirmado. Si hay cambios sin aplicar, identifica claramente qué versión se va a exportar.

**Aceptación.** Cambia una plantilla, los márgenes, la fuente y la posición de notas. Comprueba aplicar, cancelar, deshacer, cerrar y reabrir. Compara la salida con el perfil confirmado.

## 7. Guías y diagnóstico visual

Dibuja sobre el visor una capa independiente del PDF con área segura, caja de texto, márgenes, medianil, líneas base, sangrías, encabezados, pies, límites de imágenes y reserva de notas. Cada guía se debe poder activar o desactivar. Añade iconos y descripciones accesibles además de colores.

Detecta y localiza texto cortado o desbordado, superposiciones accidentales, viudas y huérfanas, títulos aislados, espacios excesivos, imágenes deformadas, notas desplazadas, fuentes sustituidas y páginas vacías imprevistas. Distingue fondos, adornos y páginas en blanco deliberadas. Usa geometría y decisiones del motor cuando estén disponibles. Una sospecha debe presentarse como aviso, no como certeza.

Permite navegar entre incidencias, consultar su explicación y saltar al bloque editable. Reutiliza el informe de calidad y el centro de publicación si están integrados. No introduzcas las guías ni sus resaltados en el archivo exportado, las miniaturas de publicación o el contenido del libro.

**Aceptación.** Genera un documento sano y otro con problemas conocidos. Comprueba la localización y confirma que alternar las guías no cambia la exportación.

## 8. Comparación con el original y vistas simultáneas

Integra la comparación PDF original frente a PDF de salida utilizando el visor y los motores de fidelidad disponibles. Incluye vistas paralelas, desplazamiento vinculado opcional, superposición y diferencias visuales. Si las paginaciones difieren, prioriza las correspondencias de contenido verificadas. Expón enlaces dudosos y permite corregir la asociación manualmente. Si falta el comparador avanzado, ofrece comparación manual funcional y deja documentada la integración pendiente de comprobar.

Para fuentes sin un PDF original, permite seleccionar una referencia o usar la representación de origen existente, identificando si fue reconstruida. No presentes como original exacto una representación generada. Conserva el modo normal de edición. En pantallas anchas permite ver el editor, EPUB y PDF simultáneamente mediante paneles ajustables o una segunda ventana sincronizada. En pantallas pequeñas conserva la navegación por pestañas.

**Aceptación.** Inserta una página al inicio y comprueba que las páginas posteriores no se señalen todas como pérdida de contenido. Prueba una fuente EPUB sin PDF y una referencia seleccionada por el usuario.

## 9. Edición directa en Diseño de impresión

Implementa un modo de edición paginada adicional a la Hoja y Código HTML una vez estabilizado el visor. Mantén un único modelo de contenido, selección e historial. El PDF es una representación derivada del libro. Los cambios deben aplicarse al documento editable, nunca modificando los bytes del PDF de entrada.

- Presenta páginas separadas con márgenes, encabezados, pies, notas, ilustraciones y saltos reales. Muestra cursor y selección en la posición correspondiente. Utiliza el mapa bidireccional y las operaciones nativas del editor.
- Admite escritura, selección entre páginas, desplazamiento por teclado, cortar, copiar, pegar con formato, deshacer, rehacer, IME, inserción de objetos, edición de notas y control de saltos. Conserva la posición lógica mientras el texto cambia de página.
- Para objetos complejos abre su editor especializado. Si el mapeo no es fiable, ofrece volver al bloque de la Hoja sin perder selección ni contenido. Evita crear una segunda copia editable que pueda divergir.
- Conserva un modo de solo lectura seguro mientras falte el mapa de la revisión actual. Una vista que solo permite hacer clic para regresar a la Hoja cumple la fase 4, pero no la edición directa de esta fase.

**Aceptación.** Escribe al final de una página hasta provocar otra, borra para recuperar la distribución, pega texto con formato, edita una nota y deshaz los cambios. Alterna Hoja, Código HTML y Diseño de impresión. Verifica que no se pierdan texto, formato, imágenes, selección ni historial.

## Pruebas, rendimiento y entrega

### Matriz mínima

- Documentos sintéticos de 1, 10, 100 y 500 páginas. Ensaya 1.000 o más de forma progresiva si el equipo lo permite. Incluye capítulos largos, portadas, tablas, notas extensas, imágenes grandes, estilos de referencia y páginas pares e impares.
- Entrada PDF, EPUB con diseño propio, DOCX, texto y Markdown. Chrome o WebEngine disponible y desactivado cuando corresponda. Prueba también un libro sin capítulos, uno sin ilustraciones y una fuente ausente.
- Edición rápida, pegado grande, alternancia entre pestañas, borrador web pendiente, HTML incompleto, cambio de escala, cambio de libro, cancelación, cierre durante el cálculo y fallo simulado del proceso.
- Tema claro y oscuro, escalas al 100, 125 y 150 %, teclado y ventanas pequeñas. Comprueba que los flujos Original, EPUB, Hoja web y Texto original no sufran regresiones.
- Verifica con pruebas nativas Qt el funcionamiento real de pestañas y señales. Usa generación sintética mediante PyMuPDF y los ayudantes del proyecto. Reserva las pruebas pesadas para un banco separado. Usa el flujo real de ventanas y un ejecutable aislado para detectar fallos que no aparecen en modo offscreen.

### Objetivos iniciales, pendientes de medición

| Operación | Objetivo |
|---|---:|
| Latencia de entrada en el editor | Menos de 50 ms |
| Navegación a página ya almacenada | Menos de 100 ms |
| Recomposición local tras iniciar el cálculo | Menos de 500 ms |
| Presentación de la página visible tras iniciar el cálculo | Menos de 1 s |
| Resultados antiguos visibles sobre revisiones recientes | 0 |
| Pérdidas de contenido y alteraciones involuntarias | 0 |

Registra por separado espera del temporizador, captura, serialización, cola, composición, rasterizado y presentación. Mide también desde la última tecla hasta la vista final. Informa mediana, percentil 95 cuando haya suficientes muestras, memoria máxima de todos los procesos, equipo, tipo de libro, cantidad de páginas y caché fría o caliente. No presentes una muestra provisional como composición final. No relajes los objetivos para declarar éxito. Identifica cualquier limitación observada y el coste de las alternativas.

### Orden de verificación

1. Antes de corregir un fallo, prepara una reproducción mínima. Añade pruebas de comportamiento y registra los módulos nuevos en tests/runner.py, incluida la selección por cambios. Coordina ese archivo con las demás tareas. Sigue el orden de entrega de CLAUDE.md.
2. Usa el Python del entorno virtual. Verifica la ruta desde el directorio real. En el worktree propuesto suele ser ../../../.venv/Scripts/python.exe. Ejecuta primero solo las pruebas nuevas o adaptadas con test_convert.py --solo <nombres>. No uses --cambios ni la suite completa antes de la compilación requerida.
3. Para la entrega de la aplicación utiliza el flujo de /build-exe o su script equivalente siguiendo la guía local. Comprueba el empaquetado, la creación de procesos, Chromium y el arranque del ejecutable. Evita colisiones con el dist/ compartido y con el ejecutable que usa el usuario. Si hay otra compilación activa, no la interrumpas.
4. Después de compilar ejecuta la suite completa por el alcance transversal de esta función. Nunca solapes la suite, la compilación y el arranque de prueba. Verifica Ruff con la versión fijada en requirements-dev.txt, git diff --check y el estado de Git. Si corriges código tras compilar, verifica que el ejecutable entregado corresponda al código final.
5. Actualiza README, ayuda y atajos. Explica cómo activar PDF, qué implica «Vista provisional», cómo se aplican los ajustes y qué sucede si se cierra el editor sin guardar. Prepara capturas con el libro de demostración, sin contenidos personales.

### Formato del informe final

Entrega una tabla con las nueve fases, estado real, archivos, evidencia y límites. Incluye instrucciones breves para probar el resultado desde el ejecutable, rutas del binario y de los informes, resultados reales de pruebas y mediciones, diferencias frente a exportación completa y riesgos de integración con las otras dos ramas. Distingue claramente pendiente, parcial, implementado y verificado. No declares completada la función si solo existe una maqueta o si la vista sigue mostrando una versión guardada anterior.

Si la sesión se acerca al límite, deja en docs/avance-pdf-en-vivo.md la rama, revisión, archivos sin confirmar, último escenario comprobado, comandos reproducibles y siguiente acción. Al volver, verifica el árbol de trabajo y continúa desde allí.

Empieza ahora por la fase 0. El primer resultado que quiero poder probar es escribir en el editor, abrir PDF y ver el cambio sin guardar. Después completa las fases restantes en orden, manteniendo siempre operativa la vista básica.
