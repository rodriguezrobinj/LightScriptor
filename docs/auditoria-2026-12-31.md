# Auditoría de LightScriptor · 31 de diciembre de 2026

**Decisión recomendada.** Mantener el flujo de conversión y recuperación. Antes de distribuir otra versión pública, verificar los avisos de licencia en ambos paquetes. Para el próximo ciclo editorial, priorizar la detección de cambios de sentido y los cortes de párrafo. Ningún caso del laboratorio alcanzó su criterio de fallo crítico.

Se revisó el código de `920a209` en Windows 10 x64 con Python 3.14.7, cuatro procesadores lógicos y 33,7 GB de RAM según el laboratorio. Se usaron libros sintéticos y proveedores simulados. El [registro por caso](auditoria-2026-12-31.csv) incluye tiempos, transformaciones, resultados y bloqueos. El ejecutable local se inspeccionó por separado y no se pudo vincular a ese commit.

## Funcionalidad y experiencia de uso

La suite automatizada terminó con **1.865 pruebas correctas y 0 fallos** en 1.154 segundos con cuatro procesos. El laboratorio mide además la calidad editorial frente a resultados esperados y puede detectar limitaciones aunque la suite pase.

La campaña rápida terminó con **262 aprobados, 8 fallidos y 2 bloqueados**. Los 27 casos de conversión recuperaron las 17 678 palabras esperadas, 96 ilustraciones y 30 notas. Pasaron los 52 casos de PDF, 25 de capítulos, 13 de EPUB, 13 de ilustraciones, 8 de maquetación y 20 de recuperación, incluidos cuatro guardados fallidos que conservaron la versión anterior. Son resultados de una muestra controlada. La afirmación «sin pérdida» del README merece acotarse a formatos y propiedades verificados.

Comparé los casos por identificador y huella de contenido con la [campaña estándar del 30 de diciembre](../benchmarks/baselines/2026-12-30-rama-standard/report.json). Los 245 comparables conservaron su estado, incluidos los ocho fallos y los dos bloqueos. Los otros 27 quedan fuera de esa comparación. No hay evidencia de que el último cambio introdujera esos ocho fallos. La campaña histórica también registró problemas de OCR degradado y PDF que esta muestra rápida no reproduce. Conviene repetir la campaña estándar antes de publicar.

### Prioridad alta · Revisión de traducciones

Seis de 33 casos fallaron en las familias `minimos-diseno`, `minimos-reserva` y `sentido`. Entre los 26 pares alterados, ninguno generó un aviso nuevo de los que evalúa el laboratorio. Por ejemplo, «No abrió la puerta» pasó a «Abrió la puerta». Quien solo recorra las filas marcadas puede pasar por alto el cambio. Esto mide el control de calidad local del texto ya traducido. No estima la tasa de error de un proveedor.

