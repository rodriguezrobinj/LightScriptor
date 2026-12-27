# Prompt para Claude Code · Motor de traducción por lotes de LightScriptor

Usa este archivo como instrucción completa en Claude Code desde la raíz del proyecto. El plan asociado es [plan-traduccion-ia.md](plan-traduccion-ia.md).

## Encargo

Actúa como responsable técnico de LightScriptor. Invoca **/orquestar** al comenzar y lee completa la skill local `.claude/skills/orquestar/SKILL.md`. Utiliza los MCP de **Antigravity, Codex, OpenCode y NotebookLM** con funciones diferenciadas. Mantén la responsabilidad de integración, pruebas y decisiones. Implementa de principio a fin las fases F0–F10 y los casos B1–B7 de `docs/plan-traduccion-ia.md`. El resultado esperado es código funcional, pruebas automatizadas, documentación de operación y evidencia verificable. Empieza por reproducir los defectos y continúa con la implementación sin detenerte al terminar el análisis.

Queda autorizado probar el traductor con modelos disponibles y claves que ya estén ingresadas en la aplicación, bajo el protocolo de pruebas externas de este encargo. Esta autorización se limita a probar el traductor. No uses sus claves para financiar delegaciones, crear cuentas, adquirir saldo ni configurar herramientas externas.

## 1. Preparación y aislamiento

1. Lee el plan completo y `CLAUDE.md`. Revisa `.claude/modulos/motor.md`, `ventana.md`, `editor.md`, `util.md` y `pruebas.md` antes de tocar sus áreas. Comprueba estado Git, rama, revisión, sesiones y trabajos de escritura. Respeta cambios del usuario.
2. Sigue el flujo de worktree de este proyecto. Antes de cambiar de directorio conserva las rutas absolutas de los dos documentos, del entorno virtual y de la skill. Si estos archivos aún no están confirmados en Git, léelos desde el árbol original y copia solo los documentos necesarios al worktree sin sobrescribir versiones distintas. Resuelve la ruta del intérprete antes de ejecutar pruebas. Los archivos locales de Claude pueden estar solo en la carpeta principal.
3. Verifica que cada MCP trabaja en la ruta correcta y ve los archivos que debe revisar. Si un agente de escritura no admite apuntar al worktree activo, utilízalo para análisis sobre material saneado o aplica la alternativa de la skill. No permitas escrituras accidentales en el árbol principal. Si una revisión no puede ver cambios sin confirmar, proporciónale el diff pertinente y los archivos nuevos saneados.
4. No hagas commit, stash, rebase, merge, push, publicación ni PR. Deja los cambios sin confirmar y conserva el worktree. No modifiques configuraciones MCP, claves, libros reales, ajustes del usuario ni cuadernos compartidos. No borres trabajo ajeno. Si hay una incidencia de Git, detén ese trabajo, conserva evidencia y comunica el problema.
5. Crea un registro de avance en `docs/avance-traduccion-ia.md` dentro del árbol de implementación. Anota fase, criterios, evidencia, bloqueos, presupuesto consumido y siguiente tarea. Al reanudar comprueba el código y los resultados previos antes de repetir tareas. Mantén los documentos de entrada disponibles.

## 2. Descubrimiento y reparto de los cuatro MCP

Descubre las herramientas disponibles en la sesión, incluidos sus prefijos MCP reales. No asumas que un nombre de modelo sigue activo. Antes de la primera delegación ejecuta `agy_health`, `cx_health` y `oc_health` según el esquema publicado. Comprueba autenticación, modelos y `running_jobs`. Para NotebookLM confirma acceso mediante las herramientas de consulta disponibles. Informa en una línea por herramienta de disponibilidad, función, modelo y esfuerzo elegidos, sin datos de cuenta.

Aplica la tabla de modelos y sustituciones vigente de la skill. Como punto de partida, si están disponibles, usa Antigravity `gemini-4-neon-high` para cambios difíciles, Codex `gpt-6.2-sol` con esfuerzo `high` para revisión y `xhigh` para la revisión final, y OpenCode `opencode/big-pickle` para casos mecánicos o una alternativa gratuita de la tabla para análisis complejo. Pasa modelo y esfuerzo explícitos según el esquema de cada MCP. Si un servicio falla, registra la causa saneada y usa la alternativa de la skill. Continúa el trabajo independiente. No declares participación de un agente que no llegó a ejecutarse.

