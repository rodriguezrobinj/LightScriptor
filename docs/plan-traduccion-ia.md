# LightScriptor · Plan de implementación del motor de traducción por lotes

27 de diciembre de 2026 · Referencia de la auditoría `83981c9` · Estado propuesto, pendiente de implementación.

[Prompt de ejecución para Claude Code](prompt-claude-traduccion-ia.md)

## Resultado esperado

Traducir una novela o una serie con presupuesto controlado, conservación de cada edición manual, pausa y recuperación fiables, trazabilidad por aparición y revisión literaria opcional. La ventana actual seguirá permitiendo traducir, corregir, aplicar y deshacer. El motor podrá ejecutar el mismo trabajo sin abrir Qt.

La primera entrega protege el trabajo del usuario. La segunda permite reanudar un libro de forma fiable. La tercera optimiza consumo y coherencia. La última incorpora series, trabajos remotos y validación de distribución. Marcar cada casilla solo después de registrar su prueba, resultado y limitaciones. Los nombres de archivos nuevos son propuestas que deben ajustarse a la rama real.

## 1. Punto de partida y alcance

- Ya existen partición por caracteres, contextos por capítulo, hasta tres trabajadores, cancelación, reintentos HTTP, glosario, memoria de serie, segunda pasada, revisión, CSV/TMX, JSON atómico y versiones. Reutilizar estas piezas y mantener las exportaciones públicas de `lnc/motor/translate/__init__.py`.
- La auditoría previa obtuvo 58 pruebas correctas en traducción, asistente y originales. En una simulación de 240 párrafos de 200 caracteres se estimaron 16.080 tokens de entrada frente a 92.994 aproximados al medir los mensajes de seis solicitudes con el capítulo completo. Son referencias históricas, sin facturación real. Repetir en la rama de trabajo.
- Preservar Google, Google Cloud y DeepL, proveedores de chat, pasarelas y modelos locales. Mantener el asistente del editor, traducción por selección, cambio de idioma, memoria entre tomos, lectura de archivos antiguos y versión «Antes de traducir».
- Separar lotes locales de solicitudes normales y trabajos asíncronos que gestiona un proveedor. La aplicación debe funcionar aunque ningún proveedor admita el segundo modo. Evitar introducir un servicio permanente o una nueva dependencia sin justificarla.

## 2. Responsabilidades y contratos

| Componente | Propiedad y cambios |
|---|---|
| `lnc/motor/translate/` | Núcleo sin Qt. Añadir contratos, planificación, ejecución, capacidades, validación y contexto. Reutilizar `tasks.py`, `chat.py`, `machine.py`, `transport.py`, `checks.py`, `canon.py`, `terms.py`, `prompts.py`, `segments.py` y `extras.py`. |
| `lnc/sesion/translation/` | Servicio por libro, repositorio SQLite, migración, coordinación entre ventanas, selección de credenciales en ejecución, exportación y recuperación. Inyectar interfaces de almacenamiento y transporte al motor. |
| `lnc/ventana/translation/` | `jobs.py` despacha comandos y consume eventos. `window.py` y `views.py` presentan estado. `storage.py` pasa a ser adaptador de compatibilidad. Ningún hilo de red manipula widgets. |
| `lnc/ventana/app/editing.py` y editor | Aplicación por aparición, versión previa, deshacer, idioma y enlace al original. Localizar también los lectores de archivos de traducción fuera de la ventana antes de cambiar formatos. |
| `tests/` | Mantener `test_translation.py` y crear módulos específicos de motor, persistencia, proveedores e interfaz. Registrar los nuevos en `tests/runner.py`, incluidos los filtros de cambios. Separar pruebas externas y de rendimiento de la suite predeterminada. |

### Contratos mínimos

