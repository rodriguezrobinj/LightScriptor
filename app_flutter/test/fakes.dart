import 'dart:async';
import 'dart:convert';
import 'dart:io';

/// Respuesta de una orden en las pruebas: el result, o lanza FakeError para responder ok: false.
typedef Handler = Object? Function(Map<String, dynamic> args);

class FakeError {
  FakeError(this.message);
  final String message;
}

/// Motor falso: apunta lo que recibe y responde con handlers; sin handler, la prueba responde con reply().
class FakeProcess implements Process {
  FakeProcess([Map<String, Handler>? handlers]) : handlers = handlers ?? {} {
    final input = StreamController<List<int>>();
    stdin = IOSink(input);
    input.stream.transform(utf8.decoder).transform(const LineSplitter()).listen(_received, onDone: () => stdinClosed = true);
  }

  final Map<String, Handler> handlers;
  final List<Map<String, dynamic>> sent = [];
  final StreamController<List<int>> _out = StreamController();
  final StreamController<List<int>> _err = StreamController();
  final Completer<int> _exit = Completer();
  bool stdinClosed = false;

  @override
  late final IOSink stdin;
  @override
  Stream<List<int>> get stdout => _out.stream;
  @override
  Stream<List<int>> get stderr => _err.stream;
  @override
  Future<int> get exitCode => _exit.future;
  @override
  int get pid => 4242;

  @override
  bool kill([ProcessSignal signal = ProcessSignal.sigterm]) {
    die();
    return true;
  }

  void _received(String line) {
    final request = (jsonDecode(line) as Map).cast<String, dynamic>();
    sent.add(request);
    final handler = handlers[request['cmd']];
    if (handler == null) return;
    try {
      reply({'id': request['id'], 'ok': true, 'result': handler((request['args'] as Map).cast<String, dynamic>())});
    } on FakeError catch (error) {
      reply({'id': request['id'], 'ok': false, 'error': error.message});
    }
  }

  void reply(Map<String, Object?> message) => _out.add(utf8.encode('${jsonEncode(message)}\n'));

  void event(Map<String, Object?> message) => reply(message);

  /// El proceso termina pero stdout aún no se ha vaciado (Dart puede dar exitCode antes que la última línea).
  void exitOnly() {
    if (!_exit.isCompleted) _exit.complete(0);
  }

  /// El motor se cae: se cierran sus tuberías y termina.
  void die() {
    if (_exit.isCompleted) return;
    _out.close();
    _err.close();
    _exit.complete(-1);
  }
}

/// Deja correr las microtareas: las tuberías falsas entregan en ellas.
Future<void> settle() async {
  for (var i = 0; i < 10; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

const onePixelPng =
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';

const sampleRows = <Map<String, Object?>>[
  {'item': '0', 'kind': 'Capítulo', 'title': 'Prólogo', 'reading': '3 min', 'page': 2, 'done': '', 'tip': ''},
  {'item': '5', 'kind': 'Capítulo', 'title': 'Capítulo 1: La torre', 'reading': '12 min', 'page': 4, 'done': '',
   'tip': 'Señales de capítulo: número'},
  {'item': '9', 'kind': 'Subtítulo', 'title': 'Interludio', 'reading': '', 'page': 9, 'done': '', 'tip': ''},
];

Map<String, Object?> sampleBook(String path) => {
      'ruta': path,
      'datos': {'title': 'El Archivista de Lunaria', 'author': 'Autora Demo', 'series': 'Lunaria', 'volume': '1', 'date': ''},
      'portada': null,
      'filas': sampleRows,
      'paginas': 12,
      'movida': false,
      'avisos': <String>[],
      'salida': r'C:\libros\El Archivista de Lunaria 1.epub',
    };

/// Un motor que abre el libro de ejemplo y dibuja páginas de un píxel.
Map<String, Handler> bookHandlers() => {
      'opciones': (_) => {
            'colores': {
              'claro': {'chapter': '', 'subtitle': '#555555', 'cut': '#737373'},
              'oscuro': {'chapter': '', 'subtitle': '#b0b0b8', 'cut': '#96969e'},
            },
            'etiquetas': {'Capítulo': 'chapter', 'Subtítulo': 'subtitle', 'Quitar': 'cut'},
            'atajos': {'c': 'Capítulo', 's': 'Subtítulo', 'q': 'Quitar'},
          },
      'abrir': (args) => sampleBook(args['ruta'] as String),
      'pagina': (_) => {'png': onePixelPng},
      'guardar': (_) => <String, Object?>{},
      'recientes': (_) => {
            'libros': [
              {'ruta': r'C:\libros\Lunaria 1.pdf', 'nombre': 'Lunaria 1.pdf', 'miniatura': null},
            ],
          },
    };