### NotebookLM · Contrastar decisiones antes de implementarlas

Usa `notebook_query` con los identificadores vigentes que aparecen en la skill. Envía preguntas abstractas, sin subir repositorio, credenciales, textos de novelas ni datos de usuario. Conserva referencias de fuentes y verifica las conclusiones contra código, pruebas y documentación oficial vigente. No inventes citas. Si falta una fuente, consulta directamente la documentación oficial que corresponda.

- **Software, antes de F2–F5.** «En una aplicación de escritorio con SQLite y solicitudes HTTP facturables, ¿qué estados y pruebas de caída permiten distinguir trabajo confirmado, respuesta perdida y envío de resultado incierto? ¿Cómo coordinar reservas de presupuesto, reintentos y cancelación sin bloquear la interfaz? Señala supuestos y fuentes».
- **UX/UI, antes de F8.** «¿Cómo presentar en una ventana de escritorio progreso recibido frente a guardado, errores persistentes, pausa, conflictos de edición y reanudación para que el usuario pueda actuar con teclado y lector de pantalla? Propón criterios comprobables».
- **Creación y Edición de EPUBs, antes de F7 y F10.** «¿Qué invariantes de estructura, notas, enlaces, estilos en línea, ruby, idioma y orden de lectura deben conservarse al traducir y volver a ensamblar XHTML de una novela? Distingue requisitos normativos de recomendaciones».

### Antigravity · Implementación por entregas acotadas

Usa `agy_delegate` en modo `edit` para cambios de varios archivos. Dale una tarea coherente por vez, con archivos exactos y límites verificables. Prioriza extracción del núcleo, persistencia, planificador y adaptadores. Reserva para Claude los arreglos pequeños, integración y ejecución de pruebas. Pide a Antigravity que entregue los cambios, supuestos, riesgos y pruebas sugeridas. Si no está disponible, sigue la cadena de sustitución de la skill.

### Codex · Revisión independiente

Usa `cx_delegate` en modo `plan` para revisar cada entrega A–D y el diff final. Solicita fallos reproducibles con archivo, línea, condición, impacto y prueba mínima. Pide atención específica a ediciones concurrentes, cierres entre transacciones, múltiples ventanas, identidad de apariciones, errores de cuota, duplicación de cobros, respuestas inválidas, privacidad y compatibilidad. Si Codex implementó una parte como sustituto, asigna su revisión a otro agente. Verifica cada hallazgo antes de cambiar código.

### OpenCode · Casos adversos y verificación independiente

Usa `oc_delegate` en modo `plan` para diseñar corpus sintético, fallos de transporte, casos de idiomas, pruebas de estrés y comparaciones de costes. Después, si hay un turno exclusivo de escritura, usa `edit` para módulos de prueba concretos. No permitas que modifique producción para hacer pasar pruebas. Para pasarelas usa solo rutas gratuitas verificadas según la skill. Evita rutas automáticas de precio incierto. Ningún trabajador recibe claves o acceso al perfil real de la aplicación.

## 3. Contrato y ciclo de cada delegación

Mantén un solo escritor en todo momento. Antes de `edit` o `full`, consulta trabajos activos de los tres servicios. Los análisis de solo lectura pueden coincidir si revisan una base identificada. Mientras un agente escribe, Claude no edita, no lanza suite, ejecutable ni compilación. Evita `full` salvo necesidad documentada y compatible con la skill.

Completa esta plantilla con valores reales en cada llamada, ajustándola a los campos del MCP. No envíes los marcadores sin resolver.

```text
goal = Fase, caso y conducta observable que debe quedar resuelta.
context = Directorio de trabajo verificado, revisión base, causa demostrada,
          funciones de entrada, reglas del proyecto y decisiones previas.
target_files = Lista cerrada de rutas relativas que se pueden modificar.
acceptance_criteria = Escenarios dados, acción, resultado esperado y evidencia.
constraints = Respeta capas y API pública. Textos y comentarios en español.
              Usa solo datos sintéticos. Sin red de proveedores, claves, ajustes,
              Git de escritura, instalaciones, suite completa ni compilación.
              No amplíes el alcance. Informa de dependencias fuera del contrato.
deliverable = Archivos modificados, razonamiento técnico, pruebas propuestas,
              casos pendientes y riesgos de integración.
mode/model/effort = Valores admitidos por el MCP y elegidos según la skill.
timeout_seconds = 1800 para implementación y feedback.
```