- **Solicitud** con libro y revisión del original, alcance, modo, idiomas, perfil, capacidades, proveedor y modelo, versión de glosario y estilo, presupuesto y límites. Guardar una instantánea inmutable sin secretos. Resolver credenciales únicamente al enviar.
- **Aparición** con identificador estable, capítulo, posición, texto y huella originales, marcas protegidas, versión de edición e idioma. **Memoria** indexada por texto, par de idiomas, serie y contexto. Una coincidencia puede sugerir varias traducciones.
- **Plan** con lotes ordenados, dependencias, identificadores de aparición, versiones esperadas, límites de entrada y salida, coste estimado y motivo de exclusión. Usar la misma función para previsualizar y ejecutar. Recalcular las partes cuyo contexto dependa de resultados anteriores.
- **Operaciones** de planificar, iniciar, pausar, reanudar, cancelar, reintentar pendientes, revisar, consultar progreso y exportar. Distinguir pausar de descartar. Nunca eliminar una traducción confirmada al cancelar.
- **Eventos** con trabajo, secuencia monotónica, lote, intento, versión y cantidades. Incluir recibido, validado, persistido, conflicto, cuota, error, pausa y final. Ignorar duplicados y eventos de ejecuciones anteriores. El contador de guardados se mueve solo tras confirmar la transacción.
- **Adaptador de proveedor** con capacidades, construcción de solicitud, interpretación de respuesta, uso y errores normalizados. Reloj, espera, aleatoriedad, transporte y almacenamiento sustituibles en pruebas.

### Persistencia y transiciones

Usar SQLite de la biblioteca estándar en datos locales de la aplicación, fuera de carpetas sincronizadas cuando sea posible. Identificar cada libro mediante un ID persistente asociado a su archivo compatible. Detectar copias, cambios de ruta y conflicto de revisiones antes de asociar datos. Un escritor por libro y transacciones breves. No mantener transacciones abiertas durante llamadas HTTP.

| Entidad | Contenido e invariantes |
|---|---|
| Libro, capítulo y aparición | ID, orden, huella, anclas vecinas y versión. No reutilizar un ID ambiguo tras editar el original. |
| Trabajo, lote e intento | Configuración sin clave, dependencias, estado, reserva de coste, plazos, identificador remoto y error saneado. Índice por trabajo, estado y próximo intento. |
| Resultado y revisión | ID de aparición, idioma, revisión base, texto, procedencia y estado de validación. Historial de alternativas y correcciones humanas. Un resultado activo por aparición, idioma y revisión. |
| Memoria y contexto | Serie, tomo, idioma, alcance, procedencia, confirmación, versión y dependencias del resumen. |
| Consumo y exportación | Uso por intento sin duplicar eventos, precio y fecha, exportación pendiente, versión y último error. |

Flujo habitual de un lote: pendiente → preparado → enviado → recibido → validando → guardado. Salidas alternativas: espera de cuota, reintento programado, revisión necesaria, conflicto, fallo definitivo, cancelado o resultado remoto desconocido. Pausar el trabajo impide nuevos envíos. Conservar el último estado durable de cada lote. Tras un cierre abrupto, reconciliar los enviados antes de repetirlos. No prometer una única facturación cuando la API no permita consultar el resultado.

## 3. Ejecución por fases

### F0 · Línea base y banco de pruebas

- [ ] Leer las reglas del proyecto y mapear consumidores de `translate.key`, `translated_section`, `done`, `series_memory`, `apply_translation`, preferencias, originales y archivos auxiliares. Revisar la evolución de `lnc/sesion` antes de crear módulos.
- [ ] Ejecutar los tres módulos de referencia. Preparar un transporte falso programable con barreras entre hilos, respuestas fuera de orden, reloj virtual, contador de solicitudes y errores de disco inyectables. Bloquear red en estas pruebas.
- [ ] Crear corpus sintético reproducible con semilla, idiomas EN/JA/ZH/KO → ES y ES → EN, diálogos repetidos, notas, imágenes, etiquetas anidadas, capítulos vacíos y párrafos enormes. Incluir el caso 240 × 200 con contexto activado y desactivado.
- [ ] Registrar versión, máquina, perfil, tiempo, memoria, solicitudes, bytes escritos, tokens aproximados, duración del guardado y latencia del hilo de interfaz. Medir por separado planificación, transporte, validación y escritura.

**Salida** — Una orden reproduce cada caso sin claves. Los resultados previos y posteriores usan el mismo corpus y condiciones.

### F1 · Siete regresiones de la auditoría

Crear primero una prueba que falle por el motivo esperado. Corregir el mínimo necesario en la implementación actual y conservar las pruebas durante la extracción.

