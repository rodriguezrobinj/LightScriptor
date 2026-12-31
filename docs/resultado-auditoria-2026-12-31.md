# Resultado de la auditoría del 31 de diciembre de 2026

Rama `fix/auditoria-2026-12-31`, creada desde `920a209`.

**Conclusión: no publicar todavía.** Los defectos del programa están corregidos y comprobados en el `.exe`, el ZIP y el instalador, sin regresiones. Faltan el certificado de firma, probar el flujo de publicación en GitHub y la revisión de licencias por una persona especialista.

## Estado por identificador

| ID | Estado | Cambio | Prueba y resultado | Riesgo residual |
|---|---|---|---|---|
| BASE | Corregido y verificado | Punto de partida medido | Rápida: 262, 8 y 2, igual que la auditoría | — |
| DIST | Corregido y verificado | README y guía portable: origen, integridad, datos y límites | ZIP, instalación, actualización y desinstalación reales | Accesos directos y «Abrir con…», sin probar aquí |
| FIRMA | Implementado sin verificar; **bloqueado** por el certificado | Firma en la publicación y comprobación del editor al actualizar | Simulación completa y `test_updater_runs_only_what_its_publisher_signed` | Sin certificado, el editor sigue siendo desconocido para Windows |
| LIC | Corregido y verificado | 21 componentes con sus avisos dentro del programa | El paquete falla si se quita un aviso. ZIP e instalación completos | Cinco dudas para una persona especialista |
| DEP | **Bloqueado**: Pillow no tiene versión corregida | Excepción acotada que caduca sola | Auditoría sin filtros: un aviso | `ImageMath` no se usa ni va en el paquete |
| PRIV | Corregido y verificado | Lista única de envíos, permiso por destino y limpieza de temporales | Con «No», cero peticiones. Repetido en el `.exe` final | Tras una caída, los restos esperan un día |
| TRAD | **Pendiente en parte**: 25 de 26 | Reglas de negación y certeza, y filtro en la lista | De 14 a 25 localizables. Avisos fuertes falsos, igual | Falta un par. Un indicio de más en 82 controles de la reserva |
| PAR | Corregido y verificado | Sangría francesa en documentos cortos | F1 de 0,903 a 1 | — |
| ORT | Corregido y verificado | «bilbioteca» propone «biblioteca» | Sin falsas alarmas nuevas | «puertta» y «acasa» siguen sin aviso |
| OCR | Corregido y verificado en español, inglés y japonés; **bloqueado** en coreano | Idiomas instalados y por descargar, a la vista | 170 de 170 letras en inglés y 62 de 64 en japonés | El coreano no se ofrece |
| IMG | Corregido y verificado | Los dibujos pequeños de un escaneo entran en el libro | De 1 a 3 de 3; con otra semilla, de 21 a 27 de 27 | Sin probar con un escaneo real: no hay ninguno en la muestra |
| PERF | Corregido y verificado | Ninguna optimización: no hizo falta | Sin empeorar. Instalador, 38 MB menos | Arranque en frío, sin medir |
| UX | Corregido y verificado | «No» de fábrica antes de enviar | Recorrido con el `.exe` real | La ventana se corta en 1366×768 al 150 %: anterior a esta rama |

## BASE · punto de partida

- Revisión `920a209`, árbol limpio. Windows 10.0.19045, Python 3.14.7, i5-7300U (4 procesadores lógicos), 33,7 GB de RAM.
- Campaña rápida «antes» (semilla 42017, 2 procesos): código de salida 1, 115,2 s, **262 aprobados, 8 fallidos, 2 bloqueados**. Coincide caso a caso con el CSV de la auditoría (272 de 272).
- La campaña completa se guardó fuera del repositorio.
- Rendimiento «antes», 5 repeticiones en proceso nuevo, con la aplicación del usuario abierta:

| Caso | Mediana | Intervalo | Memoria máxima |
|---|---|---|---|
| ocr.pagina-con-dibujo.42017.0 | 8,733 s | 6,184–9,696 | 217,0 MB |
| typeset.extremos.42017.0 | 2,784 s | 2,720–4,121 | 120,6 MB |
| conversion.escaneo-epub.42017.0 | 2,551 s | 2,101–3,627 | 193,5 MB |

