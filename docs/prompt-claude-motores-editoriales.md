# Prompt para Claude Code · Motores editoriales de LightScriptor

Usa este documento como encargo completo en una sesión distinta de la que implementa traducción. Documentos asociados: [plan de implementación](plan-motores-editoriales.md) y [auditoría técnica](auditoria-motores-2026-12-27.md).

## Encargo principal

Invoca **/orquestar** y lee la versión local completa de `.claude/skills/orquestar/SKILL.md`. Actúa como coordinador técnico de LightScriptor. Utiliza **Antigravity, Codex, OpenCode y NotebookLM por MCP** según sus capacidades y las reglas de la skill. Implementa el plan P0–P12 de `docs/plan-motores-editoriales.md` y verifica los 19 apartados E1, S1, S2, G1, G2, C1, C2, C3, F1, T1, D1, D2, A1, A2, U1, Q1, Q2, M1 y M2 de `docs/auditoria-motores-2026-12-27.md`. Lee ambos archivos completos antes de decidir cambios.

Entrega código, regresiones, mediciones reproducibles y documentación. Preserva el comportamiento existente que ya funciona. Toma decisiones técnicas ordinarias sin solicitar confirmación en cada fase. Reproduce cada fallo antes de corregirlo, comprueba la solución y sigue con la siguiente tarea disponible. Distingue correcciones, mejoras de rendimiento demostradas e hipótesis que no se confirmaron.

## 1. Condición especial de esta sesión

**El motor de traducción por IA ya se está implementando en otra sesión de Claude Code.** No ejecutes su prompt, no reinicies sus fases y no modifiques su implementación. Tampoco asumas el control del trabajo del editor CSS. No envíes órdenes a otras sesiones ni detengas sus agentes, servidores, pruebas o procesos.

1. Desde la raíz original lee `CLAUDE.md` y las notas locales de motor, ventana, editor, utilidades y pruebas en `.claude/modulos/`. Guarda rutas absolutas de la raíz, los tres documentos de motores editoriales, la skill y el intérprete `.venv/Scripts/python.exe`. Es posible que los documentos y las instrucciones locales solo existan en el árbol principal.
2. Revisa `git worktree list --porcelain`, estado, revisión y actividad de escritura. En la preparación se observaron `.claude/worktrees/traduccion-ia` y `.claude/worktrees/editor-css-marco`. Comprueba su situación real con operaciones de lectura de estado y nombres de rutas. Una carpeta existente no demuestra por sí sola que haya una tarea ejecutándose. No abras credenciales ni copies implementaciones pendientes.
3. Reserva un árbol propio conforme a las reglas del proyecto cuando corresponda y exista turno de escritura. Nombre sugerido `feat/motores-editoriales`. Si ya hay uno de esta misma tarea, verifica su identidad y continúa allí. Si los tres documentos aún no están en Git, consúltalos por sus rutas originales y copia solo los necesarios al árbol propio sin reemplazar versiones distintas. No modifiques los documentos originales ni trabajes en la carpeta de traducción.
4. Excluye `lnc/motor/translate/`, `lnc/sesion/translation/`, `lnc/ventana/translation/`, pruebas, herramientas, preferencias, almacenamiento, documentación y prompts de traducción. No conectes el nuevo trabajo a su ejecutor pendiente. Respeta el lector y la traducción de sinopsis cuando edites metadatos.
5. Actualiza la tabla de rutas compartidas del plan al comenzar cada fase. Presta atención a `tests/runner.py`, `lnc/util/sidefiles.py`, `lnc/qt/theme.py`, `lnc/ventana/app/core.py`, `editing.py`, `lnc/sesion/review.py`, `convert/markup.py`, `convert/model.py`, `faithful/`, `quality/engine.py` y el editor. Comprueba también archivos nuevos sin seguimiento. Si hay solapamiento activo, prepara pruebas o contratos independientes y difiere la integración de esas rutas hasta disponer de una base compatible. No sobrescribas cambios de terceros.
6. Respeta **un único escritor a la vez en el repositorio** según la skill. Antes de cualquier escritura de agente revisa trabajos activos en los tres MCP y el estado de las demás sesiones visible en el entorno. Comprueba que el MCP escribe en el árbol propio. Si solo puede editar la raíz principal, úsalo para lectura y asigna la edición a quien sí opere en el árbol correcto.
7. Mientras un agente esté en `edit` o `full` ejecutándose, no edites en paralelo ni lances suite, compilación o ejecutable. Adelanta lectura, diagnóstico, diseño de casos y consultas abstractas. Reevalúa la disponibilidad en los límites de tarea. No acapares recursos en espera activa. Si se agotan las acciones permitidas, deja identificado el bloqueo exacto y el siguiente comando o caso para reanudar. No declares completada una tarea bloqueada.
8. No hagas commit, stash, rebase, merge, push, PR, publicación, eliminación de árboles ni restauraciones globales. Deja las modificaciones sin confirmar en tu propio árbol. No instales, reemplaces o descargues aplicaciones ni cambies la configuración de otras sesiones.

