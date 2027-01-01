# Laboratorio de los motores

Genera libros cuya respuesta se conoce de antemano, los pasa por los motores de LightScriptor y compara. Es una
herramienta de desarrollo: la aplicación no la importa y el `.exe` no la lleva. No sale a la red, no usa claves y no toca
los datos de la aplicación: cada proceso trabaja en una carpeta temporal propia.

Generar y pasar casos **no es entrenar**. Hay cuatro actividades separadas: pruebas deterministas (`evaluation/`), ajuste de
umbrales, entrenamiento con ejemplos etiquetados (`training/`) y evaluación de modelos externos (ninguno hoy).

## Órdenes

La [prueba de escaneos ilustrados](../docs/revision-escaneos-y-distribucion.md) usa dos PDF reales aportados en la línea de órdenes. Se ejecuta aparte de las campañas generadas y no descarga nada.

Desde la raíz del árbol, con el Python del entorno (en un worktree, `../../../.venv/Scripts/python.exe`):

```powershell
$py = "../../../.venv/Scripts/python.exe"
& $py -m benchmarks.runner list --engine pdf --level standard
& $py -m benchmarks.runner run --engine pdf --level quick --seed 42017
& $py -m benchmarks.runner run --engine all --level standard --seed 42017 --resume --out <carpeta>
& $py -m benchmarks.runner replay --case pdf.limpio.42017.6 --reduce
& $py -m benchmarks.runner compare --before <carpeta> --after <carpeta> --out <carpeta>
& $py -m benchmarks.runner run --engine pdf --level comparative --against <árbol de antes>
& $py -m benchmarks.show <carpeta> [texto] [cuántos por familia]
```

| Opción | Para qué |
|---|---|
| `--engine`, `--category`, `--difficulty`, `--seed`, `--cases` | Elegir casos |
| `--engine-root` | Medir los motores de otro árbol (otra revisión) con el mismo laboratorio |
| `--workers`, `--memory-mb`, `--temp`, `--temp-mb`, `--case-timeout`, `--time-limit`, `--keep-mb` | Límites de la campaña |
| `--resume` | Seguir una campaña cortada; se niega si el código del motor ha cambiado |
| `--reduce` | Buscar la versión más corta del caso que falla en lo mismo |

Salida: 0, todo pasó; 1, fallos o regresiones; 2, orden mal escrita; 3, campaña incompleta.

Con `LNC_EPUBCHECK=<ruta de epubcheck.jar>` las familias de EPUB pasan además el validador oficial (Java, unos segundos por libro).

## Niveles

| Nivel | Casos por familia | Uso |
|---|---|---|
| `quick` | 2 | Mirar que todo anda |
| `standard` | 12 | Comparar con la línea base; de 10 a 30 min con 2 procesos |
| `extreme` | 60 | Buscar fallos raros |
| `endurance` | 5, solo volumen | Libros de 500 a 10 000 páginas y hasta 100 000 párrafos |
| `nightly` | Reparte el objetivo de cada área (92 000) | A petición y por partes, con `--resume` y `--time-limit`. No instala nada en Windows |
| `comparative` | 12, en dos árboles | Antes y después |

## Un caso

Su identificador, `motor.familia.semilla.número`, basta para volver a generarlo entero. El informe (`report.html`, `cases.csv`,
`cases.jsonl`, `report.json`) guarda condiciones, lo esperado, lo obtenido, tiempos, memoria y el entorno. Los archivos de los
fallidos quedan en `failures/`.

- **Estados**: aprobado, fallido, omitido, bloqueado (falta algo del equipo, como un idioma de OCR), cancelado y no evaluable.
- **Crítico**: el usuario pierde o duplica contenido sin enterarse.
- **Diseñados**: combinaciones distintas de familia y condiciones. Cambiar solo el texto o la semilla no suma.
- **Distintos**: documentos que no se repiten, por su huella.
- **Intervalos**: Wilson para proporciones de casos; remuestreo por caso para las métricas de dentro (los párrafos de un
  mismo libro no son independientes). Con menos de 30 casos, el informe dice que la muestra es corta; el percentil 95 pide 40.

