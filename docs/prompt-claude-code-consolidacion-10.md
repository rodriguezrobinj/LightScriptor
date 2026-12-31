# LightScriptor · Plan de consolidación para Claude Code

Actúa como responsable técnico de LightScriptor, una aplicación de escritorio para Windows en Python y PySide6. Ejecuta este plan de principio a fin en el repositorio. Investiga, implementa, prueba y documenta. El objetivo es que una persona pueda importar, corregir, traducir, maquetar y publicar una novela larga sin perder trabajo, contenido ni control sobre el resultado.

Considera «10/10» un criterio de entrega verificable. Prioriza la integridad del libro, la respuesta de la interfaz y la fidelidad de la exportación. Conserva la distribución de la ventana principal, los flujos existentes y la compatibilidad con proyectos anteriores.

## 0. Establece el punto de partida

1. Lee `CLAUDE.md` y las notas de `.claude/modulos/` de cada área antes de tocarla. Sigue el flujo local de rama y worktree. Comprueba qué versión contiene los últimos cambios revisados en `c38c65a`. Si la base ha avanzado, trabaja sobre el estado vigente y conserva los cambios del usuario.
2. Contrasta `README.md`, `docs/avance-consolidacion.md`, `docs/rendimiento.md`, `docs/fidelidad.md`, `docs/auditoria-ux.md`, `docs/avance-pdf-en-vivo.md` y `benchmarks/LEEME.md` con el código y las pruebas. Registra en `docs/avance-consolidacion-10.md` una tabla breve por fase con estado, evidencia, problema reproducible, cambio y resultado. Actualízala al cerrar cada fase.
3. Reutiliza el editor, el PDF en vivo, la paginación incremental, la edición fiel de EPUB, el comparador, el laboratorio, el centro de publicación, la paleta, los modos de interfaz, el asistente, la biblia de serie, el glosario, las versiones, la recuperación y el actualizador con reversión. Si una meta ya se cumple, cita la evidencia y continúa. Evita crear motores, ventanas o pruebas equivalentes.
4. Mide la base antes de modificarla. Ejecuta en PowerShell desde el worktree y registra el valor de `$lab` para reanudar la comparación.

```powershell
$py = "../../../.venv/Scripts/python.exe"
$lab = Join-Path $env:TEMP ("lightscriptor-" + [guid]::NewGuid().ToString())
& $py -m tests.roadmap_bench 30 300 3000
& $py -m benchmarks.runner run --engine all --level standard --seed 42017 --out "$lab/antes"
```

Registra revisión, equipo, carga, semilla, tiempos, mayor pausa de la interfaz y memoria máxima del proceso y sus trabajadores. Repite las mediciones críticas tres veces y compara medianas en condiciones equivalentes. Separa el tiempo hasta poder interactuar del tiempo hasta terminar el análisis. No conviertas tiempos absolutos de una máquina en pruebas frágiles de CI.

## 1. Elimina las pausas más costosas

En el banco histórico de 3.000 páginas, abrir el editor bloqueó la ventana 6,2 s, terminar el informe 2,5 s y deshacer 1,8 s. El PDF maquetado consumió unos 2,1 GB. Reproduce y perfila antes de decidir dónde intervenir.

- Empieza por abrir el editor, deshacer y actualizar el informe. Localiza copias completas, reconstrucciones de widgets y cálculos repetidos. Procesa por bloques o reutiliza resultados válidos cuando el perfil lo justifique. Conserva selección, cursor, historial, marcas, notas y posición de lectura.
- Mide apertura de PDF, vista previa y exportación. Aprovecha el caché y la invalidación existentes. Comprueba que una edición local y otra que desplaza las páginas posteriores producen el mismo resultado que una maquetación completa. Descarta respuestas obsoletas al editar, cambiar de pestaña, cancelar o cerrar.
- Investiga qué retiene los dibujos del PDF. Prueba liberar o almacenar temporalmente datos ya resueltos sin alterar índices, referencias, numeración, márgenes ni dobles páginas. Si una solución exige rehacer el paginador, mide un prototipo aislado antes de integrarla.
- Mantén PyMuPDF pesado en procesos y los widgets en el hilo de Qt. Respeta las capas de `lnc/`. Al cancelar, limpia temporales y conserva el último archivo válido.

Metas propuestas para 3.000 páginas frente a la base reproducida: reducir al menos un 50 % la mayor pausa al abrir el editor y al deshacer, y un 25 % el pico de memoria de exportación PDF. Investiga cualquier empeoramiento repetible superior al 10 % en libros de 30 y 300 páginas. Si no alcanzas una meta, registra la diferencia, el cuello de botella y el coste de resolverlo. Descarta optimizaciones que deterioren el resultado editorial.

## 2. Cierra las pérdidas de conversión conocidas

La referencia histórica es 234 de 236 casos correctos, 218.857 de 218.864 palabras conservadas y 22 palabras adicionales o repetidas. Reproduce los casos con la misma semilla. Compara siempre el conjunto original por separado de los casos nuevos.