## TRAD · cambios de sentido

- Reglas de negación y certeza en `lnc/motor/translate/polarity.py`: por oraciones, con giros («couldn't help smiling») y con japonés, que antes no tenía ninguna.
- Filtro «Posibles cambios de sentido (n)» en «Traducir». Incluye lo escrito a mano y lo aplicado. El motivo se lee bajo la traducción y cambia al corregir. No corrige ni vuelve a pedir nada.
- El laboratorio cuenta aparte «localizable en la lista» e «indicios en una traducción sana». La comprobación original no cambia: sigue pidiendo un aviso fuerte, así que esos seis casos siguen saliendo como fallidos.

| Datos | Localizables antes | Ahora | Indicios en traducciones buenas, antes | Ahora |
|---|---|---|---|---|
| Diseño | 9 de 12 | 12 de 12 | 0 de 88 | 0 de 88 |
| Reserva | 5 de 12 | 11 de 12 | 0 de 82 | 1 de 82 |
| Frescos | 11 de 14 | 14 de 14 | 9 de 99 | 0 de 99 |
| Final (cerrado) | — | — | 2 de 81 | 2 de 81 |
| Reserva nueva | 10 de 24 | 23 de 24 | 8 de 85 | 2 de 85 |

- Avisos fuertes falsos: sin cambios.
- De los 26 pares de los seis casos de la auditoría se localizan 25; antes, 14. **El objetivo era 26.** El que falta es una negación de la reserva. No se ha buscado cuál es y las reglas no se tocaron después de medirla.
- Siguen sin localizarse otras alteraciones que la campaña estándar mide y la auditoría no pedía: género, tiempo verbal, tratamiento, modismos, interlocutor y la mayoría de los cambios de sujeto.
- La reserva nueva (`benchmarks/corpus/translation_sense.json`) se escribió antes que las reglas, pero es de la misma mano: no es una prueba independiente.

## PAR · sangría francesa

- `paragraphs.sangria-francesa.42017.1`: F1 0,903 → 1. En un documento corto bastan seis líneas a mitad de frase si ninguna vuelve al margen (`lnc/motor/convert/pdf_profile.py`).
- 322 casos de párrafos con la semilla 777: mismo estado caso a caso que antes. 40 casos nuevos de esta familia (semilla 901): 39 bien.
- Prueba: `test_hanging_indent_opens_paragraph_at_the_outer_margin`, ampliada con un documento corto. Falla sin el cambio.

## ORT · letras cambiadas de sitio

- «bilbioteca» avisa y propone «biblioteca», con confianza media y sin corregir sola (`lnc/motor/quality/spelling.py`). Palabras de siete letras o más, con una única palabra posible.
- Falsas alarmas con la semilla 777: 0 de 497 párrafos y 0 de 280 nombres, igual que antes.
- Prueba: `test_quality_report_spelling_anti_noise_and_strong_suggestions`, ampliada con nombre, glosario, palabra aceptada, palabra corta y texto correcto.
- Siguen sin aviso, como en la referencia: «puertta» (letra de más) y «acasa» (palabras pegadas).

## IMG · dibujos de páginas escaneadas

- Causa: una imagen por debajo del 15 % de la hoja no entraba en el libro. En una hoja leída con OCR ese dibujo ya se eligió por su tamaño y fuera del texto, así que ahora entra (`_illustration`, `lnc/motor/convert/pdf_pictures.py`). El que se repite en tres hojas en el mismo sitio (un membrete) sigue descartado.
- `ocr.pagina-con-dibujo.42017.0`: 1 de 3 → 3 de 3 conservados. Semilla 777, 9 casos: 21 de 27 → 27 de 27, sin páginas de texto convertidas en imagen.
- Las descartadas se dicen en «Centro de publicación» y en «EPUB listo», con su página. De ahí se eligen en la lista, donde se ve la hoja original, y con la tecla I vuelven al libro.
- Pruebas: `test_small_drawing_of_a_scan_goes_into_the_book_but_not_a_letterhead` y `test_left_out_pictures_are_told_and_come_back_before_exporting`.

## OCR · idiomas

- «Escaneo y texto…» y «Rotular…» dicen de cada idioma si está instalado o por descargar, y cuánto ocupa.
- El laboratorio lee inglés y japonés con los modelos oficiales, comprobados con su SHA-256, si se le da su carpeta en `LNC_OCR_MODELS`. Sin ella quedan bloqueados, como antes.

| Idioma | Resultado |
|---|---|
| Español | Probado sin red: el laboratorio corta toda conexión |
| Inglés | Probado: 170 de 170 letras |
| Japonés | Probado: 62 de 64 letras |
| Coreano | Bloqueado: la aplicación no lo ofrece y no hay modelo fijado con su SHA-256 |

## FIRMA · quién publica el programa

- `installer/firmar.ps1` firma el programa, el instalador y el desinstalador, con sello de tiempo, y falla si la firma no se sostiene. `release.yml` lo llama; un tag sin certificado se detiene, salvo que se pida a propósito.
- El actualizador mira la firma además de la suma SHA-256 (`lnc/util/authenticode.py`, `lnc/util/updater.py`). Rechaza una firma rota o de otro editor. Mientras no haya editor conocido, pregunta antes de ejecutar, con «No» de fábrica.
- Simulación en este equipo, con un certificado creado y borrado en el momento:

| Situación | Resultado |
|---|---|
| Programa, instalador y desinstalador | Firmados y sellados |
| El mismo certificado sin decir que es una prueba | Rechazado: Windows no confía en él |
| Otro editor | Rechazado |
| Sin clave | Rechazado |
| La firma falla a mitad del instalador | Inno Setup se detiene y no deja instalador |
| El actualizador ante el instalador autofirmado | Rechazado (0x800B0109) |

- **No es una firma válida.** Falta el certificado: lo que hay que conseguir y configurar está en [firma-y-publicacion.md](firma-y-publicacion.md). La vía de un servicio en la nube no está probada.
- Prueba: `test_updater_runs_only_what_its_publisher_signed`.

## LIC · avisos de terceros

- Inventario de 21 componentes en `licencias/componentes.json`: versión, licencia, origen, código fuente y si va dentro o se descarga. El paquete los lleva con sus textos en `_internal\licencias` y se abren desde **Ayuda › Licencias y código fuente**.
- El build falla si falta un aviso o si entra un paquete que no está en el inventario. `release.yml` lo repite sobre el `.zip` y sobre una instalación real.
- Se quitan del paquete `setuptools`, `packaging`, los modelos de `pymupdf/layout` y las cabeceras de `pymupdf/mupdf-devel`: no se usaban.
- «EPUB listo» recuerda comprobar los derechos antes de publicar o compartir.
- **Por revisar por una persona especialista**: mobi (GPL-3.0 dentro de una aplicación AGPL-3.0), el entorno de ejecución de Visual C++, los códecs de Chromium, la versión de Mesa y si LightScriptor es «solo v3» o «v3 o posterior». Esto es una revisión técnica, no una certificación legal.
- Prueba: `test_package_without_a_required_notice_is_rejected`.

## DEP · dependencias

- Auditoría sin filtros de `requirements.txt` (12 paquetes) y del entorno completo (33): un aviso, CVE-2026-137940 en Pillow 13.0.0, sin versión corregida publicada.
- Afecta a `ImageMath`. LightScriptor no lo usa y el build falla si aparece en el paquete.
- `installer/auditar.py` sustituye a la excepción fija de `pip-audit`: en cuanto salga una versión corregida, la comprobación falla y pide subirla. Resultado completo en [auditoria-dependencias-2026-12-31.json](auditoria-dependencias-2026-12-31.json).
- `pip check`: sin dependencias rotas.

## PRIV · lo que sale del equipo y lo que queda en él

- `lnc/motor/privacy.py` es la única lista de envíos: qué datos, a dónde, coste, qué se guarda y política de cada servicio. De ahí salen los avisos de Traducir, Plan y presupuesto, recetas, series, gramática, sinopsis, asistente y Rotular.
- La primera vez que un texto va a un destino nuevo se pregunta, con «No» de fábrica. Cambiar de motor o de dirección vuelve a preguntar. Una receta con horario o la carpeta vigilada no envían nada sin ese permiso.
- Se distinguen tres casos: en este equipo, un programa de este equipo que lo reenvía (CLI, OpenCode, pasarelas, modelos en la nube de Ollama, complementos) y fuera del equipo.
- **Ayuda › Qué sale del equipo…** lo enseña junto y deja volver a preguntar.
- Prueba con motores simulados: `test_window_nothing_leaves_for_a_new_destination_without_asking`. Al decir que no, cero peticiones y cero trabajos guardados.

Temporales:

| Situación | Antes | Ahora |
|---|---|---|
| Cierre normal | Quedaba la vista previa del editor (`lnepub-vista-editor-*`) | No queda nada |
| Cancelar una comparación o una descarga de la nube | Quedaba su carpeta, con páginas o el libro | Se borra |
| Caída del programa | Solo se barrían 4 de los 32 nombres que usa | Se barren todos al día siguiente |
| Otra ventana abierta desde hace días | Se podían borrar sus vistas previas | No se toca nada creado desde que se abrió |

- Los avisos entre procesos, las recuperaciones y los archivos junto al libro no se tocan. Prueba: `test_window_cancels_work_and_cleans_up`, ampliada. Además se probó con procesos reales: cierre normal, caída y reapertura.
- Límite: tras una caída, los restos siguen en `%TEMP%` hasta un arranque posterior, pasado un día. Lo dicen el README y la guía portable.

## DIST · guías

- README y `portable/LEEME.txt` ya no dicen que se ignore SmartScreen. Explican cómo comprobar origen, suma y procedencia, y cuándo no abrir el archivo.
- Las instrucciones se siguieron con la v0.7.0 publicada: las dos sumas coinciden, la atestación nombra este repositorio, su `release.yml` y el tag v0.7.0, y un archivo sin atestación da error.
- Corregidos los formatos de entrada, dónde se guarda cada cosa, los temporales, lo que sale del equipo y las licencias.
- «Sin pérdida» se cambió por una tabla de lo que se conserva y lo que no al editar un EPUB.

Comprobación con el `.exe` final, en carpetas, `%APPDATA%` y `%TEMP%` propios. El instalador se compiló con `/DPrueba`: otro identificador, sin accesos directos ni registro, para no tocar la instalación de este equipo.

| Paso | Resultado |
|---|---|
| ZIP portable, hecho como en `release.yml` | 178,7 MB. Licencias completas (21 componentes) |
| Descomprimido en una ruta con espacios y ñ | Convierte su libro de prueba y Chromium responde. Guarda en `datos`; fuera solo deja iconos de flechas en `%TEMP%\LightScriptor`, y así lo dicen ya las guías |
| Instalador | 132,0 MB. El de la versión anterior, 169,9 MB |
| Instalar la versión anterior y actualizar | Código 0. No falta ni sobra ningún archivo; no queda la carpeta `anterior` |
| Versión instalada | Arranca, convierte y Chromium responde. Licencias completas |
| Ajustes y libros al actualizar y al desinstalar | Intactos |
| Desinstalar | Código 0. No queda nada del programa |
| Instalación limpia | Instala, arranca y desinstala: 0, 0 y 0 |
| Proyecto `.lncproj` hecho con la versión anterior | Se abre con su revisión: el capítulo conserva el título cambiado |
| Revisión `.lnepub.json` de la versión anterior, por línea de órdenes | El EPUB lleva el título cambiado. EPUBCheck: 0 errores, 0 avisos |

- Sin probar aquí: los accesos directos y «Abrir con…» del instalador normal. Usan el registro del usuario. `release.yml` instala el normal en una máquina limpia de GitHub, pero ese flujo no se ha ejecutado con estos cambios.

## PERF · antes y después

Mismo equipo, sin suite a la vez, vueltas alternadas y un proceso nuevo cada vez. La aplicación del usuario seguía abierta en segundo plano. Mediana e intervalo.

| Medida | Vueltas | Antes | Ahora |
|---|---|---|---|
| `ocr.pagina-con-dibujo.42017.0` | 5 | 5,989 s (5,859–7,782), 218,1 MB | 6,002 s (5,879–7,100), 216,8 MB |
| De ellos, reconocimiento | 5 | 3,81 s | 3,87 s |
| De ellos, enderezar y limpiar la hoja | 5 | 0,70 s | 0,69 s |
| `typeset.extremos.42017.0` (maquetación) | 5 | 2,565 s (2,538–4,133), 121,1 MB | 2,559 s (2,514–3,231), 121,3 MB |
| `conversion.escaneo-epub.42017.0` | 5 | 2,070 s (2,062–2,349), 193,8 MB | 2,128 s (2,061–2,929), 193,9 MB |
| `.exe`, primer arranque de la serie | 1 | 3,72 s | 3,72 s |
| `.exe`, ventana en caliente | 5 | 2,80 s (2,65–3,02) | 2,63 s (2,48–2,91) |
| `.exe`, memoria con un libro abierto | 6 | 294 MB (261–304) | 281 MB (251–288) |
| Escribir en el editor, por tecla | 5 × 124 | 10,2 ms; la peor, 28 ms | 10,2 ms; la peor, 51 ms |
| Cambiar de capítulo | 5 × 6 | 137 ms; el peor, 394 ms | 135 ms; el peor, 542 ms |
| Abrir «Editar texto…» | 5 | 1,22 s (1,18–1,65) | 1,21 s (1,20–1,51) |
| Carpeta del programa | — | 478,7 MB, 318 archivos | 426,5 MB, 221 archivos |

- La calidad de salida no baja en ningún caso; el de los dibujos pasa de conservar 1 de 3 a 3 de 3.
- Con el editor y Chromium abiertos, el árbol de procesos ocupa 501 MB. Con el PDF en vivo, 779 MB. Solo se midió una vez y solo en la versión nueva.
- No se encontró ningún cuello de botella nuevo. La diferencia con los 8,7 s del punto de partida la explica la carga del equipo: el código anterior, medido otra vez, da 6,0 s. No se ha optimizado nada.
- Los picos sueltos de escritura y capítulo salen en una sola vuelta de cinco. La mediana no cambia.
- **Sin medir**: arranque en frío de verdad. Vaciar la caché de Windows pide permisos de administrador. El «primer arranque» es el de una carpeta recién copiada.

## UX · el programa de verdad

Con el `.exe` en pantalla, ratón y teclado reales, un perfil portable de usar y tirar y la red cortada. El recorrido se hizo con el build anterior al arreglo del consentimiento. Con el final se repitieron el consentimiento, el arranque, abrir un proyecto y convertir.

| Qué se probó | Resultado |
|---|---|
| OCR de 25 páginas escaneadas | Enseña el avance y «Cancelar». Canceló en 0,2 s. Repetido hasta el final: 42,9 s sin bloquear la ventana |
| Consentimiento antes de traducir | **Fallo encontrado**: Intro aceptaba el envío. Corregido: Intro contesta «No». Repetido con el `.exe` final: 480 párrafos siguen pendientes y no se guarda ningún permiso |
| «Qué sale del equipo…», menú Ayuda, ventana Traducir | Se abren, se leen enteros y se cierran con Esc |
| Editor con la vista de Chromium | Se actualiza al escribir, con ñ, comillas angulares y tildes |
| Cierre forzado con cambios sin guardar | Al volver se ofrece «Recuperar cambios», el texto vuelve y sale en el EPUB. EPUBCheck 5.4.0: 0 errores, 0 avisos |
| Libro con tres dibujos | Conserva los tres. La versión anterior descartaba dos |
| Tema claro y oscuro, escala del 150 % | Los diálogos nuevos se leen. La ventana principal no cabe: ver abajo |
| Alt+F4 | No quedan procesos ni temporales |

- Un bloqueo suelto de 0,7–0,8 s al abrir «Traducir». Queda en el registro y no se ha tocado.
- **Hallazgo nuevo, anterior a esta rama**: la ventana principal pide 1091 píxeles lógicos de ancho. En una pantalla de 1366×768 al 150 % se corta por la derecha. Pasa igual con la versión anterior. No se ha corregido porque no está en la auditoría; el README ya no promete lo contrario.
- Sin probar: lector de pantalla y un segundo monitor con otra escala.

## VALIDACIÓN · resultados finales

| Comprobación | Código de salida | Resultado |
|---|---|---|
| Build y arranque del `.exe` | 0 | 216 s. Chromium responde, la ventana abre y no quedan procesos |
| Suite completa, primera pasada | 1 | 1869 correctas y 1 fallo en 973 s |
| Suite, repetición | 0 | 30 ejecutadas y 1840 reutilizadas de la primera pasada. Las 1870, correctas |
| Ruff | 0 | Sin avisos |
| `pip check` | 0 | Sin dependencias rotas |
| `pip-audit` 2.9.0, requisitos y entorno | 1 y 1 | Solo CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), sin versión corregida |
| Campaña rápida | 1 | **264 aprobados, 6 fallidos, 2 bloqueados.** Antes, 262, 8 y 2 |
| Campaña estándar | 1 | Completa: **1528 aprobados, 53 fallidos, 3 bloqueados** |
| Estándar con el motor anterior y el mismo laboratorio | 1 | 1526, 55 y 3. Dos arreglados, **ninguno roto** |
| `git diff --check` | 0 | Solo avisos de fin de línea |

