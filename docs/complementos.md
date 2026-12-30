# Complementos

Un complemento es un programa aparte que añade una cosa a LightScriptor. Se administra en Herramientas → Publicación y proyectos → Complementos → «Administrar complementos…».

| Tipo | Qué añade | Dónde aparece |
|---|---|---|
| `ocr` | Otro lector de escaneos (por ejemplo, PaddleOCR o Manga OCR) | «Escaneo y texto», lista «Leer con…» |
| `translate` | Un traductor | Lista de motores de «Traducir…», pruebas, recetas y línea de comandos |
| `analyse` | Avisos sobre el texto | Informe de calidad |
| `export` | Un formato de salida | «Exportar como» |
| `tool` | Cambios en el texto, que se enseñan antes de aplicarse | Menú «Complementos» |

Hay dos ejemplos que funcionan: [`pandoc`](complementos/pandoc) exporta a ODT y FB2 con un programa externo, y [`repeticiones`](complementos/repeticiones) analiza el texto sin instalar nada. Se instalan con «Desde una carpeta…».

## Confianza y límites del aislamiento

- Un complemento **es un programa de otra persona y corre con tus permisos**. Puede leer tus archivos, usar la red y cambiar lo que tú puedes cambiar. LightScriptor no lo impide: no hay un recinto cerrado. Actívalo solo si te fías de su autor.
- Lo que sí protege el proceso aparte es de los **fallos**: si se cierra, se cuelga o contesta mal, se detiene con sus procesos hijos, el error queda en su ficha y el libro no cambia. A los tres fallos seguidos se desactiva.
- Nada se ejecuta al instalarlo. Hay que activarlo, y si sus archivos cambian después hay que activarlo otra vez.
- LightScriptor solo ejecuta los que están en su carpeta de datos (`complementos/`). **Un libro, un proyecto `.lncproj` o una receta nunca instalan ni ejecutan uno**: como mucho lo nombran, y si falta se avisa.
- No recibe claves ni ajustes. Recibe solo lo que dice su contrato: una imagen, unos textos, el texto del libro o el archivo que tiene que convertir. Las variables de entorno con pinta de clave (`KEY`, `TOKEN`, `SECRET`…) se quitan antes de arrancarlo.
- `network` en su manifiesto es lo que él declara; no se comprueba.

## El manifiesto

Una carpeta con `complemento.json` y su programa. Para repartirlo se comprime en `.zip` y se le cambia la extensión a `.lncomp`.

| Campo | Qué es |
|---|---|
| `id` | De 2 a 40 minúsculas, números y guiones. Instalar otro con el mismo `id` lo sustituye |
| `name`, `version`, `description`, `author`, `license` | Lo que se enseña |
| `kind` | `ocr`, `translate`, `analyse`, `export` o `tool` |
| `contract` | Versión del contrato de ese tipo. Hoy, `1` en todos |
| `run` | El programa, dentro de la carpeta: un `.py` o un `.exe` |
| `timeout` | Segundos que puede tardar cada petición (de 1 a 3600; 120 si no se dice) |
| `network` | `true` si usa la red |
| `formats` | Solo `export`: `[{"ext": ".odt", "name": "OpenDocument"}]` |
| `source` | Solo `export`: lo que quiere recibir, `docx` (si no se dice), `epub` o `html` |

El número del contrato sube cuando una petición o una respuesta deja de valer para los complementos de antes. Uno hecho para otra versión se ve en la lista como «No compatible» y no se puede activar. Los campos nuevos que no rompen nada no suben el número: ignora los que no conozcas.

## Cómo se habla con él

Se le llama con dos rutas, `peticion.json` y `respuesta.json`, en UTF-8. Tiene que escribir la segunda y terminar con el código 0. Lo que imprima va al registro.

Un `.py` corre con el Python de LightScriptor y solo con la biblioteca estándar que la aplicación lleva. Si necesita otras bibliotecas, repártelo como `.exe` o haz que el `.py` llame al Python donde están.

Toda petición trae `contract`, `kind` y `work`, una carpeta temporal donde puede escribir. Cualquier respuesta puede ser `{"error": "…"}`: se le enseña a la persona y no cuenta como fallo.

| Petición | Respuesta |
|---|---|
| Prueba: `{"probe": true}` | `{"message": "…"}` |
| `ocr`: `{"image": ruta de un PNG, "langs": ["jpn"], "vertical": false}` | `{"lines": [{"box": [x0, y0, x1, y1], "text": "…", "sure": 0.93}]}`, en píxeles; `sure` es opcional |
| `translate`: `{"texts": ["…"], "src": "en", "dst": "es"}` | `{"texts": ["…"], "src": "en"}`, tantos como llegaron y en su orden |
| `analyse`: `{"document": {"title", "author", "lang", "paragraphs": [{"id", "kind", "page", "text"}]}}` | `{"issues": [{"id", "level": "Grave", "Revisar" o "Menor", "title", "problem", "solution"}]}` |
| `tool`: como `analyse` | `{"changes": [{"id", "text"}]}`, solo los que cambian |
| `export`: `{"source": ruta, "out": ruta, "ext": ".odt"}` | `{"notes": ["…"]}`, con el archivo ya escrito en `out` |

`kind` es `p` en los párrafos y `heading` en los títulos. El texto lleva sus marcas (`<i>`, `<b>`…): devuélvelas. Un cambio o una traducción que pierda marcas, enlaces o iconos se rechaza.

## Si algo falla

La ficha del complemento guarda el último fallo con lo que imprimió. «Probar» le pide la petición de prueba. «Desactivar» lo saca de todas las listas sin borrarlo; «Quitar…» borra su carpeta. Una receta o un libro que lo usaba avisa de que falta y no sigue con otro motor por su cuenta.
