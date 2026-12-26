# Auditoría integral de LightScriptor · 25 de diciembre de 2026

Revisión completa de la aplicación: motores, línea de órdenes, editor, ventana y ejecutable, con corrección inmediata
de cada error encontrado. Rama `fix/auditoria-360`.

## 1. Resultado

| | |
| :--- | :--- |
| Libros reales convertidos | 480 (276 PDF, 179 EPUB, 24 Word y 1 Markdown); uno, un EPUB dañado, no se puede abrir y lo dice |
| Errores sin arreglar | 0 (los límites aceptados están en la sección 6) |
| EPUBCheck, EPUB 3 y EPUB 2 desde PDF y Word | 0 errores en los 301 libros |
| EPUBCheck, EPUB de entrada editado | la app no añade ningún error a los que ya traía el original |
| Suite de pruebas | 1 552 correctas; 4 de Chromium pasaron al repetirlas, tras agotar su tiempo con el equipo cargado |
| Regresión sobre libros de muestra | 23 libros, uno por serie: ningún capítulo perdido, 0 errores de `check_epub` y menos avisos falsos |
| Ruff y pruebas de arquitectura | sin avisos |
| Ejecutable | arranca en 2 s, Chromium responde y no deja procesos. Con ratón y teclado reales: abrir, editar, opciones, informe de calidad, EPUB (0 errores de EPUBCheck), cierre brusco, recuperar el borrador y deshacerlo, con 0 fallos en el registro |

## 2. Cómo se revisó

- **Corpus real.** Se inventariaron todas las novelas del equipo (PDF, EPUB, Word y Markdown), sin documentos
  personales. De cada una se guardó tiempo, memoria máxima, excepciones, `check_epub`, `check_accessibility`, avisos de
  calidad, capítulos, ilustraciones, portada y separadores. Los originales solo se leyeron.
- **Conversiones por libro.** PDF y Word a EPUB 3, EPUB 2 y KEPUB; EPUB a EPUB fiel, EPUB 2 y KEPUB; y de todos a Word,
  web, Markdown y texto. Cada EPUB pasó además EPUBCheck 5.4.0.
- **Comparación de palabras.** El texto de cada salida se comparó con el del libro leído: así salieron las citas, las
  láminas y las notas que se perdían.
- **Ventana y editor.** Recorrido de cada menú, botón y diálogo en tema claro y oscuro, a 1366×728, 1280×680 y
  1093×582, y con el zoom de Windows al 125 y al 150 %. Fotografías revisadas a ojo.
- **Resistencia.** Un «mono» con semilla que pulsa al azar, otro dentro del editor que comprueba el texto tras cada
  paso, seis usuarios ficticios, archivos dañados y combinaciones de opciones al azar.
- **Revisión cruzada.** Cada bloque de cambios lo revisó otro modelo. Cada hallazgo se reprodujo antes de aplicarlo.

## 3. Corpus

| Entrada | Libros | Palabras | Capítulos | Ilustraciones | Excepciones | EPUBCheck, EPUB 3 | EPUBCheck, EPUB 2 |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- | :--- |
| PDF | 276 | 19 730 837 | 7 522 | 3 632 | 0 | 0 errores | 0 errores |
| EPUB | 179 | 12 940 010 | 6 992 | 3 643 | 1 (archivo dañado) | 40 libros, con los errores de su original | 0 errores |
| Word | 24 | 293 159 | 85 | 57 | 0 | 0 errores | 0 errores |
| Markdown | 1 | 19 | 2 | 0 | 0 | 0 errores | 0 errores |

- **Texto.** De 1 651 605 líneas de los PDF, 338 (0,02 %) no se encuentran tal cual en el EPUB. En los cuatro libros con
  más, son las «Palabras del traductor» y los agradecimientos del grupo: la app deja esa sección quitada, o la pone como
  imagen de la página, y se puede devolver. Las conversiones a EPUB 2, KEPUB, Word, web, Markdown y texto no pierden palabras.
- **Avisos de `check_epub`.** Seis PDF tienen un capítulo vacío: su índice apunta a dos títulos seguidos (sección 6).
- **Accesibilidad.** Ningún EPUB hecho desde un PDF tiene avisos.
- **Memoria.** 250 MB de mediana y 689 MB como máximo por libro.
- **CSS de los EPUB.** Al rehacer los 178 que se abren se recuperan 5 659 cursivas, 3 972 negritas y 895
  párrafos centrados o a la derecha que solo estaban en su hoja de estilos, sin cambiar una palabra.

