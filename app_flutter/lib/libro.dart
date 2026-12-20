import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' show Color;

import 'package:flutter/foundation.dart';

import 'puente.dart';

const pageWidth = 900; // ancho en píxeles de la página al 100 %

/// Una fila de la lista, como la da Session.row_list en el motor.
class BookRow {
  BookRow.fromJson(Map<String, dynamic> json)
      : item = json['item'] as String,
        kind = json['kind'] as String,
        title = json['title'] as String,
        reading = json['reading'] as String? ?? '',
        page = (json['page'] as num?)?.toInt() ?? 1,
        done = json['done'] == true ? '✓' : (json['done'] is String ? json['done'] as String : ''),
        tip = json['tip'] as String? ?? '';

  final String item, kind, title, reading, done, tip;
  final int page;
}

typedef Launcher = Future<Object?> Function(String exe, List<String> args);

Future<Object?> _detached(String exe, List<String> args) => Process.start(exe, args, mode: ProcessStartMode.detached);

/// El libro abierto: lo único que habla con el motor. Los widgets lo leen con ListenableBuilder.
class BookModel extends ChangeNotifier {
  BookModel(this.puente, {Launcher? launch}) : _launch = launch ?? _detached {
    _events = puente.events.listen(_event);
  }

  final Puente puente;
  final Launcher _launch;
  late final StreamSubscription<Map<String, dynamic>> _events;

  String? path;
  List<BookRow> rows = [];
  Map<String, dynamic> fields = {};
  Object? cover;
  int pages = 0, page = 1;
  double zoom = 1;
  Uint8List? png;
  String output = '', status = '';
  String? selected;
  int? jobId; // abrir o generar en curso, para «Cancelar» y el progreso
  double? progress;
  bool engineDown = false;
  Map<String, String> keys = {}, _tags = {}, _light = {}, _dark = {};
  int _pageAsk = 0;
  bool _opening = false, _disposed = false;

  bool get isOpen => path != null;
  bool get busy => jobId != null;

  /// Ya no se notifica tras dispose: una respuesta tardía del motor llega cuando la ventana ya se cerró.
  @override
  void notifyListeners() {
    if (!_disposed) super.notifyListeners();
  }

  void _oneJob() {
    if (busy) throw EngineError(waitJob);
  }

  Future<void> loadOptions() async {
    final options = await puente.ask('opciones');
    final colors = (options['colores'] as Map).cast<String, dynamic>();
    _light = (colors['claro'] as Map).cast<String, String>();
    _dark = (colors['oscuro'] as Map).cast<String, String>();
    _tags = (options['etiquetas'] as Map).cast<String, String>();
    keys = (options['atajos'] as Map).cast<String, String>();
  }

  /// Color del texto de una fila (KINDS del motor); null = el del tema, como «Capítulo» en Qt.
  Color? colorFor(String kind, bool dark) {
    final hex = (dark ? _dark : _light)[_tags[kind]] ?? '';
    return hex.length == 7 ? Color(int.parse(hex.substring(1), radix: 16) | 0xFF000000) : null;
  }

  Future<List<Map<String, dynamic>>> recent() async =>
      [for (final book in (await puente.ask('recientes'))['libros'] as List) (book as Map).cast<String, dynamic>()];

  Future<void> openBook(String file) async {
    _oneJob();
    final request = puente.request('abrir', {'ruta': file});
    _opening = true; // mientras, el motor puede tener ya el libro nuevo: las filas del anterior no se tocan
    _startJob(request.id, 'Abriendo ${file.split(RegExp(r'[\\/]')).last}…');
    try {
      _load(await request.reply);
    } on EngineError {
      status = '';
      if (isOpen && !await _stillOpen()) _clear(); // el motor suelta el libro anterior al tomar el nuevo
      rethrow;
    } finally {
      _opening = false;
      _endJob(request.id);
    }
    await showPage(1);
  }

  Future<bool> _stillOpen() async {
    try {
      await puente.ask('guardar');
      return true;
    } on EngineError catch (error) {
      return error.message != noBook; // un guardado que falla no significa que el libro se cerrara
    }
  }

  void _load(Map<String, dynamic> book) {
    path = book['ruta'] as String;
    fields = (book['datos'] as Map).cast<String, dynamic>();
    cover = book['portada'];
    rows = [for (final row in book['filas'] as List) BookRow.fromJson((row as Map).cast<String, dynamic>())];
    pages = (book['paginas'] as num?)?.toInt() ?? 0;
    output = book['salida'] as String? ?? '';
    selected = null;
    page = 1;
    png = null;
    status = [
      if (book['movida'] == true) 'La revisión se trasladó desde otro análisis del libro.',
      for (final note in book['avisos'] as List? ?? const []) '$note',
    ].join(' · ');
  }