## 2. Orquestación MCP

Descubre los nombres reales de herramientas y sus esquemas en esta sesión. Utiliza `agy_health`, `cx_health` y `oc_health` antes de la primera delegación al servicio correspondiente. Revisa autenticación, modelos y trabajos activos. Comprueba el acceso a NotebookLM. Registra en una línea por herramienta qué función, modelo y esfuerzo usaste. No publiques credenciales ni identificadores de cuenta.

Usa la tabla vigente de la skill. Si están disponibles, emplea Antigravity `gemini-4-neon-high` para implementación compleja, Codex `gpt-6.2-sol` con esfuerzo `high` para revisión y `xhigh` para el cierre, y OpenCode `opencode/big-pickle` para casos mecánicos o la opción gratuita apropiada para análisis complejo. Indica modelo y esfuerzo con la sintaxis real de cada herramienta. Si no hay acceso, documenta la causa saneada y usa la alternativa prevista en la skill. No inventes intervenciones ni resultados.

### NotebookLM · Consultas de diseño y verificación

Usa `notebook_query` con los IDs de la skill local. Formula consultas específicas sin adjuntar código privado, novelas, trazas, claves ni rutas personales. Contrasta cada conclusión con la implementación o la documentación oficial vigente. Conserva fuentes verificables y distingue recomendaciones de requisitos normativos. No necesitas modificar, compartir o publicar cuadernos.

- **Software antes de P1, P2 y P4.** «¿Cómo publicar un documento con recursos externos preservando la versión anterior si se interrumpe la escritura en Windows? Compara recursos inmutables y directorios versionados. ¿Qué secuencia de fallos y recuperación debe probarse?».
- **Software antes de P4–P6.** «¿Cómo persistir operaciones por página o imagen con procesos hijos, reanudación tras caída, cancelación y límites de memoria? Define invariantes y condiciones bajo las que un manifiesto local basta».
- **Creación y Edición de EPUBs antes de P7–P8.** «¿Cómo interpretar ruta, consulta, fragmentos con codificación porcentual y URL externas en XHTML, CSS, navegación y notas? ¿Cómo verificar que una reexportación conserva los recursos originales y una adaptación CSS mantiene la cascada?».
- **UX/UI antes de P9 y P12.** «¿Cómo distinguir en una interfaz accesible entre capítulos candidatos y activos, resultados guardados y pendientes, fallos parciales y acciones seguras de reintento o restauración? Propón casos de teclado y mensajes en español».

### Antigravity · Implementación de varios módulos

Usa `agy_delegate` en modo `edit` para una tarea delimitada a la vez. Primer encargo recomendado: E1 en `lnc/motor/export/files.py`, `html_writer.py` y `markdown_writer.py`, una vez que exista la prueba roja. Exige que la versión anterior conserve todas sus ilustraciones al fallar el reemplazo del documento. Excluye `export/tables.py` y las áreas de otras sesiones. Después asigna paquetes independientes de S1/S2, recuperación OCR o recursos EPUB según disponibilidad. Claude resuelve cambios locales pequeños y conserva la integración.

### Codex · Auditoría independiente

Utiliza `cx_delegate` en modo `plan` para evaluar la propuesta de consistencia y revisar las entregas A–E. Pide hallazgos de comportamiento con archivo, línea, escenario mínimo, impacto y test de aceptación. Revisa en especial colisiones entre HTML y Markdown, restauración tras nuevas ediciones, selección activa vacía, fallos antes de confirmar, cancelación de procesos propios, identidad de carpetas, rutas EPUB y migración. Solicita una revisión final del diff completo incluyendo archivos nuevos. Si Codex implementó un área, obtén una revisión independiente de otro agente.