- El fallo de la suite era de la prueba `test_window_update_never_loses_text_and_can_be_cancelled`: sus dobles no conocían la firma. Se actualizó y ahora protege también que contestar «No» borra lo descargado y no instala. El programa no cambió, así que el `.exe` sigue correspondiendo al código.
- Los códigos 1 de las campañas vienen de casos fallidos, no de campañas a medias. Las estándar usaron 3 procesos, como la referencia del 30 de diciembre; las rápidas, 2.
- Entre los dos motores, los únicos recuentos que cambian son los dos casos arreglados y ocho de traducción, todos a mejor.

### Novelas reales

Los 99 PDF originales de la carpeta local, sin red y sin escribir junto a ellos. El motor de antes es `920a209`.

| Libros | Comprobación | Resultado |
|---|---|---|
| 23, uno por carpeta y serie | Conversión completa con los dos motores | Mismos capítulos, bloques, avisos y serie. Los 23 EPUB, idénticos por dentro. `check_epub`: 0 problemas |
| Los otros 76, 19 137 páginas con texto | ¿Actúa alguna de las tres reglas cambiadas (sangría, dibujos, letras cambiadas)? | En 74, ninguna. En dos se destapa una hoja: conversión completa con los dos motores, EPUB idénticos |
| 6 Word y 20 EPUB | Letras cambiadas | Ningún aviso nuevo en libros en español. Uno en inglés daba «caliber», pero su informe no usa ese diccionario y es igual que antes |