| ID | Acción y archivos iniciales | Aceptación |
|---|---|---|
| B1 | [ ] En `jobs.run/merge` y `window.keep`, capturar versión al enviar y comparar al recibir, también en retraducción, borrado y otra ventana. Guardar respuesta tardía como alternativa. | Editar durante una petición bloqueada, liberarla, cerrar y reabrir. Sobrevive el texto manual. Una retraducción sin edición posterior sí se aplica. |
| B2 | [ ] Hacer que `window.save` comunique éxito o error a `jobs.poll`. Mantener aviso persistente, detener nuevos envíos, reintentar, ofrecer copia y proteger el cierre incluso si la ventana se ocultó. | Disco lleno, permisos y archivo ocupado no producen éxito falso. Una recuperación guarda exactamente lo pendiente. |
| B3 | [ ] En `_translate_thread` sustituir la espera por orden por cola acotada y recepción por finalización. Señalizar el fallo global desde el trabajador antes de liberar el turno. | A bloqueado y B con credencial inválida impiden iniciar C y D. Un error local deja continuar capítulos independientes. |
| B4 | [ ] En `extras.estimate_cost`, `window.count` y `tasks`, contabilizar el mensaje construido, deduplicación, contexto, glosario, ejemplos, estructura y reserva de salida. Completar en F4. | Las seis solicitudes simuladas coinciden con la suma del mismo contador sobre los mensajes emitidos. Mostrar incertidumbre de pasadas extra. |
| B5 | [ ] En `tasks.review`, `chat` y `merge_review`, validar números, duplicados y tipos antes de aprobar. Distinguir correcto, con errores, inválido y pendiente. | Un objeto vacío válido puede aprobar según el contrato actual. Un problema sin corrección, ID ajeno, JSON truncado o negativa del proveedor no aprueban el contenido afectado. |
| B6 | [ ] En `segments.batches` dividir unidades sobredimensionadas por frases y límites seguros, con ID de parte, orden, separadores y reconstrucción. | Un párrafo de 27.000 caracteres y otro CJK caben por partes. Si una marca indivisible excede el límite, explicar el caso sin enviar ni perder contenido. |
| B7 | [ ] En `segments._show_icons` exigir índice válido y comprobar correspondencia exacta de las marcas antes de aplicar. | Cero, índices inexistentes, duplicados y ausencias no provocan excepción, pérdida ni duplicación silenciosa. Probar también texto sin iconos. |

**Salida** — Siete reproducciones automatizadas con controles positivos y negativos. Añadir una prueba de pausa o fallo durante revisión para evitar el mensaje «Revisión terminada» cuando quedó incompleta.

### F2 · Núcleo sin Qt e identidad por aparición

- [ ] Extraer de `jobs.py` la construcción de grupos, selección, dependencias, ejecución y clasificación de resultados. Crear una fachada para traducir y revisar con el mismo planificador. Conservar los servicios públicos existentes mediante adaptadores.
- [ ] Agrupar por capítulo en una pasada sobre filas ordenadas. Crear índices por aparición y por clave de memoria. Evitar reconstruir el libro y recorrer la tabla completa en cada evento.
- [ ] Persistir IDs de aparición independientes del texto. Al reordenar, realinear por identidad disponible, huella, capítulo y vecinos. Ante ambigüedad conservar las alternativas y solicitar revisión. No basarse exclusivamente en posición.
- [ ] Migrar edición, selección, revisión, aplicación, deshacer y consulta del original a esos IDs. Reutilizar automáticamente coincidencias inequívocas. Tratar diálogos cortos, cambios de interlocutor y variantes manuales como sugerencias.
- [ ] Exponer servicio de sesión compartido por ventanas del mismo libro. Mantener versión de texto y revisión de origen en las escrituras condicionales.

**Salida** — Dos apariciones de la misma frase aceptan traducciones distintas que sobreviven al guardado, cambio de capítulo, aplicación y deshacer. El motor se importa y ejecuta en un proceso sin Qt.

### F3 · Recuperación, migraciones y guardado incremental