Hay dos niveles de aviso. [El evaluador](../benchmarks/evaluation/translation.py#L21) compara daños, fallos y `meaning()`. [El motor](../lnc/motor/translate/meaning.py#L442) reserva señales más débiles para `hints()`, que [la interfaz](../lnc/ventana/translation/rows.py#L333) consulta al seleccionar ciertas filas terminadas. Al comparar los conjuntos de pistas del texto alterado y del correcto aparecieron pistas nuevas en **14 de 26** pares. En 12 no hubo diferencia favorable. Una pista nueva tampoco garantiza un diagnóstico correcto.

**Cambio recomendado.** Añadir un filtro opcional «Posibles cambios de sentido» con recuento y comparación de las dos frases. Mantener la revisión humana sin reintentos de pago automáticos. Medir por separado el aviso fuerte, la pista y las falsas alarmas en texto sano. Conservar la partición de reserva fuera del ajuste de reglas.

### Prioridad media · Párrafos, ortografía y OCR

- En `paragraphs.sangria-francesa.42017.1` hubo cortes adicionales y la puntuación F1 de los límites bajó a 0,903 frente a 1 esperada. Pasaron 45 de 46 casos. Reproducir con sangría francesa y contrastar con listas y diálogo antes de cambiar la heurística. Exigir límites correctos en ambos ejemplos y conservar los 27 casos de conversión.
- En `grammar.errores-sembrados.42017.1`, «La bilbioteca seguía abierta» quedó sin aviso. Pasaron 15 de 16 casos. Verificar qué comprobador se activa en este flujo y añadir una prueba de transposición que conserve nombres propios. Este ejemplo no permite generalizar a todos los correctores.
- OCR aprobó 17 casos. Faltaron los modelos inglés y japonés para otros dos. El paquete incluye español. Mostrar los idiomas disponibles antes de iniciar el trabajo y separar en CI los casos que requieren recursos opcionales.

## Rendimiento

Tiempo de motor en segundos por caso, con dos trabajadores y la suite en paralelo. La carga registrada al comenzar fue del 100 %. Se usa la mediana convencional de los casos ejecutados, excluidos los dos bloqueos, y el máximo observado. El informe interno puede escoger el valor central superior en series pares.

| Motor | Casos ejecutados | Mediana | Máximo |
|---|---:|---:|---:|
| OCR | 17 | 3,061 | 25,436 |
| Maquetación | 8 | 1,922 | 11,745 |
| Conversión | 27 | 0,987 | 8,571 |
| PDF | 52 | 0,361 | 4,619 |
| Capítulos | 25 | 0,283 | 0,698 |
| Párrafos | 46 | 0,210 | 0,981 |
| EPUB | 13 | 0,039 | 0,246 |

El pico máximo informado por un trabajador fue 323,5 MB. No representa el uso total de la interfaz con Chromium. La carpeta compilada local ocupa 478,7 MB en unidades decimales, de los cuales 203,5 MB corresponden a Qt6WebEngineCore.dll. Conviene medir el arranque en frío, la latencia al escribir, el cambio de capítulo y la memoria del conjunto de procesos con libros grandes antes de decidir cambios en Chromium. En OCR, medir por separado reconocimiento y tratamiento de ilustraciones y verificar progreso y cancelación durante una página lenta.

### Repetición individual tras terminar la suite

Los tres casos más lentos volvieron a aprobar. Con `python -m benchmarks.runner replay --case ID`, el tiempo de motor de `ocr.pagina-con-dibujo.42017.0` fue 9,514 s, el de `typeset.extremos.42017.0` fue 4,888 s y el de `conversion.escaneo-epub.42017.0` fue 2,387 s. Una repetición por caso no permite aislar el efecto de la carga y las cachés. Usar varias ejecuciones individuales antes de fijar umbrales.

El caso OCR conservó directamente solo **1 de 3 dibujos**, aunque los tres figuraron como conservados o recuperables. Señalar al usuario qué imágenes necesitan revisión antes de exportar y distinguir ambas métricas en el resumen de calidad.

## Seguridad y privacidad

- **Dependencias.** Ruff 0.14.10 pasó y `pip check` no encontró incompatibilidades. Sin aplicar excepciones, pip-audit 2.9.0 informó de [CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) en Pillow 13.0.0 tanto en los requisitos directos como en los 31 paquetes versionados del entorno. La consulta no indicó versión corregida. El aviso trata de un cierre inesperado en ImageMath. No se observó uso en la aplicación y [el empaquetado](../LightScriptor.spec#L16) excluye los dos módulos afectados. Riesgo residual bajo para este flujo. Mantener visible la excepción de CI, comprobar las exclusiones en cada compilación y retirarla al actualizar. Esta comprobación de paquetes Python no cubre todos los componentes nativos.
- **Distribución.** [El actualizador](../lnc/util/updater.py#L212) exige suma SHA-256 y [la publicación](../.github/workflows/release.yml#L101) genera sumas y atestaciones para etiquetas. El ejecutable local devolvió `NotSigned`. El flujo revisado no muestra firma Authenticode y el actualizador obtiene la suma y el instalador de la misma publicación. Añadir firma del ejecutable y del instalador antes de generar las sumas y verificar el editor previsto al actualizar. [Microsoft explica qué acredita Authenticode](https://learn.microsoft.com/windows-hardware/drivers/install/authenticode). No se comprobó la firma de una descarga pública.
- **Datos.** [Las claves](../lnc/motor/translate/crypto.py) usan DPAPI en Windows. [Plan y presupuesto](../lnc/ventana/translation/plan_view.py#L24) describe el destino del texto, las notas y el glosario. La [guía de traducción](traduccion-operacion.md) advierte de costes y salida del equipo incluso al usar programas locales. Reunir en un aviso accesible los datos enviados por función, el proveedor, el almacenamiento local, la eliminación y los enlaces a políticas de conservación. Comprobar con texto ficticio que cambiar de proveedor actualiza el aviso antes del envío. No se enviaron manuscritos a servicios externos.

### Prioridad alta · Instrucciones de instalación y modo portable

El instalador local de 170,9 MB también devolvió `NotSigned`. Tanto el [README](../README.md#L169) como la [guía portable](../portable/LEEME.txt#L13) indican continuar ante la advertencia de Windows sin pedir una comprobación previa. Sustituir esa instrucción por la comprobación de procedencia de la versión concreta y recomendar detener la instalación si no se puede verificar. Probar las instrucciones en un equipo limpio.

La guía portable presenta la aplicación como conversor exclusivo de PDF y promete que solo escribe fuera de su carpeta la revisión y el EPUB. [Edición PDF](../lnc/sesion/pdf_live.py#L609) y [sincronización](../lnc/ventana/sync.py#L124) usan directorios temporales del sistema por defecto. Distinguir preferencias persistentes, temporales y exportaciones en la guía. Verificar la limpieza tras cancelación y cierre inesperado antes de prometer ausencia de rastros. La creación de temporales no demuestra que queden archivos después del cierre.

## Licencias y derechos de distribución

**Prioridad alta antes de publicar.** El [instalador](../installer/setup.iss#L121) y el [ZIP](../.github/workflows/release.yml#L64) incorporan la licencia principal. Hay textos de fuentes, diccionarios y OCR. En el árbol compilado inspeccionado no se identificó un juego completo de avisos de Qt, PySide y Chromium. El README enumera varias dependencias, pero omite, por ejemplo, mobi 0.4.1 (GPL-3.0-only según sus metadatos) y fontTools (MIT). Esto justifica revisar los artefactos finales y no prueba por sí solo una infracción.

1. Inventariar lo que realmente incluye cada paquete, con versión, licencia elegida, avisos y acceso al código correspondiente. Incluir módulos nativos, diccionarios y dependencias transitivas. Revisar los [requisitos de Qt bajo LGPL](https://www.qt.io/development/open-source-lgpl-obligations) y las [licencias de WebEngine](https://doc.qt.io/qt-6/qtwebengine-licensing.html).
2. Para la vía de descarga, documentar junto a los binarios dónde conseguir la fuente correspondiente a esa versión y los scripts de compilación. Verificar la [sección 6 de AGPLv3](https://choosealicense.com/licenses/agpl-3.0/) y la [licencia del proyecto](../LICENSE). Añadir una comprobación del instalador extraído y el ZIP que falle si falta un aviso requerido.
3. Distinguir los permisos del software de los de cada libro, ilustración y fuente importada. Añadir al flujo de entrega una indicación para revisar derechos de traducción, envío a terceros e incrustación antes de publicar. La jurisdicción, los contratos y los derechos sobre obras concretas quedaron fuera del alcance. Esta revisión técnica no constituye dictamen jurídico.

## Reproducción y límites

Desde la raíz, con el entorno activado y las herramientas de desarrollo fijadas en el proyecto, usar una carpeta nueva para la campaña.

```powershell
python -X utf8 test_convert.py
ruff check .
python -m pip check
pip-audit -r requirements.txt --no-deps --disable-pip
python -X utf8 -m benchmarks.runner run --engine all --level quick --seed 42017 --workers 2 --out "$env:TEMP/lnc-auditoria-nueva"
```

La campaña y pip-audit devolvieron código 1 por los hallazgos descritos. La suite usa Qt sin pantalla y desactiva Chromium. No se realizó una prueba manual completa de accesibilidad, instalación limpia, validación externa con EPUBCheck, proveedores reales ni pruebas de penetración. No se debe interpretar la ausencia de fallos en una muestra como garantía de seguridad o fidelidad universal.