## 4. Errores encontrados y arreglados

Gravedad: **P0** se cierra o pierde trabajo · **P1** resultado equivocado · **P2** lento · **P3** aspecto y uso ·
**P4** detalle. Cada prueba falla sin el arreglo.

### 4.1 Conversión de PDF

| | Qué pasaba | Causa | Prueba |
| :-- | :--- | :--- | :--- |
| P1 | Un PDF que titula cada capítulo «Nombre del libro Chapter N» salía sin capítulos | El título repetido se tomaba por la cabecera de página | `test_chapters_named_after_the_book_are_chapters` |
| P1 | La cita que cierra un tomo, en letra mayor que su rótulo, desaparecía | Bajo un título se omitía todo lo escrito en letra grande; ahora solo lo que repite el título entero | `test_quote_in_larger_type_under_a_title_is_not_dropped` |
| P1 | Láminas de capítulo y retratos de las fichas de personajes, descartados | Toda ilustración en una página de solo título se tomaba por su fondo; ahora solo la que va debajo de la letra | `test_pdf_plate_over_or_beside_its_title_is_kept`, `test_pdf_picture_beside_its_text_is_kept` |
| P1 | La nota a pie a la que nadie llama se perdía | Solo se guardaban las notas con llamada en el mismo capítulo | `test_pdf_page_footnotes_keep_unreferenced_note_in_flow` |
| P1 | Un cómic escaneado salía con más de cien capítulos de letras sueltas y sin páginas | El OCR leía los globos como prosa | `test_scanned_comic_keeps_its_pages_as_pictures` |
| P1 | Un encabezado de cinco líneas dejaba la última en el texto, 279 veces en un libro, y partía párrafos | La última línea caía fuera de la franja del encabezado | `test_tall_running_header_leaves_nothing_in_the_text` |
| P3 | El número de página de una lámina apaisada salía como subtítulo «3» | La franja del pie se medía en proporción a la altura de la lámina, más baja | `test_page_number_under_a_landscape_plate_is_not_a_title` |
| P1 | Un índice dibujado abría un capítulo «Epílogo» falso | El OCR leía una sola etiqueta entre los nombres y se tomaba por la portadilla del capítulo | `test_regression_english_word_numbers_in_card_labels_and_chapter_number` |
| P1 | El separador de escena que abre una página se perdía si el texto que sigue va sombreado | El rectángulo dibujado detrás de la primera línea contaba como una imagen entre los dos | `test_ornament_at_page_top_opens_a_scene` |
| P1 | El adorno que separa escenas se perdía si iba pegado a la línea de arriba: 35 en dos tomos | Todo lo que quedaba a menos de media letra de la línea se tomaba por su subrayado, fuera del alto que fuera | `test_ornament_image_between_paragraphs_is_a_scene_break` |
| P1 | El adorno que caía al pie o arriba de la página no separaba escenas: 10 en 8 tomos | En los márgenes todo se tomaba por cabecera o pie, también la imagen que ya separa escenas en medio de otras páginas | `test_scene_picture_in_the_page_margins_is_a_scene_break` |
| P1 | El «Epílogo» que es una imagen corta no abría capítulo: tres tomos con el epílogo dentro del último capítulo | Una imagen menos de tres veces más ancha que alta se descartaba como adorno sin leerla | `test_title_made_of_images_is_read_with_ocr` |
| P3 | «Ilustraciones» salía dos veces en el índice | Las láminas del principio y el capítulo siguiente tenían el mismo nombre | `test_epub_toc_advanced_configuration` |
| P4 | En una página girada, la lámina quedaba lejos de su párrafo | Las líneas y la imagen se medían en ejes distintos | `test_pdf_prose_starts_in_white_margin_of_illustration` |
| P1 | Pocas líneas al lado de una lámina, bajo una casi entera o en una página girada se perdían | Solo se miraba su altura, y en la página sin girar: se daban por texto del dibujo | `test_pdf_prose_starts_in_white_margin_of_illustration` |

### 4.2 EPUB de entrada, EPUB 2 y KEPUB