- La comprobación de los 76 se probó antes con dos casos que sí deben saltar: una sangría francesa corta y «bilbioteca». Los detecta.
- **Límite**: ninguno de los 99 es un escaneo sin texto. Esto demuestra que los libros normales no cambian. No demuestra que los dibujos de un escaneo real se conserven: eso solo está probado con PDF sintéticos.

### Fallos de la campaña estándar que siguen

Ya fallaban el 30 de diciembre y fallan igual con el motor anterior. No están en la auditoría y no se han tocado.

| Caso (`….42017.N`) | Qué pasa |
|---|---|
| `pdf.limpio` 6 | Une una pregunta de diálogo con el párrafo siguiente (F1 0,982) |
| `pdf.espaciado-cuerpo` 8 | Parte un párrafo (F1 0,983) |
| `pdf.espaciado-cuerpo` 9 | Une dos parejas de párrafos (F1 0,964) |
| `pdf.cabeceras-variables` 9 | Parte un párrafo (F1 0,997) |
| `pdf.asiatico-horizontal` 2 | Nueve párrafos donde hay ocho |
| `ocr.degradada` 2 | 19,0 % de letras mal; el límite es 8 % |
| `ocr.degradada` 7 | 9,5 %; el límite es 3 % |
| `ocr.degradada` 8 | 37,4 %; el límite es 8 % |
| `ocr.degradada` 10 | 4,2 %; el límite es 3 %. Pega palabras |
| `ocr.degradada` 11 | 55,6 %; el límite es 8 % |
| `ocr.combinada` 5 | 35,1 % de palabras mal; el límite es 25 % |
| `ocr.combinada` 7 | 69,1 % de letras mal; el límite es 10 %. Mezcla renglones |
| `ocr.combinada` 11 | 10,6 % de letras mal; el límite es 10 % |
| `paragraphs.guiones-de-compuesto` 2 y 8 | Pierde el guion de «anti-magia» y «semi-dios» (crítico) |
| `paragraphs.comillas-a-mitad` 6 y 11 | Parte dos párrafos tras cerrar comillas (F1 0,923) |
| `paragraphs.poema` 6 y 9 | Une versos (F1 0,857 y 0,833) |
| `paragraphs.aire` 7 | Parte un párrafo (F1 0,966) |
| `grammar.errores-sembrados` 2 y 4 | «puertta» y «acasa», sin aviso |
| `translation`, 31 casos | La comprobación original pide un aviso fuerte. `sentido` 9, `minimos-reserva` 8, `minimos-diseno` 8, `superficie` 4, `omision-larga` 1, `adicion` 1 |
| `ocr.otros-idiomas` 0, 1 y 2 | Bloqueados: la campaña no lleva los modelos. Con ellos, ver OCR |