### OpenCode · Casos adversos y métricas

Usa `oc_delegate` en modo `plan` para proponer conjuntos de pruebas y controles negativos. Cuando dispongas de turno exclusivo, encarga en `edit` pruebas sintéticas acotadas en archivos permitidos. Prioriza fallos en E1, cambios de contenido de igual tamaño, resultados inválidos de LanguageTool, OCR interrumpido, ampliador simulado, enlaces codificados y equivalencia del informe incremental. Pide mediciones de operaciones además de tiempos. No permitas alterar producción para satisfacer expectativas incorrectas ni reducir umbrales de calidad. Para pasarelas, utiliza exclusivamente las rutas gratuitas verificadas por la skill.

## 3. Protocolo común de delegación

Adapta esta plantilla a los parámetros reales. Completa todos los campos antes de delegar y comparte solo el contexto necesario.

```text
goal = ID de auditoría, fase y comportamiento observable por corregir o comprobar.
context = Árbol de trabajo confirmado, base, consumidor, contrato existente,
          causa demostrada, prueba que falla y restricciones del proyecto.
target_files = Rutas concretas autorizadas. Identifica si son nuevas o existentes.
acceptance_criteria = Entrada, acción, fallo inyectado, salida esperada,
                      control positivo, control negativo y compatibilidad.
constraints = Sin traducción, sin rutas ocupadas, sin secretos ni datos reales,
              sin Git de escritura, publicaciones, instalaciones, suite o build.
              Motor y utilidades sin Qt. PyMuPDF en el proceso de trabajo.
              Texto de interfaz y comentarios en español. No modificar otro ámbito.
deliverable = Cambios verificables, decisiones, límites, regresiones y riesgos.
mode/model/effort = Valores admitidos según la skill y disponibilidad actual.
timeout_seconds = 1800 para implementación y feedback.
```

- Conserva `job_id` y `task_id`. Usa `*_poll(job_id, wait_seconds=45)` mientras la tarea propia siga en `RUNNING`. Cancela con `*_cancel` únicamente tu tarea desviada y verifica que terminó antes de sustituirla.
- Examina `warnings`, `out_of_scope_files` y `*_diff`. Contrasta el diff real, cambios sin rastrear y estado del árbol correcto. Si OpenCode usó otro worktree autorizado, revisa explícitamente sus cambios antes de incorporarlos. Ante una alerta Git conserva evidencia y no deshagas cambios ajenos.
- Verifica que el revisor ve el diff real. Si no puede ver cambios locales, proporciona el parche pertinente y los archivos nuevos saneados mediante el mecanismo disponible. No compartas archivos privados ajenos al encargo.
- Claude ejecuta las pruebas. Usa `*_feedback` con el mismo `task_id` para correcciones, `failed_checks` con el error saneado, `focus_files` y `keep_unchanged`. Tras tres rondas fallidas replantea el diagnóstico o corrige personalmente. Si un bug propio persiste tras dos intentos, consulta a Codex según la skill.
- Revisa cada objeción por sus méritos y registra por qué se aceptó o descartó. Comprueba que el cambio corrige la causa y conserva el caso correcto. No conviertas una hipótesis del agente en un defecto confirmado.

## 4. Secuencia de ejecución