| | Qué pasaba | Causa | Prueba |
| :-- | :--- | :--- | :--- |
| P1 | EPUB 2 con subrayado, *furigana* o iconos no pasaba EPUBCheck | Se escribían etiquetas y SVG que ese formato no admite | `test_epub2_formats_inline_text_and_externalizes_separator_icons` |
| P1 | Láminas dentro de un párrafo, iconos y enlaces internos se perdían en EPUB 2, Word y web | Al rehacer el libro solo se miraban las imágenes que ocupan un párrafo | `test_epub_rebuilt_keeps_pictures_in_the_text_and_its_links` |
| P1 | Una cursiva con clase dejaba una etiqueta suelta y el lector no abría el capítulo | Al quitar la clase se quitaba la apertura y no el cierre | `test_epub_rebuilt_keeps_italics_verses_and_foreign_images` |
| P1 | Las cursivas, las negritas y los párrafos centrados que un EPUB marca con una clase de su CSS se perdían en EPUB 2, ómnibus, Word, web y texto con formato: 141 de los 178 EPUB del corpus | El libro nuevo no lleva el CSS del original y solo se miraban las etiquetas `<i>` y `<b>` | `test_epub_rebuilt_keeps_italics_verses_and_foreign_images` |
| P1 | Un reemplazo como `re:^\s+` pegaba la palabra que sigue a una cursiva, y `re:^` repetía el texto nuevo a mitad de frase | `^` y `$` eran los de cada trozo entre etiquetas, no los del párrafo | `test_regex_replacements_keep_entities_groups_and_tags_safe` |
| P1 | Una novela japonesa o inglesa salía declarada como española | El idioma era el de la app o el del archivo, no el del texto | `test_book_language_is_the_one_of_its_text` |
| P1 | Mover o repetir un párrafo dejaba dos anclas iguales | Los `id` se copiaban sin mirar si ya estaban | `test_faithful_move_and_copy_keep_only_original_ids` |
| P1 | Cambiar un dato borraba el subtítulo, otras fechas y los datos de Calibre | Se reescribían todos los metadatos y no solo el cambiado | `test_faithful_rewrites_only_the_data_that_changed` |
| P1 | Portada, índice o notas añadidos a un EPUB 2 no eran válidos | Se escribían como páginas de EPUB 3 | `test_additions_to_an_epub2_are_valid_epub2` |
| P1 | Un EPUB con prefijos en sus etiquetas (`<h:p>`) no se podía cambiar | Las expresiones esperaban etiquetas sin prefijo | `test_faithful_reads_and_patches_prefixed_xhtml` |
| P2 | Una imagen dañada, WebP o TIFF paraba la conversión a EPUB 2 | No se convertía ni se toleraba el fallo | `test_epub_rebuilt_keeps_italics_verses_and_foreign_images` |
| P4 | Un tipo de letra que prohíbe incrustarse iba dentro del EPUB | No se leía su permiso | `test_epub_does_not_embed_restricted_fonts` |

### 4.3 Word, texto, FB2 y Kindle

| | Qué pasaba | Causa | Prueba |
| :-- | :--- | :--- | :--- |
| P1 | Un Word escrito por la app volvía con otros capítulos | Se buscaban títulos por su aspecto, aunque ese Word ya los marca con su estilo | `test_word_written_by_the_app_keeps_its_chapters` |
| P1 | La lista de «Contenido» abría un capítulo por línea | Cada línea parecía un título | `test_docx_and_text_contents_list_and_book_title_do_not_open_chapters` |
| P1 | Un título distinto de su nombre en el índice perdía parte del texto en Word, web y EPUB 2 | Solo se escribía el nombre del índice | `test_heading_that_is_not_its_index_name_reaches_every_format` |
| P1 | Un MOBI con índice impreso perdía los párrafos que iban detrás | No se reconocía dónde acaba el índice | `test_ebook_input_mobi_with_unmatched_printed_toc` |
| P4 | Los enlaces a marcadores de un Word no llevaban a su sitio | El marcador se quedaba sin ancla | `test_docx_links_resolve_only_used_word_bookmarks` |
| P1 | Abrir en el editor un Word con muchos saltos de página daba «Algo falló»; buscar, la portada y las flechas del editor iban a páginas que no existen | Se mezclaban los saltos de página del Word con las páginas de su vista previa | `test_word_with_page_breaks_goes_to_the_page_of_its_preview` |
| P1 | Tras quitar párrafos de un capítulo de un Word, la fila del siguiente enseñaba el recortado; entre párrafos que empiezan igual, buscar iba siempre al primero (también en un EPUB) | La vista previa numera los bloques del análisis, y se buscaba la primera aparición del texto | `test_word_preview_follows_repeated_text_and_edited_chapters` |