## Conversiones entre formatos

`--engine conversion` (`evaluation/conversion.py`) convierte un libro conocido y lee la salida con lectores propios
(`evaluation/reading.py`), que no usan los de la aplicación. Por eso un error que comparten su lector y su escritor también se ve.

```powershell
& $py -m benchmarks.runner run --engine conversion --level quick                       # unos dos minutos
& $py -m benchmarks.runner run --engine conversion --category pdf-epub --level standard
& $py -m benchmarks.runner run --engine conversion --category largo --level endurance  # libros grandes
$env:LNC_MUESTRAS = "D:\Novelas;D:\Otras"
& $py -m benchmarks.catalog $env:LNC_MUESTRAS --out <carpeta>/catalogo.json              # qué libros hay y de qué clase
& $py -m benchmarks.runner run --engine conversion --category real --level endurance --cases 60 --case-timeout 200
```

- **Rutas**: PDF, EPUB y DOCX entre sí; `epub-epub-fiel` conserva el diseño del original y las demás lo rehacen con el de la
  aplicación; `escaneo-epub` pasa por OCR; las `vuelta-*` encadenan dos conversiones y miran cada paso.
- **Qué mide**: texto perdido, repetido, cambiado o movido; capítulos, índice y enlaces; ilustraciones y su orden; cursivas y
  negritas; notas; validez del EPUB; páginas, tamaño, tiempo y memoria. De PDF a PDF apunta también las notas de
  «Comparar dos PDF», que informan pero no aprueban ni suspenden: rehacer un libro cambia su aspecto a propósito.
- **`real`** solo lee los libros de `LNC_MUESTRAS`. El informe guarda números y una huella, nunca texto ni títulos. No hay
  respuesta conocida: compara con lo que lee otro lector, y un PDF pierde a propósito cabeceras, folios e índice (se admite un 7 %).
- **Escaneos**: se admite un 3 % de palabras mal leídas, y las tildes de los títulos no cuentan.
- En las pruebas de cada día entra solo una muestra (`test_conversion_lab_sees_what_a_conversion_loses`).

## Añadir una familia

Una función con `@family(motor, nombre, dificultad)` en `evaluation/<motor>.py`: genera con `case.rng`, apunta las condiciones
con `case.pick`/`case.cycle`, llama al motor con `case.engine(...)` y compara con `case.check(...)`. La respuesta sale del
generador, nunca del motor. Si un generador cambia lo que produce con la misma semilla, sube `GENERATOR_VERSION`.

Un fallo se arregla en tres pasos: reproducirlo (`replay --reduce`), corregir la causa con una prueba en `tests/`, y volver a
medir la familia con la misma semilla contra la línea base.

## Líneas base

`baselines/<fecha>-<rama>-<sha>-<nivel>/`. No se sobrescriben: una nueva es otra carpeta. La del 29 de diciembre es de
`master` en `78bab7b`, anterior a cualquier cambio en los motores. La del 30 mide el mismo `master` con el laboratorio ya más estricto
y reproducible: compara con esa. `2026-12-30-rama-standard` es la rama después de los arreglos.

## Entrenamiento

```powershell
& $py -m benchmarks.training.paragraphs prepare  --out <carpeta>
& $py -m benchmarks.training.paragraphs train    --out <carpeta>
& $py -m benchmarks.training.paragraphs evaluate --out <carpeta>
```

¿Abre párrafo esta línea? Umbral calibrado, regresión logística y árbol contra las reglas, con datos sintéticos repartidos por
diseño (entrenamiento, validación, prueba congelada y estilos desconocidos). El criterio para activar un modelo está fijado en
el archivo antes del ensayo. Resultado de la versión 1: **ninguno lo cumple y la aplicación sigue con sus reglas**
(`baselines/training-paragraphs-v1/`). Volver atrás es no hacer nada: la aplicación no lee ningún modelo.

numpy es solo para esto; no es una dependencia de la aplicación.
