import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';

import '../libro.dart';
import '../puente.dart';

const bookFields = [('title', 'Título:'), ('author', 'Autor:'), ('series', 'Serie:'), ('volume', 'Volumen:'), ('date', 'Fecha:')];

/// La portada elegida, en palabras; ["page", n] cuenta desde 0, como la guarda la app Qt.
String describeCover(Object? cover) {
  if (cover is! List || cover.length != 2) return 'Automática';
  return switch (cover[0]) {
    'page' => 'Página ${(cover[1] as num).toInt() + 1} del original',
    'file' => '${cover[1]}'.split(RegExp(r'[\\/]')).last,
    'image' => 'Una ilustración del libro',
    'text' => 'Portada con título',
    _ => 'Automática',
  };
}

/// Panel «Datos del libro»: cada campo se manda al motor al pulsar Intro o al salir de él.
class BookData extends StatefulWidget {
  const BookData({super.key, required this.book, required this.say});

  final BookModel book;
  final void Function(String text) say;

  @override
  State<BookData> createState() => _BookDataState();
}

class _BookDataState extends State<BookData> {
  final _text = {for (final (key, _) in bookFields) key: TextEditingController()};
  final _focus = {for (final (key, _) in bookFields) key: FocusNode()};
  String? _shownBook;

  BookModel get book => widget.book;

  @override
  void initState() {
    super.initState();
    for (final (key, _) in bookFields) {
      _focus[key]!.addListener(() {
        if (!_focus[key]!.hasFocus) _save(key);
      });
    }
    book.addListener(_sync);
    _sync();
  }

  @override
  void dispose() {
    book.removeListener(_sync);
    for (final controller in _text.values) {
      controller.dispose();
    }
    for (final node in _focus.values) {
      node.dispose();
    }
    super.dispose();
  }

  /// Muestra lo que guardó el motor (ya limpio), salvo el campo que se está escribiendo.
  void _sync() {
    final otherBook = _shownBook != book.path;
    for (final (key, _) in bookFields) {
      final value = '${book.fields[key] ?? ''}';
      if (_text[key]!.text != value && (otherBook || !_focus[key]!.hasFocus)) _text[key]!.text = value;
    }
    _shownBook = book.path;
  }

  Future<void> _run(Future<void> work) async {
    try {
      await work;
    } on EngineError catch (error) {
      widget.say(error.message);
    }
  }

  void _save(String key) {
    final value = _text[key]!.text;
    if (book.isOpen && value != '${book.fields[key] ?? ''}') _run(book.saveFields({key: value}));
  }

  Future<void> _coverFile() async {
    final file = await FilePicker.pickFile(
        dialogTitle: 'Imagen de portada', type: FileType.custom, allowedExtensions: ['jpg', 'jpeg', 'png', 'webp']);
    if (file?.path != null) await _run(book.saveFields({}, cover: ['file', file!.path!]));
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return ListenableBuilder(
      listenable: book,
      builder: (context, _) => ListView(padding: const EdgeInsets.all(12), children: [
        Text('Datos del libro', style: text.titleMedium),
        const SizedBox(height: 8),
        for (final (key, label) in bookFields)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Row(children: [
              SizedBox(width: 80, child: Text(label)),
              Expanded(
                child: TextField(
                  controller: _text[key],
                  focusNode: _focus[key],
                  onSubmitted: (_) => _save(key),
                  decoration: InputDecoration(
                    isDense: true,
                    border: const OutlineInputBorder(),
                    hintText: key == 'date' ? 'AAAA-MM-DD' : null,
                    helperText: key == 'date' ? 'El año (AAAA) o la fecha entera (AAAA-MM-DD)' : null,
                  ),
                ),
              ),
            ]),
          ),
        const SizedBox(height: 12),
        Text('Portada', style: text.titleSmall),
        Padding(padding: const EdgeInsets.symmetric(vertical: 6), child: Text(describeCover(book.cover))),
        Wrap(spacing: 8, runSpacing: 8, children: [
          OutlinedButton(
            onPressed: book.pages > 0 ? () => _run(book.saveFields({}, cover: ['page', book.page - 1])) : null,
            child: Text('Página mostrada del original (${book.page})'),
          ),
          OutlinedButton(onPressed: _coverFile, child: const Text('Imagen de un archivo…')),
        ]),
      ]),
    );
  }
}