### 4.4 Línea de órdenes, lotes, series y ómnibus

| | Qué pasaba | Causa | Prueba |
| :-- | :--- | :--- | :--- |
| **P0** | «lote --formato pdf» con un PDF y un Word del mismo nombre **borraba el PDF original** | La salida se renovaba sin mirar si era de la app | `test_cli_outputs_preserve_originals_with_the_same_name` |
| **P0** | El ómnibus podía guardarse encima de uno de sus tomos | No se comparaba la salida con las entradas | `test_window_omnibus_never_replaces_one_of_its_volumes` |
| **P0** | «Sincronizar» e «Igualar diseño» escribían en un tomo abierto en otra ventana | No se pedía el mismo candado que al abrir | `test_series_sync_holds_the_same_lock_as_an_open_book` |
| P1 | Un tomo heredaba el glosario de uno posterior | El orden de los tomos no se aplicaba al convertir sin abrir | `test_prepare_never_inherits_the_translation_of_a_later_volume` |
| P1 | Al trasladar una revisión, un párrafo nuevo desaparecía | Se tomaba por parte del tramo corregido | `test_review_migration_keeps_new_prose_before_the_next_chapter` |
| P4 | «--formato epub2 --perfil kobo» daba KEPUB | El perfil pisaba lo pedido | `test_cli_explicit_epub_format_overrides_profile_flags` |
| P1 | Un tomo con su EPUB en otra carpeta salía «En curso, sin EPUB», y «Regenerar desfasados» escribía otro al lado | La biblioteca solo miraba junto al libro | `test_volume_status_in_progress_and_not_started` |
| P1 | «Regenerar desfasados» podía escribir encima del EPUB de otro tomo guardado con el mismo nombre | Solo se comparaba el último EPUB de cada uno | `test_start_screen_library_groups_series_and_acts_on_it` |
| P4 | Guardar en un disco desconectado daba un error en inglés | Faltaba ese caso entre los mensajes de disco | `test_worker_disk_errors_are_in_spanish` |

### 4.5 Editor

