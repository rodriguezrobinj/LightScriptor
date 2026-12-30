# Audiolibro

Herramientas → Publicación y proyectos → «Audiolibro…», con un libro abierto. Todo se hace en el equipo: el texto no sale a internet.

1. **Voces.** Elige la del narrador. A cada personaje con diálogos se le puede dar otra, con su velocidad y su tono. Sin voz propia, lo lee el narrador. Quién dice cada frase sale de «Historia y personajes»; «Corregir quién habla…» lleva ahí. Una frase de la que no se está seguro la lee el narrador.
2. **Pronunciación.** Palabras que la voz dice mal y cómo tienen que sonar. El texto del libro no cambia. «Silencios» alarga o acorta las pausas.
3. **Capítulos.** «Grabar todo» trabaja de fondo. Se puede parar, cerrar la aplicación y seguir otro día. Si cambias un párrafo, una voz o una pronunciación, solo se vuelven a grabar esas frases. «Dejar fuera» quita un capítulo del audiolibro, no del libro.
4. **Guardar como.** M4B con capítulos y portada, un MP3 por capítulo con su lista, EPUB 3 con el texto que se ilumina mientras suena, o WAV. Después de escribirlo se vuelve a leer y se comprueba la duración, el orden, la hora de cada capítulo, los datos y la portada.

No se leen las ilustraciones, las tablas, las notas ni los títulos ocultos.

Lo grabado se guarda en la carpeta de datos (`audio/`), sin comprimir: unos 160 MB por hora. «Borrar lo grabado…» la vacía. El reparto y la pronunciación van junto al libro, en `<libro>.lnepub.audio.json`, y viajan en los proyectos portátiles.

## Qué hace falta

| | Para qué | Cómo se instala | Licencia |
|---|---|---|---|
| Voces de Windows | Leer sin instalar nada más | Configuración → Hora e idioma → Voz → Agregar voces | De Microsoft, con Windows |
| [Piper](https://github.com/rhasspy/piper) | Voces neuronales en el equipo | Descomprimir `piper_windows_amd64.zip` y elegir su carpeta | MIT; lleva espeak-ng, GPL 3 |
| [ffmpeg](https://ffmpeg.org) | MP3, M4B y EPUB con audio | `winget install Gyan.FFmpeg` | GPL 3 en esa compilación |

Ninguno va dentro de LightScriptor. Sin ffmpeg se puede grabar y guardar en WAV, y lo grabado sirve cuando se instale.

System.Speech solo ve las voces de escritorio: algunas «naturales» de Windows 11 no salen en la lista. A las voces de Piper no se les puede cambiar el tono.

## Voces de Piper en español

La licencia es la que declara la ficha de cada una en [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) el 2026-12-29. Mírala antes de publicar un audiolibro.

| Voz | País | Tamaño | Licencia de sus grabaciones |
|---|---|---|---|
| `davefx-medium` | España | 63 MB | CC0 |
| `carlfm-medium` | España | 63 MB | Dominio público |
| `sharvard-medium` (dos personas) | España | 77 MB | CC BY 3.0: hay que citar la fuente |
| `ald-medium` y `ald-x_low` | México | 63 y 21 MB | Unlicense |
| `claude-high` | México | 63 MB | Apache 2.0 |
| `daniela-high` | Argentina | 114 MB | CC BY-SA 4.0: hay que citar la fuente y compartir igual |

Cada voz son dos archivos, `.onnx` y `.onnx.json`, y los dos van en la carpeta de Piper o en una de dentro.

## Lo que se comprobó

Con Piper 2023.11.14-2, la voz `ald-x_low`, la voz de Windows «Sabina» y ffmpeg: un libro sintético de dos capítulos con tres voces, en M4B, MP3, WAV y EPUB. EPUBCheck 5.4.0 no da errores ni avisos en el EPUB con audio. No se probó en un lector de audiolibros ni se juzgó la calidad de la locución.
