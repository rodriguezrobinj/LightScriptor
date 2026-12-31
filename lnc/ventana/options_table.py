"""Tabla de «Opciones»: cada ajuste, una vez, con su página, su control y su ayuda."""
from collections import namedtuple

# Cuánto enseña la aplicación (ajuste «level»). Nada se pierde al cambiar: el sencillo solo quita de la vista
SIMPLE, FULL = "Sencillo", "Avanzado"
LEVELS = {SIMPLE: "Lo necesario para convertir, corregir y generar; lo demás, en «Más opciones» y en la paleta de comandos",
          FULL: "Todas las herramientas y todos los ajustes a la vista"}
BOOK, APP = "El libro", "La aplicación"
CATEGORIES = {BOOK: ("Perfil y formato", "Aspecto", "Texto", "Páginas", "Índice", "Ilustraciones", "PDF"),
              APP: ("Apariencia", "Inicio", "Salida", "Vista previa", "Editor", "Ortografía", "Traducción",
                    "Internet", "Carpeta vigilada", "Informe de calidad")}
Option = namedtuple("Option", "category key kind label help")
SECTION = "section"  # un título dentro de la página, no una opción


def _section(category, label):
    return Option(category, "", SECTION, label, "")


OPTIONS = (
    Option("Perfil y formato", "profile", "choice", "Perfil",
           "Fija las opciones que importan para ese lector: gris, tamaño de imagen, formato Kobo…"),
    Option("Perfil y formato", "epub2", "check", "EPUB 2 (lectores antiguos)", "Para lectores de hace años que no abren EPUB 3."),
    Option("Perfil y formato", "kepub", "check", "Formato Kobo (KEPUB)",
           "El Kobo muestra páginas y estadísticas de lectura; el archivo acaba en .kepub.epub."),
    Option("Perfil y formato", "lang", "language", "Idioma del libro",
           "Decide cómo se parten las palabras, la voz de lectura y los avisos del informe."),
    _section("Aspecto", "Letra y estilo"),
    Option("Aspecto", "epub_style", "choice", "Diseño de EPUB importados",
           "«Original del EPUB» conserva el CSS y HTML originales sin pérdida. "
           "«Estilo de la aplicación» descarta la maqueta original y rehace el EPUB con el estilo, "
           "títulos, separadores e ilustraciones de la aplicación (también decide cómo se abren los EPUB nuevos). "
           "Cada uno recuerda su estilo, su separador, sus páginas y su CSS."),
    Option("Aspecto", "style", "choice", "Estilo",
           "La maqueta del libro: márgenes, sangría, títulos. «Original», con un EPUB: su CSS, sin tocar. También en "
           "la barra de abajo, junto a la vista previa."),
    Option("Aspecto", "font", "choice", "Letra",
           "«Del lector» deja elegir la letra en el lector. Una propia (TTF u OTF), con «Otra…» en la barra de abajo."),
    Option("Aspecto", "separator", "choice", "Separador de escena",
           "Lo que va entre dos escenas. Uno escrito a mano o «Icono propio», en la barra de abajo."),
    Option("Aspecto", "separator_color", "color", "Color de separadores",
           "Color de los separadores de escena (símbolos, iconos SVG y líneas). «Automático» usa el color del texto del lector."),
    _section("Aspecto", "Títulos, notas y recuadros"),
    Option("Aspecto", "title_style", "choice", "Estilo de los títulos",
           "Aspecto de los títulos de capítulo (clásico, moderno, novela ligera, editorial, línea corta, doble línea, "
           "ornamentado, recuadro, cinta…). «Según el estilo» usa el del estilo del libro."),
    Option("Aspecto", "heading_font", "choice", "Letra de los títulos",
           "Los títulos de capítulo con otra letra: Eagle Lake es caligráfica. «Archivo propio» usa el de abajo."),
    Option("Aspecto", "heading_font_file", "file", "Archivo de fuente de títulos", "Un archivo TTF u OTF, para «Archivo propio»."),
    Option("Aspecto", "note_style", "choice", "Llamada de nota", "Cómo se ve el número de la nota en el texto."),
    Option("Aspecto", "box_style", "choice", "Estilo de recuadros",
           "«Pantalla de juego»: fondo negro, brillo azul y letra blanca, como las ventanas de opciones de un juego."),
    Option("Aspecto", "full_page", "check", "Ilustraciones a página completa",
           "Cada ilustración centrada va sola en su página, a pantalla completa y sin márgenes, como en el PDF. "
           "Apple Books, Kobo y Thorium la muestran como página fija; en Kindle llena la pantalla. "
           "Un EPUB importado, solo con «Estilo de la aplicación»."),
    Option("Texto", "typography", "check", "Limpieza tipográfica",
           "Comillas «», puntos suspensivos, raya de diálogo y espacios, al estilo RAE."),
    Option("Texto", "hyphenate", "check", "Partir palabras con guiones (Kindle)",
           "El Kindle apenas parte palabras en español: sin esto el texto justificado queda con huecos."),
    Option("Texto", "indent_all", "check", "Sangría en todos los párrafos",
           "Sangría en la primera línea de todos los párrafos, también tras un título o separador de escena (igual que "
           "en el editor). Desmarcada, ningún párrafo la lleva, salvo los que la pongan con «Sangría» en el editor."),
    Option("Texto", "horizontal", "check", "Texto en horizontal (EPUB japoneses)",
           "Un EPUB japonés escrito en vertical sale de izquierda a derecha, como un libro en español."),
    Option("Texto", "autocase", "check", "Corregir las mayúsculas al abrir si vienen en MAYÚSCULAS",
           "Los títulos escritos todo en mayúsculas pasan a mayúsculas al estilo español."),
    _section("Páginas", "Al principio"),
    Option("Páginas", "credits", "check", "Página de título y créditos",
           "Tras la portada: título, volumen y los créditos por rol, con enlaces. Sus datos, en «Editar datos» → "
           "«Más datos…»."),
    Option("Páginas", "synopsis", "check", "Página de sinopsis",
           "Tras la portada, la sinopsis del libro. **negrita** y *cursiva* en la sinopsis se ven así."),
    Option("Páginas", "logo", "file", "Logo del grupo",
           "Una imagen PNG o JPG en su propia página, tras la página de título. En «Libros nuevos», para todos."),
    _section("Páginas", "Al final"),
    Option("Páginas", "endnotes", "check", "Notas al final del libro",
           "Todas las notas en una página «Notas», con enlace de vuelta. Si no, cada capítulo lleva las suyas al final."),
    _section("Índice", "Qué incluir"),
    Option("Índice", "contents", "check", "Página de índice en el libro",
           "Añade una página con el índice de capítulos tras la portada. También en la barra de abajo."),
    Option("Índice", "toc_title", "editable_choice", "Título de la página",
           "El encabezado de la página de índice (Contenido, Índice, Tabla de contenido…) o el texto que prefieras."),
    Option("Índice", "toc_subtitles", "check", "Subtítulos en la página del índice",
           "Muestra los subtítulos bajo cada capítulo en la página de índice del libro."),
    Option("Índice", "toc_nav_subtitles", "choice", "Índice del lector",
           "Qué niveles lleva el menú de navegación del lector (Kindle, Kobo…): igual que la página, solo capítulos o "
           "capítulos y subtítulos."),
    Option("Índice", "toc_inc_synopsis", "check", "Incluir sinopsis en la página del índice",
           "Añade un enlace a «Sinopsis» si el libro lleva página de sinopsis."),
    Option("Índice", "toc_inc_credits", "check", "Incluir página de título en el índice",
           "Añade un enlace a la página de título y créditos si está activada."),
    Option("Índice", "toc_inc_front_imgs", "check", "Incluir ilustraciones iniciales en el índice",
           "Incluye la sección «Ilustraciones» del principio del tomo en la página de índice."),
    Option("Índice", "toc_inc_notes", "check", "Incluir notas en la página del índice",
           "Añade un enlace a «Notas» si las notas van al final del libro."),
    _section("Índice", "Diseño y subtítulos"),
    Option("Índice", "toc_style", "choice", "Diseño del índice",
           "Aspecto de la página de índice: clásico, novela ligera, editorial, con líneas, numerado, tarjetas, "
           "minimalista o compacto."),
    Option("Índice", "toc_heading_align", "choice", "Alineación del encabezado",
           "Alineación del título de la página de índice: según el diseño, izquierda o centrado."),
    Option("Índice", "toc_sub_layout", "choice", "Disposición de subtítulos",
           "Cómo se ordenan los subtítulos bajo cada capítulo: según el diseño, lista sangrada, con raya (—), con "
           "viñeta (•) o en línea separados por puntos."),
    Option("Índice", "toc_sub_style", "choice", "Estilo de subtítulos",
           "Aspecto del texto de los subtítulos: según el diseño, normal, cursiva, tenue o cursiva y tenue."),
    _section("Índice", "Tiempo de lectura"),
    Option("Índice", "reading", "check", "Minutos de lectura por capítulo",
           "Cuánto se tarda en leer cada capítulo, junto a su título en la página de índice."),
    Option("Índice", "toc_reading_format", "choice", "Formato de los minutos",
           "Cómo se muestran los minutos: junto al título (· 12 min), entre paréntesis o alineados a la derecha."),
    Option("Índice", "toc_reading_total", "check", "Mostrar tiempo total del libro",
           "Muestra la duración estimada de lectura del volumen completo bajo el encabezado del índice."),
    Option("Ilustraciones", "shrink", "check", "Reducir imágenes", "Las imágenes son casi todo el peso del EPUB."),
    Option("Ilustraciones", "shrink_size", "number", "Lado mayor, en píxeles", "Tamaño de las imágenes reducidas."),
    Option("Ilustraciones", "size_budget", "number", "Peso máximo del EPUB, en MB",
           "0, sin límite. Si el libro pesa más, las ilustraciones ceden lo justo: primero las de blanco y negro. El "
           "correo de Kindle admite 50 MB."),
    Option("Ilustraciones", "gray", "check", "Imágenes en gris", "Para lectores de tinta electrónica: pesa menos y se ve igual."),
    Option("Ilustraciones", "trim", "check", "Recortar márgenes blancos de las ilustraciones",
           "Quita el borde blanco que traen algunas ilustraciones escaneadas."),
    _section("PDF", "Página"),
    Option("PDF", "whole_words", "check", "No partir palabras al final de línea",
           "La palabra que no cabe pasa entera a la línea siguiente, sin guion."),
    Option("PDF", "pdf_size", "choice", "Tamaño preferido", "Sale primero en el menú «PDF ▾»."),
    Option("PDF", "pdf_headers", "check", "Cabeceras en cada página",
           "Arriba, el título del libro en las páginas pares y el del capítulo en las impares. No salen donde empieza un "
           "capítulo, ni en la portada, las ilustraciones o las páginas en blanco."),
    Option("PDF", "pdf_notes", "choice", "Notas del traductor",
           "Al pie de la página que las llama, al final de cada capítulo o al final del libro. «Como en el EPUB» sigue "
           "a «Notas al final del libro», de Páginas."),
    _section("PDF", "Para imprimir"),
    Option("PDF", "pdf_mirror", "check", "Márgenes espejo",
           "Más margen del lado del lomo, a la izquierda en las páginas impares y a la derecha en las pares, y el número "
           "en la esquina de fuera. Todas las hojas miden lo mismo, también las de ilustraciones."),
    Option("PDF", "pdf_recto", "check", "Empezar los capítulos en página impar",
           "Como en un libro impreso, a la derecha. Deja una página en blanco cuando hace falta."),
    Option("Apariencia", "level", "choice", "Modo",
           "«Sencillo» enseña lo necesario para convertir, corregir y generar; lo demás queda en «Más opciones», en la paleta de "
           "comandos (Ctrl+Mayús+P) y en «Herramientas» → «Mostrar todas las herramientas». «Avanzado» lo enseña todo. No cambia "
           "ningún libro."),
    _section("Apariencia", "Colores"),
    Option("Apariencia", "theme", "choice", "Tema", "«Sistema» sigue el modo claro u oscuro de Windows."),
    Option("Apariencia", "accent", "choice", "Color de acento",
           "El de los botones principales, la pestaña elegida y lo seleccionado."),
    _section("Apariencia", "Letra"),
    Option("Apariencia", "ui_font", "choice", "Tamaño de la letra de la ventana",
           "Más grande se lee mejor en pantallas pequeñas o con el zoom de Windows bajo."),
    Option("Inicio", "reopen_last", "check", "Abrir los últimos libros al empezar",
           "Al abrir la aplicación, el libro con el que se trabajó la última vez y sus pestañas, sin pasar por «Recientes»."),
    Option("Inicio", "recent_max", "number", "Libros en «Recientes»", "Cuántos recuerda el menú y la pantalla de inicio."),
    Option("Inicio", "check_updates", "check", "Buscar actualizaciones al abrir",
           "Comprueba una vez al día si hay una versión nueva en GitHub y avisa sin interrumpir."),
    Option("Salida", "out_name", "choice", "Nombre del EPUB",
           "El nombre que propone «Generar EPUB»: el del PDF, el título del libro o «Serie - Volumen N»."),
    Option("Salida", "out_folder", "folder", "Carpeta donde guardar",
           "Dónde propone guardar «Generar EPUB». Sin ninguna, junto al PDF."),
    Option("Vista previa", "device", "choice", "Dispositivo al abrir", "Tamaño de página de la vista previa del EPUB."),
    Option("Vista previa", "dark", "check", "Modo oscuro al abrir", "Las vistas previas en claro sobre negro."),
    Option("Vista previa", "web_software", "check", "Dibujar sin la tarjeta gráfica",
           "Para equipos en los que las pestañas «EPUB» y «Hoja web» del editor salen en blanco o parpadean: las dibuja el "
           "procesador, y se desplazan a saltos. Cuenta desde la próxima vez que se abre la aplicación."),
    Option("Editor", "editor_undo", "choice", "Deshacer y rehacer",
           "«Por capítulo»: cada capítulo con su propio deshacer, como hasta ahora. «Todo el libro»: Ctrl+Z deshace "
           "el último cambio, en el capítulo que sea, y lo abre si es otro, como en Word."),
    Option("Editor", "editor_side", "choice", "Pestaña del panel al abrir", "Lo que se ve a la derecha: original, EPUB, hoja web o PDF de salida."),
    Option("Editor", "editor_pdf_auto", "check", "Actualizar vista previa PDF al escribir", "Recompone automáticamente el PDF de salida tras una pausa."),
    Option("Editor", "editor_pdf_debounce", "number", "Espera de vista previa PDF (ms)", "Milisegundos antes de actualizar el PDF (300 a 800 ms)."),
    Option("Editor", "editor_zoom", "number", "Tamaño de la hoja al abrir (%)", "El de la barra de abajo del editor; se puede cambiar mientras se escribe."),
    Option("Editor", "editor_changes", "check", "Mostrar cambios al abrir", "Lo editado, marcado en la hoja desde el principio (Vista → Mostrar cambios)."),
    Option("Editor", "editor_nav", "check", "Panel de navegación al abrir", "Títulos, avisos, comentarios y cambios del capítulo a la izquierda (F9)."),
    Option("Editor", "editor_dark", "check", "Vistas en oscuro",
           "Original, EPUB y hoja web con fondo oscuro y letra clara; las ilustraciones no cambian. Con el tema "
           "oscuro, la hoja web ya lo está."),
    Option("Editor", "editor_spell", "check", "Subrayar las faltas de ortografía",
           "Mientras se escribe, en rojo; el diccionario es de español. Sin esto, «Ortografía…» sigue funcionando."),
    Option("Editor", "editor_resume", "check", "Ofrecer volver a donde lo dejaste",
           "Al abrir el editor en otro capítulo, la barra «Lo dejaste en… · Ir allí»."),
    Option("Ortografía", "spell_caps", "check", "Revisar también las palabras en mayúscula",
           "Sin esto, «Ortografía…» salta las que empiezan en mayúscula: suelen ser nombres propios."),
    Option("Ortografía", "words", "words", "Palabras añadidas al diccionario",
           "Las de «Añadir al diccionario»: valen para este libro y los demás tomos de su serie. Quita la que se "
           "añadió por error."),
    Option("Ortografía", "spell_dict", "file", "Diccionario Hunspell propio (.dic)",
           "Archivo .dic con su .aff al lado (p. ej. español latinoamericano es_MX o inglés en_US). Vacío: español integrado."),
    Option("Ortografía", "grammar", "grammar", "Revisión de gramática",
           "Dónde corre LanguageTool al pulsar «Revisar gramática» en el Informe de calidad. En este equipo es "
           "privado y sin límites; languagetool.org no descarga nada, pero el texto sale del equipo y va más lento."),
    Option("Traducción", "translate", "translate", "Motor, modelo y clave de API",
           "Servicio que traduce e idiomas con los que empieza «Traducir». El modelo y la clave, en «Traducir» → «Motor y claves…»."),
    Option("Internet", "books_key", "secret", "Clave de Google Books",
           "Para «Open Library / Google Books…». Sin clave, Google comparte una cuota diaria entre todos y suele "
           "responder «demasiadas peticiones». La clave es gratis en console.cloud.google.com (API «Books»); se "
           "guarda cifrada en este equipo."),
    Option("Carpeta vigilada", "watch", "folder", "Carpeta vigilada",
           "Mientras la ventana esté abierta, cada libro nuevo que llegue a ella se convierte solo."),
    Option("Informe de calidad", "quality_language", "check",
           "Avisos de lengua (gramática, tildes, concordancia, restos de traducción)",
           "Busca erratas de español, tildes, concordancia y restos de traducción; los avisos esenciales "
           "del libro se revisan siempre."),
    Option("Informe de calidad", "echoes", "check",
           "Avisos de estilo (ecos, muletillas, frases largas…)",
           "Muchos avisos de estilo (ecos, muletillas, adverbios en «-mente», frases largas, voseo/tuteo y "
           "variantes): solo si se piden."),
    Option("Informe de calidad", "quality", "quality", "Avisos",
           "Quita la marca de los que no quieras ver y cambia su gravedad: la nota del informe cuenta más los graves."),
)
# Lo que se guarda por libro y en «Libros nuevos»; font_file es la ruta de la letra propia («Otra…» de la barra)
BOOK_KEYS = tuple(o.key for o in OPTIONS if o.category in CATEGORIES[BOOK] and o.kind != SECTION) + ("font_file",)

# Lo que enseña cada página en el modo sencillo; el resto, tras «Más opciones». Una página sin ninguna se enseña entera
ESSENTIAL = frozenset((
    "profile", "lang", "epub_style", "style", "font", "separator", "title_style", "full_page", "typography", "indent_all",
    "credits", "synopsis", "endnotes", "contents", "toc_title", "toc_style", "toc_subtitles", "shrink", "gray", "pdf_size",
    "pdf_headers", "level", "theme", "accent", "ui_font", "reopen_last", "check_updates", "device", "dark", "editor_side",
    "editor_zoom", "editor_changes", "editor_spell", "words", "grammar", "quality_language", "echoes"))