| | Qué pasaba | Causa | Prueba |
| :-- | :--- | :--- | :--- |
| **P0** | Si OneDrive bloqueaba la revisión, el borrador se borraba al aceptar y se perdía lo escrito | Se daba por guardado sin comprobarlo | `test_editor_draft_stays_when_the_review_cannot_be_saved` |
| **P0** | Lo pegado en la «Hoja web» justo antes de «Aceptar» no llegaba al libro | «Aceptar» no esperaba la respuesta de Chromium | `test_web_paste_right_before_accept_reaches_the_book`, `test_accept_waits_for_a_paste_already_taken_from_the_web` |
| **P0** | Una imagen bloqueada durante el autoguardado dejaba una revisión que se rechazaba al reabrir | El guardado siguiente repetía las anclas ya calculadas | `test_review_anchors_refuse_ambiguous_short_lines_and_build_incrementally` |
| **P0** | «Aceptar» perdía lo escrito en un párrafo copiado más abajo y borrado de su sitio, y Ctrl+Y dejaba de rehacer | Al deshacer, el párrafo recuperaba su bloque del libro como un cambio nuevo, y eso borraba lo que quedaba por rehacer; «Aceptar» recorre ese deshacer para guardarlo | `test_undo_next_to_a_moved_paragraph_keeps_the_redo` |
| P1 | Tras un cierre brusco, lo recuperado llegaba sin nada que deshacer, y al aceptar se borraba el Ctrl+Z que el capítulo traía de otras veces | El borrador se ponía en una hoja nueva, sin el historial de la revisión | `test_editor_draft_keeps_the_undo_of_its_chapter` |
| P1 | Al renombrar un capítulo desde «Contenido» o la lista, el editor perdía el Ctrl+Z que traía de otras veces | El historial se guardaba por el texto del capítulo, título incluido | `test_undo_of_a_chapter_survives_a_new_name` |
| P1 | Un EPUB con un número mal escrito en su CSS (`1.2.3em`) podía impedir abrir un capítulo ya editado | Al repetir el historial se comprobaba el texto como si se acabara de escribir a mano | `test_editor_draft_keeps_the_undo_of_its_chapter` |
| P1 | Dos capítulos con el mismo texto se cambiaban el borrador y el Ctrl+Z | Se identificaban por su texto | `test_editor_draft_keeps_two_chapters_that_end_up_equal`, `test_reopened_undo_belongs_to_its_own_chapter` |
| P1 | Una barra «\|» escrita en una celda partía la tabla | No se protegía al guardar | `test_a_bar_written_in_a_table_cell_stays_in_its_cell` |
| P1 | «Eliminar fila» desde la «Hoja web» quitaba otra fila | Se usaba el cursor de la hoja y no el de la web | `test_web_row_tools_use_the_row_of_the_caret_in_an_html_table` |
| P1 | Tras aceptar un separador con subtítulo o una imagen a un lado, el Ctrl+Z del capítulo se perdía al reabrir el editor | La línea recién puesta y la del libro solo se reconocían iguales sin subtítulo ni alineación | `test_window_editor_undo_after_accepting_a_scene_break_or_picture` |
| P1 | Con «Deshacer de todo el libro», tras deshacer hasta el principio, Ctrl+Y dejaba sin rehacer lo aceptado antes en otro capítulo | Esos pasos no se apuntaban en el orden del libro | `test_book_wide_undo_redoes_what_was_accepted_before` |
| P2 | Con «Deshacer de todo el libro», rehacer desde la «Hoja web» devolvía el párrafo con un estilo propio que ya no existía | La hoja web no seguía el orden de deshacer del libro | `test_websheet_redo_of_the_whole_book_brings_back_a_named_style` |
| P1 | Tras Ctrl+Z, cambiar el tamaño de la letra o pasar a otro capítulo borraba lo que quedaba por rehacer; y tras escribir y cambiar el tamaño, el primer Ctrl+Z no hacía nada a la vista | El margen de los títulos se ponía como un paso nuevo del deshacer | `test_redo_survives_zoom_and_other_chapters` |
| P2 | Lo único que quedaba por rehacer se perdía al aceptar, y rehacer un estilo propio deshecho devolvía una clase sin definir | Qt cuenta 0 pasos por rehacer con uno solo pendiente | `test_accept_keeps_the_only_step_left_to_redo` |
| P2 | Deshacer un paso de otra sesión y escribir otra cosa podía no guardarse en el Ctrl+Z del capítulo | Quedaba el mismo número de pasos que al abrir y se daba por no tocado | `test_accept_keeps_the_only_step_left_to_redo` |
| P2 | Crear un estilo propio, cambiar el tamaño de la letra y pulsar Ctrl+Z quitaba el estilo del párrafo, pero no del libro | El margen de los títulos movía la cuenta de pasos | `test_redo_survives_zoom_and_other_chapters` |
| P3 | «[Ilustración 1]» escrito a mano salía como un separador con el texto de otro párrafo | No se miraba si ese bloque era una ilustración | `test_an_illustration_mark_written_by_hand_stays_as_text` |
| P3 | Pulsar en el panel «Original» el segundo de dos párrafos iguales llevaba al primero | Se tomaba el primero con ese texto en el capítulo | `test_word_preview_follows_repeated_text_and_edited_chapters` |
| P2 | «Código HTML» con «Mostrar cambios» se congelaba más de 100 s en capítulos largos | La comparación crecía con el cuadrado de las líneas | `test_code_view_refresh_keeps_what_each_line_was` |
| P2 | El autoguardado tras «Reemplazar todo» paraba la ventana unos 2 s | Calculaba miles de anclas de una vez; ahora, por tandas | `test_review_anchors_refuse_ambiguous_short_lines_and_build_incrementally` |
| P3 | Lo escrito donde había una ilustración salía en «Mostrar cambios» como la ilustración cambiada, con el nombre de su archivo tachado; y con un separador en su sitio, la ilustración no constaba como quitada | Al reabrir se emparejaban cosas de distinto tipo | `test_window_editor_text_written_over_a_removed_picture_is_new_after_accepting` |
| P3 | La barra de cambio de un título salía como un punto debajo de él | No se contaban los márgenes del párrafo | `test_text_editor_change_bar_sits_beside_its_paragraph` |
| P3 | El subrayado de los avisos caía varias letras más allá | «<Estado>» y los saltos no contaban al medir | `test_editor_sheet_marks_the_right_word_after_emoji` |
| P3 | La «Hoja web» daba un fogonazo blanco en el tema oscuro | El fondo se ponía después de cargar | `test_websheet_page_label_is_not_the_pdf_one` |

