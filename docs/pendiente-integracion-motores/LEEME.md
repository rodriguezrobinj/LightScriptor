# Integración de los motores editoriales

**Completada el 27 de diciembre de 2026.** Los tres parches ya se aplicaron en `master` tras fusionar las ramas.
Se conservan como referencia histórica. Las instrucciones siguientes corresponden al estado previo a la integración.

Estos cambios están hechos y probados, pero tocan archivos que otra sesión tiene abiertos. No están aplicados en la rama
`feat/motores-editoriales`. Se probaron en una copia de `origin/master` (`bdc1ea5`) con el trabajo de la rama encima.

| Parche | Qué hace | Espera a | Prueba |
|---|---|---|---|
| `1-revision-ventana.patch` | S1 en la ventana: la revisión y las versiones guardan el resumen del libro leído, y una versión de otra edición no se puede restaurar. | Traducción (`lnc/ventana/app/review.py`) | `test_window_versions_belong_to_the_whole_original` |
| `2-ayuda-fecha.patch` | M2: la ayuda del campo «Fecha» dice que también vale AAAA-MM. | Traducción (`lnc/ventana/app/metadata.py`) | Es solo texto |
| `3-muestra-css.patch` | F1/T1: la «Muestra» del panel CSS encuentra la hoja y las imágenes enlazadas con una consulta (`?v=1`). | Tablas del EPUB (`lnc/editor/**`) | `test_css_sample_takes_the_rule_of_the_cursor_and_an_element_of_the_book` |

## Cómo aplicarlos

1. Lleva la rama de los motores a un `master` que ya tenga lo de la otra sesión.
2. `git apply --check docs/pendiente-integracion-motores/<parche>` y, si pasa, `git apply`.
3. Corre la prueba de la tabla con `--solo` y, después, `test_window_series,test_window_previews_and_images,test_sesion`.

Hasta aplicar el primero, una revisión guardada desde la ventana no lleva el resumen y se trata como las de antes: vale si
coinciden el tamaño y el final del archivo.

## Choque conocido

`lnc/sesion/series.py` lo cambian las dos ramas. Git marca un conflicto entre `_master`/`_source`/`apply_design` (motores) y
`to_translate` (traducción), porque se insertan en el mismo sitio. No se contradicen: se conservan las dos partes.