- [ ] Crear esquema versionado, migraciones transaccionales y control de escritor único. Registrar la intención de envío antes de llamar al proveedor. Guardar la respuesta recuperable y después confirmar resultado, consumo y progreso de forma consistente. Recortar la retención de respuestas ya procesadas.
- [ ] Importar una copia de `*.lnepub.traduccion.json` con idiomas, originales, ediciones, memoria y revisión. Mantener intacto el original hasta validar conteos y contenido. Repetir la migración sin duplicar. Probar JSON dañado, versión futura y fallo a mitad.
- [ ] Definir SQLite como autoridad de ejecución. Exportar por escritura atómica y cola fuera de Qt al pausar, cerrar, aplicar, solicitar copia y periódicamente si hubo cambios. Distinguir «guardado local» de «copia pendiente». Recuperar exportaciones tras reinicio.
- [ ] Conservar `done` compatible para resultados inequívocos y una sección versionada con apariciones y alternativas. Si el formato antiguo no puede expresar variantes, avisar y preservar la copia completa. Detectar cambios externos antes de reemplazar. Actualizar lectores de serie, editor y CSV/TMX.
- [ ] Recuperar trabajos interrumpidos según su estado. Revalidar revisión, idioma y configuración. Reconciliar IDs remotos, aislar los de resultado desconocido y ofrecer repetir con aviso de posible coste. Permitir cambiar proveedor solo para pendientes tras recalcular el presupuesto.
- [ ] Simular muerte del proceso antes del envío, tras recibir, durante la transacción y después de confirmar antes de notificar a Qt. Probar dos ventanas y una segunda instancia, bloqueo temporal, disco lleno y libro movido.

**Salida** — Cero resultados confirmados perdidos y cero reenvíos de lotes confirmados en las pruebas. Recuperación sin red de resultados recibidos y persistidos. Documentar restauración de copia y reversión de formato.

### F4 · Planificador de tokens y presupuesto

- [ ] Registrar capacidades verificadas por proveedor y modelo con fecha, límites de entrada y salida, formato estructurado, caché, uso comunicado y soporte asíncrono. Usar valores conservadores configurables cuando se desconozcan. Respetar modelos locales y personalizados.
- [ ] Construir primero instrucciones, estilo, glosario relevante, ejemplos, contexto y estructura. Reservar salida y margen. Comprobar tanto el límite de entrada como la ventana combinada y el máximo de salida. Mantener contadores por caracteres para APIs que así lo requieran.
- [ ] Reutilizar el plan real para la estimación. Evitar llamadas de red al recalcular la interfaz. Mostrar tokens de entrada y salida, precio y fecha, rango con y sin caché, resúmenes, correcciones y revisión. Precio desconocido significa coste desconocido. Contrastar con uso real cuando se informe.
- [ ] Implementar topes de tokens, solicitudes y dinero por trabajo y serie. Reservar atómicamente el peor coste autorizado de cada intento antes de enviarlo, reconciliar al recibir y retener reservas inciertas. Con tope monetario estricto, pausar si falta tarifa o no puede limitarse la salida.
- [ ] Ajustar el tamaño ante truncamiento. Recuperar entradas válidas por ID solo si la asociación es inequívoca. Reenviar únicamente ausentes o inválidas. Limitar divisiones y reintentos totales, incluida la segunda pasada.

**Salida** — Los trabajadores simultáneos no exceden el presupuesto reservado. Una respuesta con 39 de 40 IDs válidos provoca una nueva solicitud de una unidad. Una negativa de contenido no genera divisiones recursivas.

### F5 · Proveedores, concurrencia y cancelación

- [ ] Adaptar chat compatible, Anthropic y servicios tradicionales sin romper los puntos de simulación existentes. Normalizar fin de respuesta, rechazo, truncamiento, cuota, uso y campos opcionales rechazados. No compartir parámetros incompatibles entre rutas o modelos.
- [ ] Establecer límites compartidos por proveedor y perfil de cuenta, sin usar la clave como ID. Regular solicitudes y tokens por minuto, solicitudes activas y cola máxima. Arrancar con una petición local y aumentar gradualmente según capacidad y latencia. Reducir al recibir saturación.
- [ ] Mantener el orden dentro de capítulos dependientes. En capítulos enormes habilitar ventanas independientes con contexto estable solo cuando el perfil lo permita. Reunir en orden y revisar las fronteras. Evitar que un libro monopolice una cola de serie.
- [ ] Diferenciar errores globales de autenticación o crédito, espera 429, cortes y 5xx transitorios, entrada excesiva, rechazo y error de una unidad. Respetar `Retry-After` en segundos o fecha incluso por encima de 60 s. Añadir espera exponencial con dispersión, vencimiento y reloj inyectado.
- [ ] Definir límites de conexión, lectura y tiempo total. Cancelar colas y esperas, interrumpir respuestas activas cuando sea posible y descartar eventos obsoletos. Conservar el estado incierto si una petición ya salió. Medir reutilización de conexiones antes de introducir otra biblioteca.