### 4.6 Ventana y diálogos

| | Qué pasaba | Causa | Prueba |
| :-- | :--- | :--- | :--- |
| **P0** | «Versiones» abierta perdía las versiones añadidas mientras tanto | Guardaba la lista que leyó al abrirse | `test_window_versions_open_keeps_the_ones_added_meanwhile` |
| **P0** | «Traducir» sobrescribía una traducción guardada que no pudo leer | Un archivo ilegible se trataba como vacío | `test_window_translate_never_overwrites_what_it_could_not_read` |
| P1 | «Arreglar» en el informe de calidad cambiaba otro párrafo | El informe no se ponía al día al cambiar el libro | `test_quality_window_does_not_fix_the_wrong_paragraph` |
| P1 | La portada elegida entre las láminas cambiaba al añadir un párrafo | Se recordaba por su número | `test_window_cover_follows_its_illustration` |
| P1 | La búsqueda e «Ilustraciones» seguían en el libro anterior | No escuchaban el cambio de libro | `test_tools_follow_the_book_when_it_changes` |
| P1 | «Validar con EPUBCheck» decía «cumple el estándar» de un libro con nombre japonés sin haberlo leído | Java no abre nombres fuera de la página de códigos de Windows, y su informe vacío se tomaba por bueno | `test_epubcheck_reads_a_book_with_a_japanese_name` |
| P2 | La ventana casi no respondía mientras se calculaba el informe de calidad (hasta 3,4 s por clic) | El hilo del informe no soltaba el intérprete a tiempo | `test_window_answers_while_a_thread_computes` |
| P2 | Cada sesión que revisó la gramática dejaba un Java de 1 GB abierto | Se cerraba el lanzador y no el proceso que abre | `test_grammar_server_stops_with_the_process_it_launched` |
| P3 | La cinta del editor se montaba al 150 % de zoom y tres ventanas no cabían en la pantalla | Anchos y altos mínimos fijos | `test_text_editor_ribbon_fits_the_screen`, `test_window_dialogs_fit_the_screen` |
| P3 | Al 150 % de zoom, los dos campos de la barra de buscar del editor quedaban en 28 px | Once controles en una sola fila | `test_find_bar_searches_code_view_and_css_panel` |
| P2 | «Opciones del informe…» congelaba la ventana 2 s cada vez | Más de ochenta listas desplegables preparaban su ventana emergente antes de usarla | `test_window_options_new_pages_and_effects` |
| P3 | En «Opciones», apagar el aviso «Construcción incorrecta» apagaba también «Gramática», y al revés | Los dos avisos usaban la misma clave | `test_window_options_new_pages_and_effects` |
| P3 | Al reabrir un libro, dos ilustraciones podían salir con el mismo número de página en la lista | El nombre guardado en la revisión, de un análisis anterior, pisaba el de ahora | `test_window_reviews_illustrations` |
| P3 | Sin libros recientes, las tarjetas del inicio tocaban el borde de abajo | El hueco que las separa se ocultaba con los recientes | `test_window_empty_screen_and_dropped_pdf` |
| P3 | El menú «Herramientas» era más alto que la pantalla | Tenía también lo que es de «Ayuda» | `test_window_support_menu_opens_donation_pages` |
| P3 | «OK», «Cancel», «Copy» y «Paste» en inglés al pedir un nombre y en el menú del botón derecho | No se cargaba la traducción de Qt, que ya iba en el `.exe` | `test_qt_own_texts_are_spanish` |
| P4 | «EPUB listo» decía «54 archivos o reglas sin uso» de un libro recién hecho | Contaba las reglas de la hoja de estilos de la app | `test_epub_unused_window_remembers_selection` |

### 4.7 Calidad, gramática y traducción

