# Avance · Motor de traducción por lotes

Registro de la ejecución de [plan-traduccion-ia.md](plan-traduccion-ia.md). Guía de uso y recuperación:
[traduccion-operacion.md](traduccion-operacion.md).

- Revisión base: `83981c9` · Rama: `feat/traduccion-por-lotes` · Worktree: `.claude/worktrees/traduccion-ia`
- Fecha: 27-12-2026 · Python 3.14.7 · Windows 10, 2 núcleos y 4 hilos
- Estado: sin confirmar en Git, por orden del encargo.

## 1. Estado por fase

| Fase | Estado | Evidencia |
|---|---|---|
| F0 Línea base | Hecha | `tests/translation_tools.py` (transporte falso, corpus con semilla), `tests/translation_bench.py`; medidas en §4 |
| F1 B1–B7 | Hecha | `tests/test_translation_protection.py`: 11 pruebas; las 11 fallaban en `83981c9` antes de corregir |
| F2 Núcleo sin Qt, apariciones | Hecha | `occurrences.py`, `plan.py`, `runner.py`; `test_occurrences_keep_their_identity`, `test_engine_runs_without_qt`, `test_window_same_sentence_keeps_two_translations` |
| F3 Persistencia y recuperación | Hecha | `lnc/sesion/translation/{service,store,exchange}.py`; `tests/test_translation_store.py` |
| F4 Plan y presupuesto | Hecha | `budget.py`, `capabilities.py`, `plan.py`; `test_budget_holds_with_several_workers`, `test_plan_counts_what_every_profile_sends` |
| F5 Proveedores y límites | Hecha | `limits.py`, `transport.py`; `test_server_errors_are_told_apart`, `test_limiter_slows_down_and_recovers` |
| F6 Contexto y canon | Hecha, sin cambiar el perfil por defecto | `context.py`, `lnc/motor/series/cards.py`, `glossary_view.py`; `test_window_canon_keeps_who_decided` |
| F7 Calidad y revisión | Hecha; **falta la evaluación a ciegas, que es de una persona** | `checks.py`, `tests/translation_quality.py`; `test_seeded_errors_are_found_without_false_alarms` |
| F8 Ventana | Hecha | `plan_view.py`, `history_view.py`, `rows.py`, `window.py`; `tests/test_translation_window.py` |
| F9 Series y aplazados | Hecha con simulador; **sin verificar con el servicio real** | `series_queue.py`, `remote.py`, `deferred.py`, `series_view.py`; `tests/test_translation_remote.py` |
| F10 Rendimiento y reversión | Hecha; el motor antiguo se retiró, la forma de guardar anterior sigue como opción | §4, §6, guía §10 |

### B1–B7

| Caso | Prueba |
|---|---|
| B1 Respuesta tardía que pisa una edición | `test_b1_late_answer_never_overwrites_what_was_written_meanwhile`, `test_b1_retranslation_respects_an_edit_made_in_another_window` |
| B2 Guardado que falla en silencio | `test_b2_what_could_not_be_saved_is_said_kept_and_saved_later` |
| B3 Fallo general que no para a los demás | `test_b3_a_global_failure_stops_what_has_not_started`, `test_b3_a_local_failure_leaves_the_other_chapters_alone` |
| B4 Estimación que no cuenta los mensajes | `test_b4_the_estimate_counts_the_messages_that_are_sent` |
| B5 Revisión que aprueba lo que no entiende | `test_b5_*` (tres) |
| B6 Párrafo gigante | `test_b6_a_huge_paragraph_goes_in_parts_and_comes_back_whole` |
| B7 Marcas de iconos | `test_b7_icon_marks_that_do_not_match_are_seen` |

## 2. Decisiones

- El perfil por defecto sigue siendo **Completo**: el plan pide no cambiarlo sin comparar calidad.
- Aparición = clave del texto más `-2`, `-3`… Una versión anterior sigue leyendo el `.json`.
- SQLite manda mientras se trabaja; el `.json` junto al libro es la copia que viaja con él.
- Proveedor asíncrono: Message Batches de Anthropic, apagado por defecto y con confirmación en cada entrega.
- No se virtualiza la tabla: con 10.000 párrafos el p95 del hilo de la ventana es 3,4 ms.
- Un modelo que razona sin que se le pida (DeepSeek) gasta la respuesta en razonar. Equilibrado y Económico lo apagan. Completo y
  Literario lo dejan y apartan 16.000 tokens más cuando hay tope.

