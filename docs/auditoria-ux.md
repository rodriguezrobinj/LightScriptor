# Auditoría de la interfaz (30 de diciembre de 2026)

Se recorrieron las órdenes de la paleta y sus ventanas con `verificar-ventana`, en claro y oscuro, a 1366 × 768 y con escala del 150 % en
una pantalla pequeña. Regla del encargo: mejorar sin quitar nada ni rediseñar la ventana principal.

## Encontrado y resuelto

| Problema | Solución |
|---|---|
| Quien empieza ve todas las herramientas a la vez | Modo sencillo y modo avanzado, en el menú de espacios y en Opciones |
| Opciones largas, con ajustes técnicos entre los de cada día | En modo sencillo, los ajustes técnicos van tras «Más opciones de esta página (N)» |
| No hay por dónde empezar | «Asistente de inicio…», también desde la presentación y desde Ayuda |
| Los nombres de las herramientas no dicen para qué son | Una frase en la ayuda emergente del menú y en la paleta; las que pueden cambiar o enviar algo lo avisan |
| Unos 45 avisos enseñaban el error de Windows en inglés («Permission denied») | `disk_reason`: qué pasó y qué hacer, en español |
| Una herramienta oculta por el espacio de trabajo no respondía desde la paleta ni la barra rápida | La paleta, la barra y los paneles la ejecutan igual |
| Listas y campos sin nombre para lectores de pantalla | Toman el de su etiqueta; una lista sin etiqueta, el de su ventana |
| Comparar dos PDF ocupaba poco y decía «1 graves» | Ventana más grande, cabecera que no se parte y plurales correctos |

## Modo sencillo y modo avanzado

- El cambio es inmediato, se guarda y se puede deshacer. No toca el libro ni los ajustes.
- Quien ya usaba la aplicación sigue en modo avanzado o en el que tenía («Básico» pasa a «Sencillo»; «Completo», a «Avanzado»).
- El modo sencillo **oculta, no quita**: todo sigue en «Mostrar todas las herramientas», en la paleta y tras «Más opciones».
- Dónde vive: `lnc/ventana/options_table.py` (qué opciones son esenciales), `workspaces.py` (menús y barra) y `texteditor/settings.py` (cinta).

## Decidido no cambiar

- La ventana principal conserva su distribución: es una decisión anterior del usuario.
- «Código HTML» sigue visible en modo sencillo: es la única vía para arreglar algunos EPUB.