  void _clear() {
    path = selected = null;
    rows = [];
    fields = {};
    cover = png = null;
    pages = 0;
    page = 1;
    output = status = '';
    notifyListeners();
  }

  void _startJob(int id, String text) {
    jobId = id;
    progress = null;
    status = text;
    notifyListeners();
  }

  void _endJob(int id) {
    if (jobId != id) return; // otro trabajo ya ocupa su sitio
    jobId = null;
    progress = null;
    notifyListeners();
  }

  Future<void> cancel() async {
    final id = jobId;
    if (id != null) await puente.ask('cancelar', {'id': id});
  }

  void _event(Map<String, dynamic> event) {
    switch (event['evento']) {
      case 'progreso' when event['id'] == jobId:
        final total = (event['total'] as num?) ?? 0;
        progress = total > 0 ? ((event['hecho'] as num) / total).clamp(0.0, 1.0).toDouble() : null;
      case 'aviso' || 'estado':
        status = '${event['texto'] ?? ''}';
      case 'cerrado':
        engineDown = true;
        jobId = null;
        progress = null;
      default:
        return;
    }
    notifyListeners();
  }

  /// Pide la página n; si mientras tanto se pidió otra, esta respuesta ya no se muestra.
  Future<void> showPage(int n) async {
    if (pages == 0) return;
    final wanted = n.clamp(1, pages);
    final ask = ++_pageAsk;
    page = wanted;
    notifyListeners();
    final reply = await puente.ask('pagina', {'n': wanted, 'ancho': (pageWidth * zoom).round()});
    if (ask != _pageAsk) return;
    png = base64Decode(reply['png'] as String);
    notifyListeners();
  }

  Future<void> setZoom(double value) {
    zoom = value.clamp(0.5, 3.0);
    return showPage(page);
  }

  Future<void> select(String item) async {
    if (_opening) return;
    selected = item;
    notifyListeners();
    for (final row in rows) {
      if (row.item == item) {
        await showPage(row.page);
        break;
      }
    }
  }

  Future<void> _change(String cmd, [Map<String, Object?> args = const {}]) async {
    if (_opening) return;
    final book = path;
    final reply = await puente.ask(cmd, args);
    if (path != book) return;
    final changed = {
      for (final row in reply['filas'] as List)
        (row as Map)['item'] as String: BookRow.fromJson(row.cast<String, dynamic>()),
    };
    if (changed.isEmpty) return;
    rows = [for (final row in rows) changed[row.item] ?? row];
    notifyListeners();
  }

  Future<void> click(String item) => _change('fila', {'item': item});
  Future<void> setKind(String item, String kind) => _change('fila', {'item': item, 'tipo': kind});
  Future<void> shortcut(String item, String key) => _change('fila', {'item': item, 'atajo': key});
  Future<void> rename(String item, String title) => _change('renombrar', {'item': item, 'titulo': title});
  Future<void> undo() => _change('deshacer');

  Future<void> saveFields(Map<String, String> changed, {List<Object>? cover}) async {
    if (_opening) return;
    final reply = await puente.ask('datos', {'campos': changed, 'portada': ?cover});
    fields = (reply['datos'] as Map).cast<String, dynamic>();
    this.cover = reply['portada'];
    output = reply['salida'] as String? ?? output;
    status = [for (final note in reply['avisos'] as List? ?? const []) '$note'].join(' · ');
    notifyListeners();
  }

  Future<({String path, List<String> problems})> generate(String out) async {
    _oneJob();
    final request = puente.request('generar', {'salida': out});
    _startJob(request.id, 'Generando el EPUB…');
    try {
      final result = await request.reply;
      status = [for (final note in result['avisos'] as List? ?? const []) '$note'].join(' · ');
      return (path: result['ruta'] as String, problems: [for (final p in result['problemas'] as List) '$p']);
    } on EngineError {
      status = '';
      rethrow;
    } finally {
      _endJob(request.id);
    }
  }

  /// Guarda, suelta el libro y lo abre en la app Qt, que abre lo que recibe por argumento.
  Future<void> classic() async {
    final file = path!;
    final command = ((await puente.ask('clasica'))['comando'] as List).cast<String>();
    _clear();
    try {
      await _launch(command.first, [...command.skip(1), file]);
    } on ProcessException catch (error) {
      throw EngineError('El libro está guardado, pero no se pudo abrir LightScriptor clásico: ${error.message}');
    }
  }

  @override
  void dispose() {
    _disposed = true;
    _events.cancel();
    super.dispose();
  }
}
