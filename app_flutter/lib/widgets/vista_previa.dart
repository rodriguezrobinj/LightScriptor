import 'package:material_ui/material_ui.dart';

import '../libro.dart';
import '../puente.dart';

/// Página del original con ◀ ▶ y zoom; el motor la dibuja al ancho pedido, así se ve nítida al acercar.
class PagePreview extends StatelessWidget {
  const PagePreview({super.key, required this.book, required this.say});

  final BookModel book;
  final void Function(String text) say;

  Future<void> _run(Future<void> work) async {
    try {
      await work;
    } on EngineError catch (error) {
      say(error.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: book,
      builder: (context, _) {
        final png = book.png;
        return Column(children: [
          Expanded(
            child: png == null
                ? const Center(child: Text('Sin página que mostrar'))
                // al 100 % la página ocupa el ancho del panel; el zoom la agranda desde ahí
                : LayoutBuilder(
                    builder: (context, space) => SingleChildScrollView(
                      child: SingleChildScrollView(
                        scrollDirection: Axis.horizontal,
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Image.memory(png, gaplessPlayback: true, width: (space.maxWidth - 32) * book.zoom),
                        ),
                      ),
                    ),
                  ),
          ),
          Padding(
            padding: const EdgeInsets.all(8),
            child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
              IconButton(
                tooltip: 'Página anterior',
                onPressed: book.page > 1 ? () => _run(book.showPage(book.page - 1)) : null,
                icon: const Icon(Icons.chevron_left),
              ),
              SizedBox(
                width: 130,
                child: Text(book.pages == 0 ? '—' : 'Página ${book.page} de ${book.pages}', textAlign: TextAlign.center),
              ),
              IconButton(
                tooltip: 'Página siguiente',
                onPressed: book.page < book.pages ? () => _run(book.showPage(book.page + 1)) : null,
                icon: const Icon(Icons.chevron_right),
              ),
              const SizedBox(width: 24),
              IconButton(
                tooltip: 'Alejar',
                onPressed: book.zoom > 0.5 ? () => _run(book.setZoom(book.zoom - 0.25)) : null,
                icon: const Icon(Icons.zoom_out),
              ),
              SizedBox(width: 56, child: Text('${(book.zoom * 100).round()} %', textAlign: TextAlign.center)),
              IconButton(
                tooltip: 'Acercar',
                onPressed: book.zoom < 3 ? () => _run(book.setZoom(book.zoom + 0.25)) : null,
                icon: const Icon(Icons.zoom_in),
              ),
            ]),
          ),
        ]);
      },
    );
  }
}