| | Qué pasaba | Causa | Prueba |
| :-- | :--- | :--- | :--- |
| P1 | «Arreglar todos» cambiaba el nombre «Lorna» por «Loma» 229 veces | Un solo «lorna» en minúscula le quitaba la condición de nombre | `test_quality_report_ocr_detectors_and_edit_preservation` |
| P1 | «Arreglar todos» quitaba rótulos de la novela («Perspectiva de Nord») como si fueran encabezados | Solo se miraba cuántas veces salían, no dónde | `test_quality_report_explains_previews_and_fixes` |
| P1 | «Habían llegado tres» se proponía cambiar por «había» | Solo se miraba la palabra siguiente, y el participio puede ir más allá | `test_quality_haber_with_delayed_participle` |
| P1 | El glosario no reconocía un término en plural o en minúscula, y se conformaba con un trozo de otra palabra | Comparaba letras y no palabras | `test_translate_glossary_matches_inflected_whole_words` |
| P1 | Pausar la traducción podía perder el lote ya contestado | La espera entre reintentos no se podía cortar | `test_translate_google_cancels_read_and_retry` |
| P3 | «<<Rechazado>>» desaparecía de la vista previa del informe | Se tomaba por una etiqueta | `test_quality_report_explains_previews_and_fixes` |
| P1 | Una novela en inglés o en japonés se llenaba de avisos de las reglas del español (148 908 avisos en 59 libros del corpus; ahora, 6 194) | El informe usaba el idioma declarado y no el del texto | `test_book_language_is_the_one_of_its_text` |

El detalle completo, con los casos menores, está en los mensajes de los commits de la rama.

## 5. Estado por área

| Área | Qué se comprobó | Estado |
| :--- | :--- | :--- |
| Análisis y conversión de PDF (`motor/convert`) | Todos los PDF del corpus, con comparación de palabras | Al día |
| Edición fiel de EPUB (`motor/faithful`) | Todos los EPUB: sin cambios salen idénticos; con cambios, sin errores nuevos | Al día |
| Ilustraciones (`motor/artwork`) | Láminas dobles, repetidas, dañadas, WebP, TIFF y presupuesto de peso | Al día |
| Diseño (`motor/design`) | Estilos, plantillas, `.lnstyle` y hojas para EPUB 3, EPUB 2 y KEPUB | Al día |
| PDF maquetado (`motor/typeset`) | 83 libros, uno por serie (21 163 páginas), con comparación de palabras, y recopilatorios | Al día |
| Exportación (`motor/export`) | Word, web, Markdown y texto de todos los libros, y vuelta del Word a la app | Al día |
| Series (`motor/series`) | Biblioteca, coherencia, canon, regenerar y lotes de varios tomos | Al día |
| Calidad y gramática (`motor/quality`, `motor/grammar`) | Avisos de todos los libros y de sus arreglos de un clic | Al día |
| Traducción (`motor/translate`) | Glosario, pausa, reintentos y guardado, sin enviar texto de las novelas | Al día |
| Línea de órdenes (`sesion`) | `convertir`, `lote`, `calidad` y `omnibus` con PDF y EPUB | Al día |
| Editor | Hoja, código HTML, hoja web, CSS, historial y tablas, con el mono y sus comprobaciones | Al día |
| Ventana y diálogos | Todos los menús y botones, dos temas, tres tamaños y tres zooms | Al día |

## 6. Límites aceptados

Casos que se han visto, se han entendido y se dejan como están, con su motivo:

- **Del archivo original.** Enlaces rotos, capítulos sin texto y HTML no válido que ya traía un EPUB se conservan: la
  edición fiel solo cambia lo que se edita. Un EPUB dañado da un aviso claro en lugar de abrirse a medias.
- **Texto que rodea un retrato.** Si el párrafo sigue por debajo de la imagen, el retrato queda propuesto para quitar:
  ponerlo ahí partiría el párrafo.
- **Encabezado de dos líneas** alineadas una a cada lado sin solaparse: no se ha visto en ningún libro.
- **CSS de un EPUB que se rehace** como EPUB 2 o se exporta: se conservan la cursiva, la negrita y los párrafos centrados o
  a la derecha; los tamaños, los colores y las letras del original no se copian. Tampoco un tramo en redonda dentro de un
  párrafo en cursiva por su clase, que no aparece en ninguno de los 179 EPUB.
- **Mezcla de texto correcto y caracteres rotos** en un mismo párrafo: se avisa, sin arreglo de un clic.
- **Libros de más de 270 000 palabras:** el informe de calidad tarda unos 25 s, en otro proceso.
- **Páginas de un Word.** La columna «Página» y los avisos cuentan los saltos de página del documento; la vista previa
  tiene las suyas, porque Word no guarda dónde acaba cada página.
