# LightScriptor · Plan del laboratorio de motores

29 de diciembre de 2026 · Base `78bab7b` (`master`) · Rama `feat/laboratorio-motores`

[Avance y resultados](avance-laboratorio-motores.md) · [Guía de uso](../benchmarks/LEEME.md)

## Objetivo

Medir los motores con libros cuya respuesta se conoce, encontrar errores que nadie ha visto todavía, corregirlos en su causa y
demostrar la mejora con la misma semilla. El laboratorio es una herramienta de desarrollo: no va en el `.exe`, no sale a la red
y no usa novelas privadas.

## Decisiones

- **Un caso es (familia, semilla, número).** Con su identificador se vuelve a generar entero: se guardan números, no archivos.
- **La respuesta sale del generador**, nunca del motor que se evalúa.
- **Cada caso corre en un proceso aparte** con su carpeta, su tope de tiempo y su tope de memoria. Un motor que se cae pierde su
  caso, no la campaña.
- **La línea base se midió antes de tocar un motor** y no se sobrescribe. `--engine-root` mide cualquier otra revisión con el
  mismo laboratorio.
- **Reglas antes que modelos.** Un clasificador solo entra si cumple un criterio escrito antes del ensayo.
- **Lo que avisa a la persona no bloquea.** Un juicio de sentido incierto se enseña para revisar; solo un daño de estructura
  impide aplicar una traducción.

## Fases y criterio de cierre

| Fase | Contenido | Se cierra cuando |
|---|---|---|
| F0 | Aislamiento, inventario, documentos | Árbol propio y registro de dependencias con las otras sesiones |
| F1 | Laboratorio, órdenes, niveles, línea base | Un defecto sembrado sale fallido, el control pasa y el caso se repite por su identificador |
| F2 | Inventario de contenido y primera etapa dañada | Cada daño sembrado se ve, y uno solo no arrastra avisos falsos |
| F3 | Extracción de PDF y párrafos | Familias de tipografía, geometría, escaneo y narración medidas y corregidas |
| F4 | Aprendizaje local | Se puede ver, apagar, olvidar y recuperar; no aprende dos veces ni de lo deshecho |
| F5 | Traducción, gramática y tipografía | Detectores medidos por categoría, con controles sanos |
| F6 | Capítulos | Límites medidos y señales a favor y en contra de los dudosos |
| F7 | OCR | CER y WER por defecto, y preprocesado comparado |
| F8 | Composición de PDF | Extremos sin pérdidas y páginas patrón que no se actualizan solas |
| F9 | EPUB y Word | Ciclos sin deriva, validador interno y EPUBCheck |
| F10 | Recuperación | Fallos inyectados sin perder la última versión buena |
| F11 | Ilustraciones y volumen | Presupuestos fijados antes de medir, por pasos |
| F12 | Clasificadores | Un candidato reproducible comparado con las reglas |

## Metas

Se miden, no se dan por cumplidas. Las fórmulas están en `benchmarks/evaluation/metrics.py`; los denominadores, en cada informe.

| Indicador | Meta |
|---|---:|
| Texto digital limpio recuperado | ≥ 99,9 % |
| Límites de capítulo (F1) | ≥ 99 % |
| Límites de párrafo (F1) | ≥ 98 % |
| Ilustraciones, notas y enlaces conservados | 100 % |
| Omisiones y adiciones detectadas | ≥ 95 % |
| Falsas alarmas en textos sanos | ≤ 2 % |
| EPUB válidos | 100 % |
| Pérdidas silenciosas y fallos de recuperación | 0 |
| Regresiones de rendimiento sin justificar | 0 |

## Volumen

El objetivo del encargo, 92 000 casos, es cobertura progresiva. El nivel `nightly` los reparte entre las familias y se ejecuta
por partes, a petición. Los informes cuentan por separado combinaciones diseñadas, documentos distintos, generados, ejecutados y
aprobados.