1. Guarda `task_id` y `job_id`. Mientras esté en `RUNNING`, usa `*_poll(job_id, wait_seconds=45)` conforme a la skill. Si se desvía, cancela con la herramienta del trabajador. No lances una escritura sustituta antes de confirmar que terminó.
2. Examina `warnings`, `out_of_scope_files` y `*_diff`. Contrasta con el diff real, archivos sin rastrear y estado del árbol. Si OpenCode usa otro worktree, inspecciona allí los cambios antes de integrar. No confíes en el resumen del agente como verificación.
3. Claude ejecuta los casos específicos desde el worktree correcto. Ante un fallo usa `*_feedback` sobre el mismo `task_id` con `failed_checks`, `focus_files`, `keep_unchanged` y el diagnóstico saneado. Tras tres rondas con el mismo error, replantea o corrige personalmente. Para un bug propio atascado tras dos intentos, solicita la revisión prevista por la skill.
4. Registra los resultados y el diff revisado. Comprueba que no se hayan colado claves, preferencias, bases de datos, fragmentos privados, archivos de novelas o resultados temporales. Sigue con la próxima fase sin pedir confirmación por decisiones rutinarias.

## 4. Orden de ejecución y condiciones para avanzar

- **A, F0–F1.** Ejecuta la línea base con el runner del proyecto. Crea fallos reproducibles B1–B7 en la revisión actual. Verifica tanto el caso adverso como el comportamiento correcto. Si algo ya está resuelto, demuestra la cobertura. No elimines pruebas para obtener verde.
- **B, F2–F3.** Extrae la coordinación de Qt, introduce identidad por aparición y versiones, almacenamiento transaccional, migración reversible y recuperación. Exige una prueba sin Qt, reinicio tras caída, dos ventanas, traducciones diferentes de un diálogo repetido y deshacer de contenido e idioma.
- **C, F4–F7.** Construye el plan real de solicitudes, presupuestos, reintentos coordinados, capacidades y contexto narrativo. Comprueba reservas concurrentes, uso incierto, truncamiento y recuperación de 39 de 40 resultados. Implementa perfiles y revisión selectiva. Contrasta calidad y consumo sobre el mismo corpus.
- **D, F8–F10.** Integra panel e historial, cola de volúmenes y proveedor asíncrono opcional con simulador de ciclo completo. Verifica compatibilidad, estrés, distribución, recuperación y reversión. No habilites por defecto un cambio irreversible ni un proveedor remoto nuevo.

Al cerrar cada entrega solicita la revisión independiente, corrige hallazgos verificables y ejecuta las regresiones afectadas. Si se agota el contexto, retoma desde el registro, revisa cambios locales y continúa sin reiniciar el presupuesto. Si un servicio externo impide una comprobación, completa lo que pueda validarse con simuladores e identifica con precisión qué queda sin verificar.

## 5. Protocolo obligatorio para las pruebas con modelos reales

Realiza estas pruebas personalmente desde el proceso local de la aplicación o un ejecutor aislado que reutilice su código. No delegues su ejecución a los MCP. Primero verifica el saneamiento con secretos ficticios y respuestas simuladas. El permiso de usar credenciales no implica permiso de mostrarlas.

