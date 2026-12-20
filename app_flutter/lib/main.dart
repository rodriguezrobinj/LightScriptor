import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'libro.dart';
import 'pantallas/inicio.dart';
import 'pantallas/libro.dart';
import 'puente.dart';

void main(List<String> args) => runApp(LightScriptorApp(initialBook: args.isNotEmpty ? args.first : null));

/// La app: arranca el motor detrás de la ventana, que aparece enseguida, y elige pantalla según el libro.
class LightScriptorApp extends StatefulWidget {
  const LightScriptorApp({super.key, this.initialBook, this.startEngine = Puente.start});

  final String? initialBook;
  final Future<Puente> Function() startEngine;

  @override
  State<LightScriptorApp> createState() => _LightScriptorAppState();
}

class _LightScriptorAppState extends State<LightScriptorApp> {
  static const _files = MethodChannel('lightscriptor/archivos'); // el runner C++ manda aquí lo arrastrado
  final _messenger = GlobalKey<ScaffoldMessengerState>();
  BookModel? _book;
  String? _error;

  @override
  void initState() {
    super.initState();
    _files.setMethodCallHandler((call) async {
      if (call.method == 'soltar') _open('${call.arguments}');
    });
    _start(widget.initialBook);
  }

  @override
  void dispose() {
    _files.setMethodCallHandler(null);
    _book?.puente.close(); // el motor guarda la revisión y suelta el candado al cerrarse stdin
    _book?.dispose();
    super.dispose();
  }

  Future<void> _start([String? open]) async {
    final old = _book;
    setState(() {
      _book = null;
      _error = null;
    });
    // tras el fotograma: el ListenableBuilder que lo escucha todavía está montado
    WidgetsBinding.instance.addPostFrameCallback((_) => old?.dispose());
    try {
      final book = BookModel(await widget.startEngine());
      await book.loadOptions();
      if (!mounted) {
        book.puente.close(); // la ventana se cerró mientras arrancaba: el motor no se queda huérfano
        book.dispose();
        return;
      }
      setState(() => _book = book);
      if (open != null) await _open(open);
    } on Exception catch (error) {
      if (mounted) setState(() => _error = '$error');
    }
  }

  Future<void> _open(String path) async {
    final book = _book;
    if (book == null || book.busy) return;
    try {
      await book.openBook(path);
    } on EngineError catch (error) {
      _say(error.message);
    }
  }

  void _say(String text) => _messenger.currentState?.showSnackBar(SnackBar(content: Text(text)));

  @override
  Widget build(BuildContext context) {
    const seed = Color(0xFF4F6BED);
    final book = _book;
    return MaterialApp(
      title: 'LightScriptor Flutter',
      debugShowCheckedModeBanner: false,
      scaffoldMessengerKey: _messenger,
      themeMode: ThemeMode.system, // claro u oscuro según Windows
      theme: ThemeData(colorSchemeSeed: seed, brightness: Brightness.light),
      darkTheme: ThemeData(colorSchemeSeed: seed, brightness: Brightness.dark),
      home: book == null
          ? StartScreen(book: null, error: _error, open: _open, retry: _start)
          : ListenableBuilder(
              listenable: book,
              builder: (context, _) {
                if (book.engineDown) {
                  return Scaffold(
                    body: Center(
                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                        const Text(engineClosed),
                        const SizedBox(height: 12),
                        FilledButton(onPressed: _start, child: const Text('Reiniciar el motor')),
                      ]),
                    ),
                  );
                }
                return book.isOpen
                    ? BookScreen(book: book, open: _open, say: _say)
                    : StartScreen(book: book, error: null, open: _open, retry: _start);
              },
            ),
    );
  }
}