1. Reduce los dos fallos conocidos a ejemplos mínimos. Investiga el OCR que convierte «Ya» en «YAa» y la tabla cuya última fila aparece como recuadro al pasar de página. Añade controles con siglas, nombres propios, recuadros legítimos y tablas contiguas. Evita sustituciones específicas del ejemplo y correcciones silenciosas de texto ambiguo.
2. Localiza las palabras ausentes y adicionales por ruta. Distingue errores del lector de evaluación, del original y de la conversión. Corrige las causas reproducibles. Conserva lectores independientes y los umbrales de evaluación. Repite con otra semilla.
3. Verifica enlaces, notas, columnas, cuadros de texto, láminas, orden de imágenes, estilos y furigana en las rutas compatibles. Examina gráficos y SmartArt de Word. Si extraer el texto duplicaría contenido o falsearía el orden, informa de la limitación en la revisión previa a publicar.
4. Usa copias temporales de las novelas locales disponibles y las herramientas del proyecto para comparar antes y después. Separa libros reales y sintéticos, especialmente escaneos y textos japoneses, chinos y coreanos. Cuando falten muestras reales, declara la cobertura pendiente.

Busca 236/236 en el conjunto histórico sin regresiones por categoría. Si el OCR no permite una lectura fiable, conserva la incertidumbre visible y registra el fallo. No ocultes pérdidas tras una media global.

## 3. Haz que el asistente cumpla lo que anuncia

Revisa juntos `lnc/ventana/assistant.py`, `lnc/ventana/app/settings.py` y `lnc/motor/convert/epub_output.py`.

- El perfil Kobo activa escala de grises y reducción a 1.400 px. El resumen puede omitir ambos efectos. Además, «móvil o tableta» elige Móvil aunque existe Tablet. Comprueba los valores efectivos de cada perfil y diferencia ambos destinos.
- Calcula una sola configuración final para mostrarla y aplicarla. Respeta las elecciones explícitas del usuario, incluso si coinciden con el valor previo y contradicen el perfil. Identifica como personalizado el resultado cuando corresponda. Explica los cambios de color, tamaño, formato y estilo antes de exportar.
- Prueba elegir, volver atrás, cambiar de destino, cancelar, finalizar y reabrir. Compara resumen, ajustes y archivo generado con una ilustración en color. Conserva el diseño original del EPUB salvo elección explícita.
- Recorre en ventana real los flujos principales con teclado, temas claro y oscuro, escalas 100 %, 125 % y 150 %, y una pantalla pequeña. Corrige controles cortados, foco perdido, acciones inaccesibles y errores sin una solución clara. Mantén accesibles las herramientas avanzadas desde el modo sencillo.

## 4. Valida el trabajo editorial de principio a fin

Usa una serie de prueba de dos tomos con nombres ambiguos, alias, honoríficos, glosario, hechos contradictorios y una revelación del segundo tomo. Verifica que los datos futuros nunca entren en la traducción del primero. Comprueba los avisos existentes antes de ampliarlos. Para contradicciones comprobables, muestra ambos pasajes y permite revisar o descartar el aviso. Evita cambiar automáticamente la narración. Usa respuestas simuladas y mantén los libros locales.

Con el mismo proyecto, edita, deshaz, guarda, reabre y exporta. Contrasta el PDF en vivo con el definitivo en saltos de capítulo, viudas y huérfanas, fuentes, notas, ilustraciones y márgenes. Valida EPUB con los controles integrados y EPUBCheck cuando esté disponible. Comprueba DOCX con el lector independiente. Distingue lo verificado, lo estimado y lo que no se pudo comprobar.

## 5. Protege el trabajo y verifica el ejecutable

- En directorios temporales, simula cierre inesperado, disco lleno, destino bloqueado, revisión dañada y cancelación durante una exportación. Verifica recuperación, copias, reapertura de proyectos anteriores e independencia entre pestañas. Nunca escribas junto a las novelas del usuario ni incluyas libros, datos privados o claves en el repositorio.
- Repite ciclos de abrir, editar, comparar y cerrar. Comprueba memoria retenida, procesos huérfanos y archivos bloqueados. Investiga el arranque intermitente de Chromium con registros de tiempo y estado. Evita resolverlo únicamente alargando la espera.
- En el ejecutable final comprueba arranque, asistente, editor, PDF en vivo, comparación de dos PDF, exportación y reapertura. Comprueba instalador y reversión solo en un entorno desechable si está disponible. No publiques versiones ni alteres la instalación del usuario.

## Validación y entrega

Trabaja por cambios pequeños y comprobables. Para cada defecto conserva una prueba que falle antes y pase después, ampliando la existente cuando sea posible. Mantén los bancos largos fuera de la suite rápida. Sigue el orden de entrega de `CLAUDE.md`.

1. Ejecuta únicamente las pruebas nuevas o ampliadas con `& $py test_convert.py --solo` seguido de sus nombres separados por comas. Repite el banco de rendimiento y compara las conversiones. Ejecuta Ruff y `git diff --check`.

```powershell
& $py -m benchmarks.runner run --engine all --level standard --seed 42017 --out "$lab/despues"
& $py -m benchmarks.runner compare --before "$lab/antes" --after "$lab/despues" --out "$lab/comparacion"
```

2. Ejecuta `/build-exe` y verifica el binario. Nunca solapes compilación, pruebas de arranque y suite. Por el alcance transversal, después de compilar ejecuta `& $py test_convert.py --si-hace-falta`. Distingue pruebas ejecutadas de resultados reutilizados. Si corriges código, repite la validación correspondiente y recompila.
3. Entrega en español una tabla con base, resultado, objetivo y evidencia por fase. Incluye fallos abiertos, regresiones, pruebas omitidas y motivos, ubicación del ejecutable y pasos para reproducir las mediciones. Actualiza la documentación afectada. Deja los cambios sin commit, push ni PR hasta recibir autorización.

Empieza ahora por la línea base y continúa con la implementación sin detenerte al presentar el plan. Si falta una muestra, dependencia o entorno, avanza en las fases independientes y deja documentado el bloqueo. Solo marca como cumplido aquello que hayas verificado.
