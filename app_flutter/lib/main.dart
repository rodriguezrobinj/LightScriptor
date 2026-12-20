import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';

void main(List<String> args) {
  runApp(LightScriptorApp(initialPdf: args.isNotEmpty ? args.first : null));
}

/// El motor Python (poc/puente.py) como proceso hijo: una línea JSON por petición y por respuesta.
class Bridge {
  Bridge._(this._process) {
    _process.stderr.drain<void>(); // sin vaciarla, los avisos del motor llenan la tubería y Python se bloquea
    _process.stdout.transform(utf8.decoder).transform(const LineSplitter()).listen((line) {
      final reply = jsonDecode(line) as Map<String, dynamic>;
      final waiting = _waiting.removeFirst(); // el motor responde en el orden de las peticiones
      reply['ok'] == true ? waiting.complete(reply) : waiting.completeError(reply['error'] ?? 'Error del motor.');
    });
  }

  final Process _process;
  final Queue<Completer<Map<String, dynamic>>> _waiting = Queue();

  static Future<Bridge> start() async {
    final root = _findRoot();
    final python = '$root${Platform.pathSeparator}.venv${Platform.pathSeparator}Scripts${Platform.pathSeparator}python.exe';
    return Bridge._(await Process.start(python, ['$root${Platform.pathSeparator}poc${Platform.pathSeparator}puente.py']));
  }

  /// Carpeta del repositorio: la primera hacia arriba con poc/puente.py.
  static String _findRoot() {
    for (Directory dir = File(Platform.resolvedExecutable).parent;; dir = dir.parent) {
      if (File('${dir.path}${Platform.pathSeparator}poc${Platform.pathSeparator}puente.py').existsSync()) return dir.path;
      if (dir.parent.path == dir.path) throw StateError('No encuentro poc/puente.py encima del ejecutable.');
    }
  }

  Future<Map<String, dynamic>> ask(Map<String, Object> request) {
    final waiting = Completer<Map<String, dynamic>>();
    _waiting.add(waiting);
    _process.stdin.writeln(jsonEncode(request));
    return waiting.future;
  }

  void close() => _process.kill();
}

class Chapter {
  Chapter(this.title, this.page);
  final String title;
  final int page;
}

class LightScriptorApp extends StatelessWidget {
  const LightScriptorApp({super.key, this.initialPdf});
  final String? initialPdf;

  @override
  Widget build(BuildContext context) {
    const seed = Color(0xFF4F6BED);
    return MaterialApp(
      title: 'LightScriptor (Flutter)',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(colorSchemeSeed: seed, brightness: Brightness.light),
      darkTheme: ThemeData(colorSchemeSeed: seed, brightness: Brightness.dark),
      home: BookPage(initialPdf: initialPdf),
    );
  }
}

class BookPage extends StatefulWidget {
  const BookPage({super.key, this.initialPdf});
  final String? initialPdf;

  @override
  State<BookPage> createState() => _BookPageState();
}

class _BookPageState extends State<BookPage> {
  late final Future<Bridge> _bridge = Bridge.start();
  String _title = 'Ningún libro abierto', _author = '';
  List<Chapter> _chapters = [];
  int? _selected;
  int _page = 0, _pages = 0;
  Image? _image;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    if (widget.initialPdf != null) _open(widget.initialPdf!);
  }

  @override
  void dispose() {
    _bridge.then((bridge) => bridge.close());
    super.dispose();
  }

  /// Corre una orden al motor con el indicador de espera y muestra el error abajo si falla.
  Future<void> _run(Future<void> Function(Bridge bridge) work) async {
    setState(() => _busy = true);
    try {
      await work(await _bridge);
    } catch (error) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$error')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pick() async {
    final files = await FilePicker.pickFiles(type: FileType.custom, allowedExtensions: ['pdf']);
    if (files.isNotEmpty && files.first.path != null) await _open(files.first.path!);
  }

  Future<void> _open(String path) => _run((bridge) async {
        final book = await bridge.ask({'cmd': 'abrir', 'ruta': path});
        setState(() {
          _title = book['titulo'];
          _author = book['autor'];
          _pages = book['paginas'];
          _selected = null;
          _chapters = [for (final c in book['capitulos']) Chapter(c['titulo'], c['pagina'])];
        });
        await _show(bridge, 1);
      });

  Future<void> _show(Bridge bridge, int n) async {
    final page = n.clamp(1, _pages);
    final reply = await bridge.ask({'cmd': 'pagina', 'n': page, 'ancho': 900});
    setState(() {
      _page = page;
      _image = Image.memory(base64Decode(reply['png']), gaplessPlayback: true);
    });
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final text = Theme.of(context).textTheme;
    return Scaffold(
      body: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(children: [
          Row(children: [
            FilledButton.icon(
              onPressed: _busy ? null : _pick,
              icon: const Icon(Icons.file_open_outlined),
              label: const Text('Abrir PDF…'),
            ),
            const SizedBox(width: 16),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(_title, style: text.titleLarge, overflow: TextOverflow.ellipsis),
                if (_author.isNotEmpty) Text(_author, style: text.bodySmall?.copyWith(color: scheme.onSurfaceVariant)),
              ]),
            ),
            if (_busy) const SizedBox(width: 24, height: 24, child: CircularProgressIndicator(strokeWidth: 3)),
          ]),
          const SizedBox(height: 12),
          Expanded(
            child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              SizedBox(
                width: 320,
                child: Card(
                  margin: EdgeInsets.zero,
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Padding(padding: const EdgeInsets.fromLTRB(16, 14, 16, 6), child: Text('Capítulos', style: text.titleSmall)),
                    Expanded(
                      child: ListView.builder(
                        itemCount: _chapters.length,
                        itemBuilder: (context, k) => ListTile(
                          title: Text(_chapters[k].title),
                          trailing: Text('pág. ${_chapters[k].page}', style: text.bodySmall),
                          selected: _selected == k,
                          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                          onTap: () {
                            setState(() => _selected = k);
                            _run((bridge) => _show(bridge, _chapters[k].page));
                          },
                        ),
                      ),
                    ),
                  ]),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Card(
                  margin: EdgeInsets.zero,
                  clipBehavior: Clip.antiAlias,
                  child: Column(children: [
                    Expanded(
                      child: _image == null
                          ? Center(child: Text('Abre un PDF para ver sus páginas', style: text.bodyMedium))
                          : InteractiveViewer(maxScale: 4, child: Padding(padding: const EdgeInsets.all(16), child: _image!)),
                    ),
                    Padding(
                      padding: const EdgeInsets.all(8),
                      child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                        IconButton.outlined(
                          tooltip: 'Página anterior',
                          onPressed: _busy || _page <= 1 ? null : () => _run((bridge) => _show(bridge, _page - 1)),
                          icon: const Icon(Icons.chevron_left),
                        ),
                        SizedBox(width: 130, child: Text(_pages == 0 ? '—' : 'Página $_page de $_pages', textAlign: TextAlign.center)),
                        IconButton.outlined(
                          tooltip: 'Página siguiente',
                          onPressed: _busy || _page >= _pages ? null : () => _run((bridge) => _show(bridge, _page + 1)),
                          icon: const Icon(Icons.chevron_right),
                        ),
                      ]),
                    ),
                  ]),
                ),
              ),
            ]),
          ),
        ]),
      ),
    );
  }
}