## 3. Pruebas con modelos reales

Límites de todo el plan: 6 solicitudes, 2 por modelo, una a la vez, 0,25 USD. Libro de cuentas fuera del repositorio. Solo texto
sintético de cinco frases. Antes se ensayó con clave ficticia y transporte falso: la clave no llegó a disco ni a los errores.

| # | Modelo | Perfil | Idioma | Tiempo | Entrada (estimada) | Salida | Coste calculado | Resultado |
|---|---|---|---|---|---|---|---|---|
| 1 | `deepseek-flash` | Económico, antes del arreglo | en → es | 3,2 s | 689 (701) | 600 | 0,00093 USD | Nada traducido: gastó el límite en razonar |
| 2 | `deepseek-flash` | Económico, sin razonar | en → es | 1,0 s | 664 (701) | 102 | 0,00032 USD | 5 de 5 correctas |
| 3 | `deepseek-v4-pro` | Económico, sin razonar | ja → es | 2,3 s | 661 (716) | 110 | 0,00131 USD | 5 de 5 correctas |

- **Consumido: 3 de 6 solicitudes y unos 0,0026 USD.** Es una cuenta local con el uso que comunicó el servicio y la tarifa de la
  tabla, no una factura.
- Validado en 2 y 3: números de párrafo, idioma, `<i>`, `[Nota: …]`, «12», «Mira», «llave de plata», y el trato: «¿Estás lista?»
  para Mira y «¿Está usted…?» para el capitán.
- Error de la estimación de entrada: 1,7 %, 5,6 % y 8,3 % (objetivo: menos de 15 %). Muestra de tres peticiones.
- Omitidos: «Compatible con OpenAI» (modelo servido por una pasarela, precio y destino final desconocidos). Sin clave guardada:
  Google Cloud, DeepL, OpenAI, Claude, Gemini, OpenRouter, FreeLLMAPI y OmniRoute.
- Los envíos aplazados no se probaron con el servicio real: el encargo prohíbe abrir lotes facturables.

## 4. Medidas

Proveedor simulado que contesta al momento. `python -m tests.translation_bench motor|ventana N`. Una pasada por caso, no las tres
que pedía el plan, salvo donde se dice.

| Motor (apariciones / capítulos) | Antes: total, escrito, peticiones | Después: total, escrito, peticiones | p95 de guardar | Memoria |
|---|---|---|---|---|
| 10.000 / 300 | 2,6 s, 484 MB, 590 | 10,0 s, 143 MB, 300 | 34 ms | 277 MB |
| 10.000 / 1 | 3,1 s, 405 MB, 500 | 12,0 s, 147 MB, 293 | — | — |
| 50.000 / 300 | 35,5 s, 11,6 GB, 2.855 | 52,3 s, 1,09 GB, 1.800 | 63 ms | 349 MB |
| 50.000 / 1 | 29,1 s, 10 GB, 2.484 | 123,9 s, 1,06 GB, 1.460 | 309 ms | 349 MB |
| 100.000 / 300 | no acabó en 280 s | 165,6 s, 2,35 GB, 3.000 | 130 ms | 407 MB |
| 100.000 / 1 | no medido | no acabó en 1.500 s, junto con otro caso | — | — |

El motor nuevo tarda más con un proveedor instantáneo porque confirma en disco tres veces por petición (de 30 a 85 ms). Con un
modelo real, que tarda segundos, no se nota. A cambio escribe diez veces menos y manda menos peticiones.

| Ventana (párrafos) | Antes: abrir, lanzar, p95, máximo | Después: abrir, lanzar, p95, máximo |
|---|---|---|
| 3.000 | 0,86 s, 0,53 s, 6,5 ms, 771 ms | 0,62 s, 0,04 s, 3,2 ms, 767 ms |
| 10.000 | 1,25 s, 1,53 s, 29,5 ms, 2.295 ms | 1,11 s, 0,04 s, 3,4 ms, 1.173 ms |
| 100.000 | no medido | 15,9 s, —, 3,7 ms, 6.818 ms |

| Entrada simulada (240 × 200 letras) | Tokens |
|---|---|
| Antes, con capítulo / sin capítulo | 109.941 / 20.775 |
| Completo / Literario | 110.214 / 78.259 |
| Equilibrado / Económico | 36.559 (67 % menos) / 20.272 |