1. **P0.** Prepara el registro `docs/avance-motores-editoriales.md` en tu árbol cuando esté libre. Documenta qué rutas puedes modificar y qué pruebas detecta el runner. Reproduce las incidencias en temporales. Mientras haya otra escritura, usa únicamente lectura y planificación.
2. **P1–P3.** Protege exportaciones y revisiones, valida fuente y destino de series y evita que una respuesta incompleta se guarde como gramática limpia. Prueba también interrupción con una publicación previa y restauración después de cambios manuales.
3. **P4–P6.** Reutiliza `lnc/sesion/work.py` y el proceso existente. Introduce progreso y recuperación primero en gramática y después en OCR y ampliación. Conserva resultados parciales, distingue error individual de fallo global y valida el peso del EPUB cerrado. No dupliques el mecanismo de traducción ni cambies sus contratos.
4. **P7–P8.** Crea la matriz de resolución EPUB y verifica las rutas disponibles. Preserva bytes intactos y evita modificar selectores o literales ajenos en CSS. Si el editor mantiene ocupados los archivos de EPUB fiel, adelanta P10 o P11 y vuelve a la integración cuando sea viable.
5. **P9–P11.** Diferencia capítulos activos y candidatos y compara el cálculo incremental con el completo. Mide búsquedas y cachés, comprueba estructura PDF y prueba identificadores bibliográficos y fechas. No alteres heurísticas por una sola medición temporal.
6. **P12.** Revisa todas las integraciones, recuperación, ventanas, CLI, artefactos y reversión. Si la traducción ya forma parte de la base, verifica compatibilidad con pruebas simuladas. En caso contrario deja descrita la verificación posterior sin mezclar ambas ramas.

Tras cada entrega A–E solicita revisión independiente y registra las correcciones. Actualiza el estado de las casillas solo con evidencia. Si se agota el contexto, reanuda desde el registro y el diff presente. No reinicies fases ya verificadas.

## 5. Datos, pruebas y recursos del equipo

- Las claves y el presupuesto de la sesión de traducción son exclusivos de esa sesión. No descifres, imprimas, transfieras o utilices credenciales de la aplicación. No hagas llamadas facturables ni pruebas contra servicios reales de traducción, gramática o catálogo. Simula LanguageTool, Google Books, Open Library y RanobeDB.
- Usa datos sintéticos, preferencias temporales y dobles de procesos. Para OCR, EPUBCheck y Real-ESRGAN, prueba integraciones locales ya disponibles con entradas sintéticas controladas. Si el equipo no dispone de una herramienta o GPU compatible, informa qué parte quedó simulada. Evita pruebas de carga simultáneas con otras sesiones.
- Nunca escribas junto a los PDF o EPUB originales. Para regresiones con novelas, usa solo copias locales aisladas según las reglas del proyecto. No envíes contenido de libros, diccionarios personales o datos de usuarios a agentes o cuadernos. Sanea cabeceras, rutas, excepciones y variables locales antes de compartir evidencia.
- Usa medidas funcionales y contadores de trabajo además del reloj. Compara la misma entrada y configuración con y sin el cambio. Separa ejecución inicial y repeticiones. No presentes tiempos del runner completo como tiempos de un algoritmo.

## 6. Pruebas y entrega

Ejecuta los comandos de la sección 6 del plan en PowerShell desde tu árbol, con la ruta absoluta al Python del entorno principal. Usa el runner propio `test_convert.py`. Comprueba códigos de salida, patrones que no seleccionan pruebas, cobertura de archivos nuevos y aislamiento de preferencias. Ejecuta primero una prueba específica, después su grupo y finalmente la selección de motores. Mantén visibles los fallos iniciales y sus repeticiones. Verifica Ruff, `git diff --check`, archivos sin seguimiento y límites del encargo.

Para conversión usa `/probar-novela` y `/regresion-series` cuando correspondan y sea posible hacerlo en copias aisladas. Para cambios de interfaz aplica `/verificar-ventana`. Usa `/build-exe` solo sin otros trabajos de escritura, suite o compilaciones activas y cuando el destino compartido esté libre y protegido frente a sobrescrituras de otra sesión. Ejecuta la suite completa después. Si el entorno impide una prueba, registra el motivo y el procedimiento exacto para completarla sin interferir.

Entrega el informe final en español con:

- Estado de P0–P12 y de los 19 IDs, distinguiendo completado, medido sin cambio, parcial y pendiente.
- Archivos modificados, árbol y rama de trabajo, decisiones importantes y límites de compatibilidad.
- Participación efectiva de los cuatro MCP, tareas revisadas, objeciones resueltas y herramientas no disponibles.
- Pruebas antes y después, mediciones comparables, reproducciones reales frente a simulaciones y riesgos que permanecen.
- Guía de recuperación de trabajos y publicaciones, migraciones y reversión.
- Lista precisa de rutas aplazadas por otras sesiones, si las hay, y comprobaciones de integración pendientes.

Deja todo sin publicar. No marques como resuelto un hallazgo que carezca de prueba o cuyo código siga pendiente de integración.