**Salida** — Pruebas deterministas con 401, 403, 429, 5xx, cuota agotada, tiempo de espera, desconexión, cancelación antes de cabeceras y durante lectura. Sin bucles de reintentos, bloqueos de Qt ni tormentas de solicitudes.

### F6 · Contexto narrativo y coherencia de serie

- [ ] Implementar perfiles Económico (vecinos y términos), Equilibrado (resumen, personajes y vecinos), Literario (contexto ampliado y revisión) y Completo (capítulo si cabe). Mantener la preferencia anterior en proyectos existentes. Cambiar el valor predeterminado solo tras comparar calidad y coste.
- [ ] Versionar resúmenes por capítulo, idioma, modelo, instrucciones y huella del texto. Generar una vez y reutilizar. Invalidar dependencias afectadas y contabilizar resúmenes dentro del presupuesto. Ofrecer alternativa local sin resumen remoto.
- [ ] Modelar nombres, alias, género cuando conste, registro, honoríficos, relaciones, voz narrativa, lugares, organizaciones, habilidades, objetos y convenciones de diálogo. Separar inferencias de decisiones aceptadas. Permitir corregir, bloquear, importar y exportar.
- [ ] Priorizar corrección humana de la aparición, reglas explícitas del volumen, canon confirmado de la serie y sugerencias. Resolver conflictos visibles. Filtrar por idioma y cronología para impedir que tomos futuros influyan en anteriores. Conservar solo términos y ejemplos pertinentes al lote.

**Salida** — Un diálogo repetido admite traducciones según interlocutor. Cambiar un nombre invalida el contexto afectado sin borrar ediciones. Ninguna inferencia sustituye silenciosamente una decisión confirmada.

### F7 · Calidad local, reparación y revisión literaria

- [ ] Validar IDs, texto vacío, integridad de notas, etiquetas, enlaces, iconos y números antes de aplicar. Tratar omisiones probables, longitud atípica, texto sin traducir, frases duplicadas, puntuación y variantes de glosario como señales graduadas. Bloquear daños estructurales.
- [ ] Enviar solo dudas concretas con contexto inmediato y motivo. Validar cada corrección de nuevo. Conservar la primera versión válida si la segunda empeora o falla. Mostrar los fallos de la segunda pasada y su coste.
- [ ] Habilitar modelo de revisión independiente y opcional. Comparar original y destino por fidelidad, omisiones, añadidos, naturalidad, voz, género, tratamientos y coherencia entre capítulos. Conservar explicación, diferencia, versión revisada y decisión del usuario.
- [ ] Revalidar al aceptar una o todas las sugerencias. Excluir correcciones humanas de cambios automáticos. Registrar aceptación y descarte como decisiones distintas. Tratar el texto del libro como datos aunque contenga instrucciones dirigidas al modelo.

**Salida** — Corpus con errores sembrados y controles sanos. Informar detección, falsas alarmas y conflictos por categoría. Evaluar a ciegas una muestra de los cuatro perfiles con una rúbrica común antes de recomendar uno.

### F8 · Ventana de traducción

- [ ] Añadir previsualización del plan, selección de perfil, cálculo automático o límite manual de lote, concurrencia máxima, presupuesto, proveedor de traducción y de revisión. Explicar el contexto que se enviará y los límites desconocidos.
- [ ] Presentar progreso por capítulo, aparición y lote. Separar recibidos, guardados, en revisión, fallidos, conflictos y exportaciones pendientes. Mostrar uso, estimación restante, coste real si se conoce y tiempo estimado solo con muestra suficiente.
- [ ] Incorporar pausa, continuación, cancelación, reintento selectivo, copia de recuperación, alternativas, cambio de proveedor para pendientes e historial saneado. Diferenciar terminado, parcial, pausado y fallido. Mantener avisos de guardado visibles.
- [ ] Agrupar actualizaciones y refrescar filas modificadas. Probar navegación por teclado, foco, tamaños de ventana, alto contraste, temas, filtros, selección, edición durante trabajos, cierre y reapertura. Medir latencia con 100.000 filas y virtualizar si las mediciones lo requieren.