Calidad local con errores sembrados: frases a medias 86 %, que faltan 58 %, de más 59 %, repetidas 95 %; ninguna falsa alarma en 35
párrafos sanos. Género, trato y sentido: 0 % sin una IA que revise.

## 5. Trabajadores consultados

| Servicio | Modelo | Qué hizo | Qué se aprovechó |
|---|---|---|---|
| Codex | `gpt-6.2-sol` high, solo lectura | Revisión de las entregas A y B | 12 hallazgos: 10 arreglados, 1 mitigado y documentado, 1 descartado |
| Antigravity | `gemini-4-neon-high`, solo lectura | Crítica del diseño de F2–F5, por gravedad | Sus avisos de doble cobro y de peticiones fuera del presupuesto: la reserva va en la única salida del transporte |
| OpenCode | `deepseek-v4.1-flash-free#high`, solo lectura | Casos adversos de respuesta y transporte | JSON cortado, números repetidos, negativas, contenido en partes y `Retry-After` en fecha: están en `test_translation_engine.py` |
| NotebookLM | Cuadernos Software, UX/UI y EPUBs | Tres consultas abstractas | Reserva atómica, avisos persistentes, invariantes de XHTML |
| Codex | `gpt-6.2-sol` xhigh, solo lectura | Revisión de las entregas C y D | 12 hallazgos: 10 arreglados; el corte de red se repite una vez en vez de tres; la nota ampliada era lo previsto y ahora tiene botón para volver |
| OpenCode | `deepseek-v4.1-flash-free#high`, solo lectura | 19 casos adversos de C y D | 8 fallaban: 6 arreglados y 2 en parte (repetir un corte; el tope de la serie desde la ventana de un tomo) |
| Antigravity | `gemini-4-neon-high`, solo lectura | Revisión de la interfaz nueva | 12 observaciones: arregladas las que hacían perder texto, dejaban un botón muerto o tapaban un aviso |

Ninguno escribió código ni recibió claves, textos de libros o acceso al perfil de la aplicación.

Cada arreglo de la segunda revisión que se puede reproducir tiene prueba. Con 16 arreglos deshechos uno a uno en memoria, su prueba
falló las 16 veces. Una de esas pruebas descubrió que el límite de repeticiones tras un corte no llegaba a aplicarse; ya se aplica.

De la interfaz no se cambió, a propósito: preguntar al pulsar «Cancelar», avisar al cerrar el glosario con Esc, el foco dentro de
tablas y pestañas, y el botón que viene marcado en las preguntas. Son iguales en toda la aplicación y van en otra tarea.

## 6. Cierre

| Comprobación | Resultado (27-12-2026) |
|---|---|
| Suite completa | 1.629 pruebas correctas. En la primera pasada falló una, que lista a mano los módulos de cada área: se actualizó y se repitió lo que dependía de ella |
| Ruff | Sin avisos |
| Ejecutable | Construido; arranca, dibuja con Chromium y lleva `sqlite3` |
| Ventana en pantalla real | Plan, glosario, historial, cola y aplicar, en claro y oscuro, con IA simulada: 0 fallos. Corregidas dos cosas vistas ahí: filas altísimas en Personajes y el coste «<0,01–<0,01» |
| Teclado | En «Plan y presupuesto» el tabulador recorre todo en orden y llega a «Aceptar» |
| Claves y datos | Ni claves ni bases ni libros en el árbol |

### Sin medir o sin verificar

- Calidad de los cuatro perfiles, a ciegas y por una persona. Hasta entonces, Completo sigue por defecto.
- Envíos aplazados con el servicio real de Anthropic.
- Proveedores sin clave guardada (§3): solo con respuestas simuladas.
- Motor con 100.000 párrafos en un solo capítulo: no acabó en 25 minutos con otro caso a la vez.
- Lector de pantalla: hay nombres accesibles, pero no se probó con uno.
- El modelo de serie de Gemini, `gemini-2.5-flash`, está anticuado y sin precio aquí. Cambiarlo es otra tarea.

### Cómo reanudar

- Un trabajo de traducción cortado: «Traducir…» y «Continuar» (guía §6).
- Esta implementación: el worktree conserva todo sin confirmar. Falta la orden de guardar en Git; por tocar formatos guardados, va
  por PR.
- Volver atrás: la casilla «Guardar como antes» (guía §10) o seguir con una versión anterior, con el límite que explica esa sección.
