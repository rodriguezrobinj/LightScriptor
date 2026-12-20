import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';

import '../libro.dart';
import '../puente.dart';
import '../widgets/datos_libro.dart';
import '../widgets/lista_capitulos.dart';
import '../widgets/vista_previa.dart';
import 'inicio.dart';

/// Ventana de trabajo: barra superior, filas a la izquierda, página en el centro, datos a la derecha.
class BookScreen extends StatefulWidget {
  const BookScreen({super.key, required this.book, required this.open, required this.say});

  final BookModel book;
  final void Function(String path) open;
  final void Function(String text) say;

  @override
  State<BookScreen> createState() => _BookScreenState();
}

class _BookScreenState extends State<BookScreen> {
  bool _showData = true;
  List<Map<String, dynamic>> _recent = [];

  BookModel get book => widget.book;

  Future<void> _run(Future<void> Function() work) async {
    try {
      await work();
    } on EngineError catch (error) {
      widget.say(error.message);
    }
  }

  Future<void> _generate() async {
    final source = book.path;
    // sin dispose: el campo sigue montado durante la animación de cierre del diálogo
    final target = TextEditingController(text: book.output);
    final out = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Generar EPUB'),
        content: SizedBox(
          width: 560,
          child: TextField(controller: target, decoration: const InputDecoration(labelText: 'Guardar como')),
        ),
        actions: [
          TextButton(
            onPressed: () async {
              final at = target.text.lastIndexOf(r'\');
              final folder = await FilePicker.pickDirectory(
                  dialogTitle: 'Carpeta del EPUB', initialDirectory: at > 0 ? target.text.substring(0, at) : null);
              if (folder != null && context.mounted) target.text = '${folder.toFilePath(windows: true)}\\${target.text.substring(at + 1)}';
            },
            child: const Text('Carpeta…'),
          ),
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(context, target.text.trim()), child: const Text('Generar')),
        ],
      ),
    );
    // mientras el diálogo estaba abierto pudo abrirse otro libro (arrastrado a la ventana)
    if (out == null || out.isEmpty || !mounted || book.path != source) return;
    final kepub = book.fields['kepub'] == true;
    final name = out.replaceFirst(RegExp(r'(\.kepub)?\.epub$', caseSensitive: false), '') + (kepub ? '.kepub.epub' : '.epub');
    if (File(name).existsSync() && !await _confirm('Ya existe «${name.split(r'\').last}». ¿Reemplazarlo?')) return;
    await _run(() async {
      final result = await book.generate(out);
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('EPUB listo'),
          content: SizedBox(
            width: 560,
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              SelectableText(result.path),
              const SizedBox(height: 12),
              if (result.problems.isEmpty) const Text('Sin problemas.') else ...result.problems.map(Text.new),
            ]),
          ),
          actions: [FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Aceptar'))],
        ),
      );
    });
  }

  Future<bool> _confirm(String question) async =>
      await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          content: Text(question),
          actions: [
            TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancelar')),
            FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Reemplazar')),
          ],
        ),
      ) ??
      false;

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return Scaffold(
      body: ListenableBuilder(
        listenable: book,
        builder: (context, _) => Column(children: [
          Padding(
            padding: const EdgeInsets.all(8),
            child: Row(children: [
              OutlinedButton(
                onPressed: book.busy
                    ? null
                    : () async {
                        final path = await pickBook();
                        if (path != null) widget.open(path);
                      },
                child: const Text('Abrir libro…'),
              ),
              const SizedBox(width: 8),
              MenuAnchor(
                menuChildren: [
                  for (final recent in _recent)
                    MenuItemButton(
                      onPressed: () => widget.open(recent['ruta'] as String),
                      child: Text('${recent['nombre']}'),
                    ),
                ],
                builder: (context, menu, _) => OutlinedButton(
                  onPressed: book.busy
                      ? null
                      : () => _run(() async {
                            final recent = await book.recent();
                            setState(() => _recent = recent);
                            menu.open();
                          }),
                  child: const Text('Recientes'),
                ),
              ),
              const SizedBox(width: 16),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('${book.fields['title'] ?? ''}', style: text.titleMedium, overflow: TextOverflow.ellipsis),
                  Text('${book.fields['author'] ?? ''}', style: text.bodySmall, overflow: TextOverflow.ellipsis),
                ]),
              ),
              if (book.busy) ...[
                SizedBox(width: 160, child: LinearProgressIndicator(value: book.progress)),
                TextButton(onPressed: () => _run(book.cancel), child: const Text('Cancelar')),
              ],
              const SizedBox(width: 8),
              FilledButton(onPressed: book.busy ? null : _generate, child: const Text('Generar EPUB…')),
              const SizedBox(width: 8),
              OutlinedButton(
                onPressed: book.busy ? null : () => _run(book.classic),
                child: const Text('Abrir en LightScriptor clásico'),
              ),
              IconButton(
                tooltip: 'Datos del libro',
                isSelected: _showData,
                onPressed: () => setState(() => _showData = !_showData),
                icon: const Icon(Icons.info_outline),
              ),
            ]),
          ),
          const Divider(height: 1),
          Expanded(
            child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              SizedBox(width: 440, child: ChapterList(book: book, say: widget.say)),
              const VerticalDivider(width: 1),
              Expanded(child: PagePreview(book: book, say: widget.say)),
              if (_showData) ...[
                const VerticalDivider(width: 1),
                SizedBox(width: 340, child: BookData(book: book, say: widget.say)),
              ],
            ]),
          ),
          const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
            child: Align(alignment: Alignment.centerLeft, child: Text(book.status, style: text.bodySmall)),
          ),
        ]),
      ),
    );
  }
}
