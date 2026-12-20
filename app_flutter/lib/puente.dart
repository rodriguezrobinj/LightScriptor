import 'dart:async';
import 'dart:convert';
import 'dart:io';

const engineClosed = 'El motor se cerró.';
const noBook = 'No hay ningún libro abierto.'; // los mismos textos que lnc/puente/server.py
const waitJob = 'Espera a que termine el trabajo en curso.';

/// Error que devuelve el motor, ya en español.
class EngineError implements Exception {
  EngineError(this.message);
  final String message;

  @override
  String toString() => message;
}

/// El motor (lnc/puente) como proceso hijo: una línea JSON por mensaje; las respuestas llegan por id.
class Puente {
  Puente(this._process) {
    _process.stderr.drain<void>().ignore(); // sin vaciarla, la tubería se llena y Python se bloquea
    final drained = Completer<void>();
    _process.stdout.transform(utf8.decoder).transform(const LineSplitter()).listen(_receive,
        onDone: () {
          drained.complete();
          _died();
        },
        onError: (Object _) {}); // una línea rota no tumba la app; el fin de stdout sí cuenta
    // exitCode puede llegar antes de leer la última respuesta: se espera a stdout, salvo que un proceso de
    // trabajo huérfano lo mantenga abierto
    _process.exitCode
        .then((_) => drained.future.timeout(const Duration(seconds: 2), onTimeout: () {}))
        .then((_) => _died());
    _process.stdin.done.catchError((Object _) {}); // escribir a un motor muerto no debe tumbar la app
  }

  final Process _process;
  final Map<int, Completer<Map<String, dynamic>>> _waiting = {};
  final StreamController<Map<String, dynamic>> _events = StreamController.broadcast();
  int _next = 0;
  bool _alive = true;

  bool get alive => _alive;
  Stream<Map<String, dynamic>> get events => _events.stream;

  static Future<Puente> start() async {
    final found = command(Platform.resolvedExecutable, (path) => File(path).existsSync());
    if (found == null) throw EngineError('No se encuentra el motor de LightScriptor.');
    return Puente(await Process.start(found.exe, found.args, workingDirectory: found.dir));
  }

  /// El motor: ..\LightScriptor.exe junto a la carpeta flutter\ o, en desarrollo, el Python del repositorio.
  static ({String exe, List<String> args, String? dir})? command(String flutterExe, bool Function(String path) exists) {
    String parent(String path) {
      final at = path.lastIndexOf(r'\');
      return at <= 0 ? path : path.substring(0, at);
    }

    final here = parent(flutterExe);
    final shipped = '${parent(here)}\\LightScriptor.exe';
    if (exists(shipped)) return (exe: shipped, args: ['--puente'], dir: null);
    for (var dir = here;; dir = parent(dir)) {
      if (exists('$dir\\lnc\\puente\\__init__.py')) {
        return (exe: '$dir\\.venv\\Scripts\\python.exe', args: ['-m', 'lnc.puente'], dir: dir);
      }
      if (parent(dir) == dir) return null;
    }
  }

  /// Manda una orden; el id sirve para «cancelar» y para casar los eventos de progreso.
  ({int id, Future<Map<String, dynamic>> reply}) request(String cmd, [Map<String, Object?> args = const {}]) {
    final id = ++_next;
    final waiting = Completer<Map<String, dynamic>>();
    if (!_alive) {
      waiting.completeError(EngineError(engineClosed));
      return (id: id, reply: waiting.future);
    }
    _waiting[id] = waiting;
    _process.stdin.add(utf8.encode('${jsonEncode({'id': id, 'cmd': cmd, 'args': args})}\n'));
    return (id: id, reply: waiting.future);
  }

  Future<Map<String, dynamic>> ask(String cmd, [Map<String, Object?> args = const {}]) => request(cmd, args).reply;

  void _receive(String line) {
    final Map<String, dynamic> message;
    try {
      message = (jsonDecode(line) as Map).cast<String, dynamic>();
    } catch (_) {
      return; // una línea rota no es una respuesta: el motor sigue
    }
    if (message.containsKey('evento')) {
      _events.add(message);
      return;
    }
    final waiting = _waiting.remove(message['id']);
    if (waiting == null) return;
    if (message['ok'] == true) {
      waiting.complete(((message['result'] as Map?) ?? const {}).cast<String, dynamic>());
    } else {
      waiting.completeError(EngineError('${message['error'] ?? 'Error del motor.'}'));
    }
  }

  void _died() {
    if (!_alive) return;
    _alive = false;
    for (final waiting in _waiting.values) {
      waiting.completeError(EngineError(engineClosed));
    }
    _waiting.clear();
    _events.add({'evento': 'cerrado'});
  }

  /// Cierra stdin: el motor cancela lo que corre, guarda la revisión, suelta el candado y termina.
  Future<void> close() async {
    await _process.stdin.close().catchError((Object _) {});
    await _process.exitCode.timeout(const Duration(seconds: 40), onTimeout: () {
      _process.kill();
      return -1;
    });
  }
}