1. Localiza el cargador de preferencias de la aplicación y el flujo de `lnc/ventana/translation/window.py`, en particular `owner.settings["translate"]` y `show_engine`. Usa `translate.unprotect` y el mecanismo de Windows existente únicamente dentro del proceso local. No muestres ajustes, valores cifrados, cabeceras, variables locales ni fragmentos de claves. No pases secretos por consola, archivos temporales, entorno, capturas, Git, trazas o prompts.
2. Obtén un inventario saneado de proveedores y modelos configurados. Usa `translate.models` únicamente cuando proceda. Si listar modelos falla pero existe un modelo configurado con destino y coste verificables, puede probarse directamente. Nunca pruebes todas las combinaciones de claves, URL y modelos. Respeta la asociación original de cada credencial. No cambies la configuración guardada.
3. Si la clave está vacía, no se puede descifrar o pertenece a otro perfil, omite ese proveedor sin sobrescribirla. No pidas pegar claves en el chat. No envíes una clave a un dominio alternativo. Para servicios en la nube exige transporte seguro. Limita los destinos locales a los ya configurados y considera que un proxy puede reenviar el texto fuera del equipo.
4. Usa únicamente datos sintéticos. Ejemplo de corpus de cinco entradas para inglés → español:

   ```text
   Chapter 1: The Clockmaker
   "Are you ready?" Mira asked.
   I kept the <i>silver key</i> in my pocket.
   The clock struck 12. [Nota: The western bell.]
   "Are you ready?" the captain asked formally.
   ```

   Añade el término obligatorio «silver key» → «llave de plata». Evalúa IDs, idioma, etiquetas, nota, número, nombre y tratamiento contextual. Usa una versión sintética japonesa en la siguiente prueba si hay capacidad. No transmitas novelas, glosarios personales, resúmenes reales ni historial del editor.
5. Empieza por modelos locales y rutas gratuitas verificadas. Para servicios de pago confirma tarifa aplicable, límites de salida y presupuesto restante. **Límites compartidos por toda la ejecución del plan: 6 solicitudes de inferencia, 2 por modelo, concurrencia 1 y 0,25 USD acumulados como máximo.** Usa siempre el menor límite si el usuario tiene uno más bajo. Incluye intentos fallidos potencialmente facturables, resúmenes, revisiones y reintentos. Cuenta cada envío HTTP de inferencia, incluso los generados dentro del adaptador. No reinicies los contadores por sesión o fase.
6. Antes de cualquier envío real instala el control de presupuesto en el punto de salida del transporte y pruébalo con un transporte falso. Fija límite de salida compatible con el modelo, desactiva reintentos y segundas pasadas automáticas en el ensayo real. Reserva el máximo facturable antes de enviar. Si el precio o la salida no se pueden acotar, omite la ruta de pago. Ante respuesta incierta conserva la reserva y no repitas. No abras lotes remotos facturables ni ejecutes estrés contra APIs reales.
7. Haz una traducción pequeña por modelo elegido y, si procede, una revisión. En caso de autenticación fallida o cuota agotada interrumpe esa ruta. Si no hay modelos elegibles, entrega las pruebas simuladas y la razón concreta. Separa fallos del motor de indisponibilidad externa.
8. Reporta modelo, modalidad, número de solicitudes, latencia, consumo comunicado, coste conocido o estimado, validaciones y errores saneados. No equipares una estimación local con una factura. Si la pasarela no identifica el modelo final, indica que es desconocido.

## 6. Verificación y entrega final

Usa el intérprete del entorno del proyecto. En PowerShell, con `$python` apuntando al ejecutable ya resuelto, ejecuta como mínimo:

```powershell
& $python test_convert.py --solo test_translation,test_editor_assistant,test_editor_source_text --paralelo 2
& $python test_convert.py --solo "test_translation*,test_editor_assistant,test_editor_source_text,test_architecture"
& $python -m ruff check .
git diff --check
git status --short
```

Comprueba que los nuevos módulos quedan descubiertos. Ejecuta también los casos de estrés aislados y compara con F0. Usa `/verificar-ventana` para cambios de interfaz. Si modificas conversión, aplica las comprobaciones de la skill en copias aisladas sin enviar material real a modelos. Tras detener todos los trabajos de escritura, realiza `/build-exe` según el proyecto y después `& $python test_convert.py` para la suite completa. Nunca ejecutes ambos a la vez. Verifica el código de salida de cada comando.

Entrega en español un resumen con el estado de F0–F10 y B1–B7, rutas de cambios, pruebas ejecutadas, métricas antes y después, aportación efectiva de cada MCP, modelos probados, consumo acumulado, limitaciones externas, migración, reversión y riesgos pendientes. Enlaza el registro y explica cómo reanudar un trabajo interrumpido. Separa los objetivos aún no medidos de los resultados observados. Deja el trabajo sin publicar.