### Pruebas conservadas

| Prueba | Qué protege |
|---|---|
| `test_updater_runs_only_what_its_publisher_signed` (nueva) | No se ejecuta un instalador alterado o de otro editor |
| `test_window_update_never_loses_text_and_can_be_cancelled` | Contestar «No» no instala y borra la descarga |
| `test_package_without_a_required_notice_is_rejected` (nueva) | No sale un paquete sin sus avisos de licencia |
| `test_pillow_imagemath_is_not_used` | La función vulnerable de Pillow no entra |
| `test_window_nothing_leaves_for_a_new_destination_without_asking` (nueva) | Ningún texto sale sin permiso, tampoco con Intro |
| `test_window_cancels_work_and_cleans_up` | No quedan páginas ni libros en `%TEMP%`, ni se borran los de otra ventana |
| `test_small_drawing_of_a_scan_goes_into_the_book_but_not_a_letterhead` (nueva) | No se pierden dibujos de un escaneo |
| `test_left_out_pictures_are_told_and_come_back_before_exporting` (nueva) | Lo descartado se dice y se recupera |
| `test_hanging_indent_opens_paragraph_at_the_outer_margin` | Párrafos con sangría francesa |
| `test_quality_report_spelling_anti_noise_and_strong_suggestions` | Aviso de letras cambiadas sin falsas alarmas |
| `test_meaning_warns_of_what_reads_well_but_says_another_thing` | Negación y certeza alteradas |
| `test_window_translate_marks_what_changes_the_meaning` | Filtro de cambios de sentido en la lista |
| `test_ocr_languages_download_checked_and_whole` y `test_ocr_window_corrects_and_reopens` | Idiomas de OCR instalados y por descargar |