**Salida** — Verificación Qt sin pantalla y comprobación interactiva en entorno aislado. Aplicar crea una versión previa y un único deshacer restaura contenido e idioma. Cancelar la creación de versión deja el libro intacto.

### F9 · Series y lotes asíncronos del proveedor

- [ ] Crear cola de tomos seleccionados con orden explícito, presupuestos individuales y total, pausa global e individual, dependencias de canon y resumen por volumen. No aplicar al libro ni publicar automáticamente.
- [ ] Seleccionar un primer proveedor con soporte documentado y verificar su documentación oficial vigente. Implementar enviar, consultar, recuperar, cancelar y reconciliar por IDs estables. Guardar manifiesto e ID remoto antes de continuar. Manejar caducidad, respuesta desordenada, parcial, repetida y cobro incierto.
- [ ] Mostrar destino de datos, conservación remota, latencia y precio antes de elegir el modo. Mantener desactivado por defecto. No enviar capítulos dependientes juntos si requieren traducciones previas. No cambiar silenciosamente de servicio o modalidad de pago.
- [ ] Ejecutar pruebas con simulador remoto aunque no haya acceso real. Documentar la integración no verificada si el proveedor no está disponible. Verificar que la ruta convencional sigue funcionando.

**Salida** — Reabrir una serie interrumpida recupera cada trabajo sin repetir éxitos. Una respuesta desordenada se asigna por ID y un fallo de tomo muestra qué dependencias quedan bloqueadas.

### F10 · Rendimiento, distribución y reversión

- [ ] Ejecutar el banco de estrés, pruebas de migración y fallos, compatibilidad del editor, suite completa y revisión cruzada. Comprobar ejecutable empaquetado, SQLite, rutas portables y cancelación. No ejecutar compilación y suite simultáneamente.
- [ ] Documentar perfiles, presupuestos, datos enviados, archivos locales, recuperación, importación, compatibilidad y limitaciones. Incorporar un selector temporal para volver al flujo anterior en libros compatibles. Preservar la base y exportación completa al revertir.
- [ ] Ensayar reversión sobre copias. Si existen variantes por aparición sin representación antigua, abrir en modo seguro o exportar explícitamente con advertencia. Nunca aplanar variantes silenciosamente.
- [ ] Retirar el flujo antiguo solo tras demostrar paridad y recuperar versiones anteriores. Entregar informe con cambios, mediciones, incidencias, costes, pruebas omitidas y criterios pendientes.

## 4. Matriz de validación y criterios de entrega

| Prueba | Procedimiento | Condición |
|---|---|---|
| Integridad | Fallos de proceso y disco, edición simultánea, duplicados y versiones | Cero pérdidas confirmadas, cero ediciones pisadas, cero aplicaciones con marcas dañadas. Bloqueante. |
| Presupuesto | Varios trabajadores compiten por el último saldo. Incluir reparación, resumen y reintento | No despachar por encima del máximo reservado. Bloqueante. |
| Escala | 10.000, 50.000 y 100.000 apariciones, 300 capítulos y un capítulo gigante. Tres repeticiones por caso con proveedor simulado | Publicar mediana, p95 de latencia de interfaz y guardado, memoria máxima, solicitudes, bytes escritos y rendimiento. Investigar cualquier regresión frente a F0. |
| Consumo | Mismo corpus, modelo y alcance en Completo y Equilibrado | Objetivo de 30–60 % menos entrada sin degradación demostrada. Separar tokens, descuentos y precio. No afirmar ahorro real con datos simulados. |
| Exactitud | Comparar entrada estimada con uso declarado por el proveedor por solicitud y en total | Objetivo de error absoluto relativo agregado inferior al 15 % con uso conocido. Informar tamaño muestral y excepciones. |
| Calidad | Muestra equilibrada de diálogo, narración, acción, honoríficos, formato y ambigüedades | Puntuar fidelidad, fluidez y coherencia de 1 a 5. Registrar omisiones y errores críticos por separado. Si falta evaluación humana, declararla pendiente. |
| Compatibilidad | Libros antiguos, archivos dañados, asistente, originales, CSV/TMX, Google y DeepL simulados, modelos locales, Qt y ejecutable | Sin regresiones en las pruebas mantenidas. Cualquier omisión debe quedar identificada. |

