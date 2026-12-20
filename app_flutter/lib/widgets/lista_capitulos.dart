import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../libro.dart';
import '../puente.dart';

/// Lista de filas como la de la app Qt: un clic en el tipo pasa al siguiente, sus atajos de una letra,
/// doble clic renombra, Ctrl+Z deshace.
class ChapterList extends StatefulWidget {
  const ChapterList({super.key, required this.book, required this.say});

  final BookModel book;
  final void Function(String text) say;

  @override
  State<ChapterList> createState() => _ChapterListState();
}

class _ChapterListState extends State<ChapterList> {
  final _filter = TextEditingController();
  final _rename = TextEditingController();
  final _focus = FocusNode(debugLabel: 'filas');
  String? _editing;

  BookModel get book => widget.book;

  @override
  void dispose() {
    _filter.dispose();
    _rename.dispose();
    _focus.dispose();
    super.dispose();
  }

  List<BookRow> get _shown {
    final text = _filter.text.trim().toLowerCase();
    return text.isEmpty ? book.rows : [for (final row in book.rows) if (row.title.toLowerCase().contains(text)) row];
  }

  Future<void> _run(Future<void> work) async {
    try {
      await work;
    } on EngineError catch (error) {
      widget.say(error.message);
    }
  }

  KeyEventResult _key(FocusNode node, KeyEvent event) {
    // escribiendo un título, las letras y Ctrl+Z son del campo, no atajos de la lista
    if (_editing != null || (event is! KeyDownEvent && event is! KeyRepeatEvent)) return KeyEventResult.ignored;
    final keyboard = HardwareKeyboard.instance;
    if (keyboard.isControlPressed && event.logicalKey == LogicalKeyboardKey.keyZ) {
      _run(book.undo());
      return KeyEventResult.handled;
    }
    final item = book.selected;
    if (item == null || keyboard.isControlPressed || keyboard.isAltPressed) return KeyEventResult.ignored;
    final down = event.logicalKey == LogicalKeyboardKey.arrowDown;
    if (down || event.logicalKey == LogicalKeyboardKey.arrowUp) {
      final shown = _shown;
      final next = shown.indexWhere((row) => row.item == item) + (down ? 1 : -1);
      if (next >= 0 && next < shown.length) _run(book.select(shown[next].item));
      return KeyEventResult.handled;
    }
    final char = event.character?.toLowerCase();
    if (char != null && book.keys.containsKey(char)) {
      _run(book.shortcut(item, char));
      return KeyEventResult.handled;
    }
    return KeyEventResult.ignored;
  }

  void _startRename(BookRow row) {
    _rename.text = row.title;
    setState(() => _editing = row.item);
  }

  void _endRename(String item, {required bool keep}) {
    if (_editing != item) return; // Intro y el clic fuera llegan los dos: solo cuenta el primero
    setState(() => _editing = null);
    _focus.requestFocus();
    if (keep) _run(book.rename(item, _rename.text));
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return ListenableBuilder(
      listenable: book,
      builder: (context, _) {
        final shown = _shown;
        return Column(children: [
          Padding(
            padding: const EdgeInsets.all(8),
            child: TextField(
              controller: _filter,
              onChanged: (_) => setState(() {}),
              decoration: const InputDecoration(
                hintText: 'Filtrar capítulos por título…',
                prefixIcon: Icon(Icons.search),
                isDense: true,
                border: OutlineInputBorder(),
              ),
            ),
          ),
          DefaultTextStyle(
            style: text.labelMedium!,
            child: const Padding(
              padding: EdgeInsets.symmetric(horizontal: 16, vertical: 4),
              child: Row(children: [
                SizedBox(width: 130, child: Text('Tipo')),
                Expanded(child: Text('Título')),
                SizedBox(width: 64, child: Text('Lectura')),
                SizedBox(width: 56, child: Text('Página', textAlign: TextAlign.end)),
                SizedBox(width: 28, child: Text('✓', textAlign: TextAlign.center)),
              ]),
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: Focus(
              focusNode: _focus,
              onKeyEvent: _key,
              child: ListView.builder(
                itemCount: shown.length,
                itemExtent: 36,
                itemBuilder: (context, index) => _row(context, shown[index]),
              ),
            ),
          ),
        ]);
      },
    );
  }

  Widget _row(BuildContext context, BookRow row) {
    final color = book.colorFor(row.kind, Theme.of(context).brightness == Brightness.dark);
    final scheme = Theme.of(context).colorScheme;
    final title = _editing == row.item
        ? CallbackShortcuts(
            bindings: {const SingleActivator(LogicalKeyboardKey.escape): () => _endRename(row.item, keep: false)},
            child: TextField(
              controller: _rename,
              autofocus: true,
              decoration: const InputDecoration(isDense: true),
              onSubmitted: (_) => _endRename(row.item, keep: true),
              onTapOutside: (_) => _endRename(row.item, keep: true),
            ),
          )
        : Text(row.title, overflow: TextOverflow.ellipsis, style: TextStyle(color: color));
    return Material(
      color: row.item == book.selected ? scheme.secondaryContainer : Colors.transparent,
      child: InkWell(
        key: ValueKey('titulo-${row.item}'),
        onTap: () {
          _focus.requestFocus();
          _run(book.select(row.item));
        },
        onDoubleTap: () => _startRename(row),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 8),
          child: Row(children: [
            SizedBox(
              width: 130,
              child: TextButton(
                key: ValueKey('tipo-${row.item}'),
                style: TextButton.styleFrom(alignment: Alignment.centerLeft, foregroundColor: color),
                onPressed: () {
                  _focus.requestFocus();
                  _run(book.click(row.item));
                },
                child: Text(row.kind, overflow: TextOverflow.ellipsis),
              ),
            ),
            Expanded(child: row.tip.isEmpty || _editing == row.item ? title : Tooltip(message: row.tip, child: title)),
            SizedBox(width: 64, child: Text(row.reading)),
            SizedBox(width: 56, child: Text('${row.page}', textAlign: TextAlign.end)),
            SizedBox(width: 28, child: Text(row.done, textAlign: TextAlign.center)),
          ]),
        ),
      ),
    );
  }
}
