"""Para qué sirve cada herramienta de los menús, en una frase: qué hace, si se puede deshacer y si algo sale del equipo. Sale al parar el
ratón sobre ella y, en la paleta de comandos, junto a la elegida."""

ABOUT = {
    "Informe de calidad": "Busca texto perdido, repetido o mal escrito. Cada aviso dice por qué y propone un arreglo, que se puede deshacer.",
    "Ortografía": "Palabras que no están en el diccionario, con sugerencias. Las de tu serie se añaden una vez.",
    "Reemplazos": "Cambios que se hacen solos en este libro y en los demás tomos de la serie. El original no se toca.",
    "Glosario": "Cómo se escriben los nombres de la serie. El informe avisa de los que no coinciden.",
    "Página de personajes": "Añade una página con los personajes, sin los que aparecen en tomos posteriores.",
    "Ilustraciones": "Cambia, recorta, limpia, traduce o quita ilustraciones, y decide su sitio.",
    "Archivos sin uso": "Lo que el EPUB lleva y ninguna página usa, para quitarlo del EPUB que se genera.",
    "Configurar índice": "Qué capítulos y subtítulos salen en la página de índice, y con qué diseño.",
    "Diseñar plantilla": "Títulos, capitulares, recuadros y letras con la muestra de tu libro, o copiados de un PDF o Word.",
    "Traducir": "Traducción automática con revisión lado a lado. El texto se envía al servicio que elijas, que puede cobrar.",
    "Editor bilingüe": "Tu traducción y su original, párrafo a párrafo, para corregirla o completarla.",
    "Versiones": "Estados guardados de este libro. Se comparan y se puede volver a cualquiera.",
    "Centro de publicación": "Comprueba si el libro está listo para Kindle, Kobo, Apple Books o la imprenta, antes de generarlo.",
    "Guardar copia portátil": "El libro, su revisión y su traducción en un .lncproj, para llevarlo a otro equipo.",
    "Abrir proyecto portátil": "Recupera un .lncproj en una carpeta nueva y abre su libro.",
    "Copias automáticas": "Copias del trabajo de este libro mientras se edita. Volver a una guarda antes lo de ahora.",
    "Estado editorial": "En qué fase va el libro: en traducción, en revisión, publicado… Se ve en la biblioteca.",
    "Gramática avanzada": "Reglas y excepciones de gramática de la serie, sobre lo que encuentra LanguageTool.",
    "Biblia de serie": "Hechos, nombres y relaciones de la serie, con el tomo en que se saben, para no contradecirse ni desvelar nada.",
    "Historia y personajes": "Propone la cronología, las relaciones y cómo habla cada personaje, con su prueba en el texto. Nada se guarda sin aprobarlo.",
    "Audiolibro": "Lee el libro con una voz del equipo y lo guarda en audio por capítulos.",
    "Comparar ediciones": "Diferencias de texto, estructura e ilustraciones entre dos versiones de un libro, en cualquier formato.",
    "Comparar dos PDF": "Qué cambia de un PDF a otro: texto perdido, páginas movidas, letra, márgenes e imágenes, con notas explicadas.",
    "Recetas y automatización": "Una serie de pasos (corregir, dar estilo, exportar) para muchos libros, en una cola que se puede parar.",
    "Sincronización (WebDAV)": "Sube tus revisiones a tu servidor para seguir en otro equipo. Bajar algo encima de un libro siempre se pregunta.",
    "Compartir biblioteca (OPDS)": "Tus EPUB en la red de casa, para bajarlos desde el lector o el móvil.",
    "Lo aprendido de tus correcciones": "Cómo une y separa párrafos cada grupo de traducción, según lo que corregiste. Se puede desactivar u olvidar.",
    "Escaneo y texto": "La página escaneada junto a lo que leyó el OCR, para corregirlo. El PDF no se toca.",
    "Panel de serie": "Todos los tomos de la serie: qué falta, qué avisos tienen y si el diseño coincide.",
    "Libros revisados con esta versión": "Vuelve a analizar los libros recientes sin guardar nada y dice qué cambiaría en cada revisión.",
    "Volumen recopilatorio": "Un solo EPUB con varios tomos, en orden de nombre.",
    "Vigilar una carpeta": "Convierte solo cada libro que llegue a una carpeta, mientras la ventana esté abierta.",
    "PDF anotado con las correcciones": "El PDF de entrada con tus cambios como notas, para enseñarlos al traductor. Es una copia.",
    "Mostrar todas las herramientas": "Pasa al modo avanzado. Se vuelve al sencillo en «Espacio».",
}


def name(text):
    """Nombre de una orden sin su atajo ni «…»."""
    return text.replace("&", "").split("\t")[0].strip().removesuffix("…").strip()


def describe(menu):
    """Pone la ayuda de cada orden de menu y de sus submenús."""
    menu.setToolTipsVisible(True)
    for action in menu.actions():
        if action.menu():
            describe(action.menu())
        elif about := ABOUT.get(name(action.text())):
            action.setToolTip(about)