- **Texto borrado, aceptado y recuperado más tarde con Ctrl+Z.** Vuelve entero al libro, pero como texto nuevo: el panel
  «Original» enseña la página del párrafo anterior y no la suya.
- **Dos párrafos iguales en la misma página del original,** uno de ellos el final de un párrafo que viene de la página
  anterior: pulsar el segundo puede llevar al primero.
- **Hoja de estilos entera.** Si se cambia una regla de la app, «EPUB listo» no cuenta como sin uso ninguna de esa hoja:
  ahí las del usuario no se distinguen. «Archivos sin uso…» las enseña todas.
- **Archivos con el nombre de una salida.** Un `Libro (LNC).txt`, `.md` o `.html` ajeno en la carpeta de salida se
  reemplaza al exportar por la línea de órdenes; un PDF, un EPUB o un Word, no.
- **Dos capítulos idénticos, también en el título,** comparten el Ctrl+Z guardado: al reabrir el editor, solo lo tiene el
  último que se aceptó.
- **Solo el tipo de un título.** Si en el editor se cambia de «Subtítulo» a «Capítulo» sin tocar su texto, el cambio se
  guarda, pero al reabrir el editor Ctrl+Z no lo deshace: se cambia en la columna «Tipo» de la lista.
- **Margen de los títulos con algo por rehacer.** Al cambiar el zoom o el diseño, la hoja lo pone al día con la
  siguiente edición: ponerlo antes borraría lo que queda por rehacer.
- **Título solo dibujado, sin la palabra «Capítulo»** (dos tomos del corpus). El OCR no entiende la letra de esas
  láminas, y poner un título inventado sería peor: las historias quedan unidas, con sus partes como subtítulos. El texto
  está completo y el capítulo se añade a mano.
- **Capítulos vacíos de su propio índice.** Un PDF o un EPUB cuyo índice apunta a dos títulos seguidos conserva los dos.
- **«Capítulo 1» y su nombre como dos títulos del mismo nivel en un Word** salen como dos capítulos: unirlos haría lo
  mismo con dos capítulos cortos de verdad.
- **Dibujos SVG escritos en el propio texto de un EPUB,** no como archivo. El EPUB 3 los conserva; al rehacer el libro
  como EPUB 2 o llevarlo a Word no salen. Ninguno de los 179 EPUB reales los tiene, salvo los separadores de la propia
  aplicación, que sí pasan (como «* * *»).
- **La marca exacta de una ilustración o de un separador que existe,** como `[Separador 12]`, escrita a mano, pone ese
  objeto: en «Código HTML» es la forma de moverlos y copiarlos. La de uno que no existe se guarda como texto, pero al
  reabrir el editor se ve como un recuadro, que se borra entero.
- **Novelas escaneadas:** el OCR de unas 750 páginas tarda cerca de un minuto.

## 7. Rendimiento

Medido en el mismo equipo (i5-7300U, 2 núcleos) sin otra carga, con el Word real de más texto del corpus:

| Acción | Antes | Ahora |
| :--- | ---: | ---: |
| Abrir «Editar texto…» la primera vez | 4,3 s | 2,2 s |
| Volver a abrirlo | 1,7 s | 1,0 s |
| «Reemplazar todo» en el libro | 5,2 s | 1,1 s |
| Clic en la ventana mientras se calcula el informe de calidad | hasta 3,4 s | 65–110 ms |
| «Código HTML» con «Mostrar cambios» en un capítulo de 824 párrafos | más de 100 s | 1,4 s |
| «Opciones» en la página del informe de calidad | 2,0 s | 0,4 s |
| Sangrar todos los párrafos de la hoja | 73 ms | 12 ms |

- La página del original de un párrafo, en un EPUB o un Word, se busca en 0,1 s como mucho (0,01–0,03 s de media),
  también si se quitaron diez mil títulos.
- El informe de calidad de una novela de 120 000 palabras gasta 17 s de procesador, en otro proceso.

## 8. Cómo repetirla

- Suite: `.venv\Scripts\python.exe test_convert.py`.
- Resumen de errores y ventanas que no responden: `.venv\Scripts\python.exe -m lnc.util.registro`.
- Validación oficial de un EPUB: «Validar con EPUBCheck», en la ventana «EPUB listo».