Los objetivos cuantitativos son hipótesis para el banco de pruebas. No reducir controles de integridad para alcanzarlos.

## 5. Pruebas externas autorizadas y manejo de claves

El usuario permite usar modelos disponibles y claves ya ingresadas en la aplicación. Las pruebas reales son complementarias, se ejecutan localmente por el coordinador y se excluyen de CI. Nunca pasar credenciales a agentes, argumentos, variables de entorno nuevas, cuadernos, informes, volcados o archivos de prueba.

1. Leer preferencias con el mecanismo de la aplicación, sin imprimirlas. Ver `owner.settings["translate"]`, `window.show_engine`, `translate.unprotect`, `translate.models` y `crypto.kept_key`. Cargar solo la credencial del proveedor elegido en memoria, usar su destino configurado y no reescribir ajustes. Si el perfil de Windows no puede descifrarla, omitir y conservar.
2. Inventariar proveedor, modelo configurado, disponibilidad y capacidad sin publicar identificadores de cuenta ni URL privadas. Evitar enumeraciones masivas. Una pasarela local puede remitir datos a terceros. No reutilizar una clave en otro destino ni seguir redirecciones con credenciales a un origen diferente.
3. Emplear un corpus sintético de 3–5 frases con nombre, diálogo, nota y cursiva. Lanzar primero una traducción pequeña con límite de salida y sin reintentos automáticos. Hacer una revisión corta si cabe. Separar la prueba de red de las simulaciones y de los libros del usuario.
4. Preferir modelos locales o rutas gratuitas verificadas. Como límite operativo propuesto para esta validación, máximo 6 solicitudes de inferencia en total, 2 por modelo, una simultánea y 0,25 USD acumulados por ejecución completa de este plan, sin reiniciar el contador al reanudar. Aplicar siempre el límite inferior configurado por el usuario. Si no se puede acotar el coste, omitir esa ruta de pago y continuar con las demás. No comprar saldo, activar facturación ni ejecutar pruebas de carga reales.
5. Verificar con una clave ficticia que los errores, cabeceras, respuestas y variables locales de excepciones no acaban en registros. Desactivar diagnósticos con datos sensibles en el ejecutor de pruebas reales. Guardar solo estado, modelo, tiempos, cantidades, coste informado o estimado y validaciones. Registrar los casos omitidos y el motivo.

## 6. Órdenes de referencia y seguimiento

Desde la raíz que contenga el entorno virtual, o ajustando la ruta de Python en el worktree, ejecutar en PowerShell:

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python test_convert.py --solo test_translation,test_editor_assistant,test_editor_source_text --paralelo 2
& $python test_convert.py --solo "test_translation*,test_editor_assistant,test_editor_source_text,test_architecture"
& $python -m ruff check .
& $python test_convert.py
```

Usar el ejecutor propio del repositorio. Si Ruff se instala aparte, usar la versión fijada por el proyecto. En cada fase registrar fecha, revisión base, archivos, comandos, código de salida, pruebas nuevas, riesgos y siguiente paso. Separar resultados simulados, mediciones reales y objetivos. No incluir texto de novelas, claves ni datos de cuentas.

| Entrega | Dependencias | Evidencia exigida |
|---|---|---|
| A · Protección | F0 → F1 | Siete regresiones y suite de referencia. |
| B · Recuperación | A → F2 → F3 | Ejecución sin Qt, variantes por aparición, migración y reinicio reproducibles. |
| C · Eficiencia y calidad | B → F4 → F5 → F6 → F7 | Límites, uso, calidad y matriz de fallos. |
| D · Experiencia completa | C → F8 → F9 → F10 | Interfaz, series, adaptador asíncrono, distribución e informe final. |
