import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';

import '../libro.dart';

const bookExtensions = ['pdf', 'epub', 'docx', 'doc', 'txt', 'md', 'markdown', 'html', 'htm'];

/// Elige un libro con los tipos que abre la app Qt; null si se cancela.
Future<String?> pickBook() async {
  final file = await FilePicker.pickFile(dialogTitle: 'Abrir libro', type: FileType.custom, allowedExtensions: bookExtensions);
  return file?.path;
}

/// Pantalla de inicio: «Abrir libro…», los recientes en tarjetas y el arrastre de un archivo.
class StartScreen extends StatefulWidget {
  const StartScreen({super.key, required this.book, required this.error, required this.open, required this.retry});

  final BookModel? book; // null mientras arranca el motor
  final String? error;
  final void Function(String path) open;
  final VoidCallback retry;

  @override
  State<StartScreen> createState() => _StartScreenState();
}

class _StartScreenState extends State<StartScreen> {
  Future<List<Map<String, dynamic>>>? _recent;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _recent ??= widget.book?.recent();
  }

  @override
  void didUpdateWidget(StartScreen old) {
    super.didUpdateWidget(old);
    if (old.book != widget.book) _recent = widget.book?.recent();
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    final book = widget.book;
    return Scaffold(
      body: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('LightScriptor', style: text.headlineMedium),
          const SizedBox(height: 16),
          Row(children: [
            FilledButton.icon(
              onPressed: book == null || book.busy
                  ? null
                  : () async {
                      final path = await pickBook();
                      if (path != null) widget.open(path);
                    },
              icon: const Icon(Icons.file_open_outlined),
              label: const Text('Abrir libro…'),
            ),
            const SizedBox(width: 16),
            if (widget.error != null) ...[
              Flexible(child: Text(widget.error!, style: TextStyle(color: Theme.of(context).colorScheme.error))),
              const SizedBox(width: 8),
              OutlinedButton(onPressed: widget.retry, child: const Text('Reintentar')),
            ] else if (book == null) ...[
              const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)),
              const SizedBox(width: 8),
              const Text('Arrancando el motor…'),
            ] else if (book.busy)
              ListenableBuilder(
                listenable: book,
                builder: (context, _) => Row(children: [
                  SizedBox(width: 200, child: LinearProgressIndicator(value: book.progress)),
                  const SizedBox(width: 8),
                  Text(book.status),
                  TextButton(onPressed: book.cancel, child: const Text('Cancelar')),
                ]),
              ),
          ]),
          const SizedBox(height: 32),
          Text('Recientes', style: text.titleMedium),
          const SizedBox(height: 8),
          Expanded(
            child: FutureBuilder(
              future: _recent,
              builder: (context, snapshot) {
                final books = snapshot.data ?? const [];
                if (books.isEmpty) {
                  return const Text('Arrastra aquí un PDF, EPUB o Word, o pulsa «Abrir libro…».');
                }
                return SingleChildScrollView(
                  child: Wrap(spacing: 12, runSpacing: 12, children: [
                    for (final recent in books) _card(recent),
                  ]),
                );
              },
            ),
          ),
        ]),
      ),
    );
  }

  Widget _card(Map<String, dynamic> recent) {
    final picture = recent['miniatura'] as String?;
    return SizedBox(
      width: 150,
      child: Card(
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: widget.book == null ? null : () => widget.open(recent['ruta'] as String),
          child: Column(children: [
            SizedBox(
              height: 200,
              child: picture == null
                  ? const Center(child: Icon(Icons.menu_book_outlined, size: 48))
                  : Image.memory(base64Decode(picture), fit: BoxFit.cover, width: 150),
            ),
            Padding(
              padding: const EdgeInsets.all(8),
              child: Text('${recent['nombre']}', maxLines: 2, overflow: TextOverflow.ellipsis),
            ),
          ]),
        ),
      ),
    );
  }
}