Las que no llevan «nueva» ya existían y se ampliaron.

### Huellas y herramientas

- `LightScriptor.exe`: SHA-256 `7d26c5eb5ecabb328d52a019b39c46dbecc0603d83c4e204469584c19fded9f0`. Sin firma.
- Paquetes de prueba, que no se entregan: ZIP `31bfea869508de29ee183cec8272159eb3ae11fdfca6d021fe82caebd07656a4`; instalador `/DPrueba` `600fb0899df8c4569e939b9574a97bd0746d3a161612790d2262b19f10bcdbc1`.
- Python 3.14.7, PyInstaller 6.22.3, Inno Setup 6, 7-Zip 25.00, EPUBCheck 5.4.0, Java 25.
- Los resultados completos de campañas, suite y novelas están fuera del repositorio.

## Antes de publicar

1. Conseguir el certificado y configurarlo como dice [firma-y-publicacion.md](firma-y-publicacion.md). Hoy el `.exe` y el instalador no van firmados.
2. Ejecutar `release.yml` a mano en GitHub, sin publicar, y mirar los paquetes que salen. `build-check` y `security` ya corren en cada PR; `release.yml`, no.
3. Probar un escaneo real con dibujos. Las novelas de la carpeta local no tienen ninguno.
4. Que una persona especialista resuelva las cinco dudas de licencias. Esta revisión es técnica y no certifica nada legal.
5. Subir Pillow en cuanto salga la versión corregida. La auditoría fallará sola para recordarlo.
