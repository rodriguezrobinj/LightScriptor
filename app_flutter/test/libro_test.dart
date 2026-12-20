import 'dart:io';
import 'dart:ui' show Color;

import 'package:flutter_test/flutter_test.dart';
import 'package:lightscriptor_flutter/libro.dart';
import 'package:lightscriptor_flutter/puente.dart';

import 'fakes.dart';

Future<(FakeProcess, BookModel)> openSample([Map<String, Handler>? extra]) async {
  final fake = FakeProcess({...bookHandlers(), ...?extra});
  final book = BookModel(Puente(fake));
  await book.loadOptions();
  await book.openBook(r'C:\libros\Lunaria 1.pdf');
  return (fake, book);
}

void main() {
  test('abrir carga filas, datos y la primera página', () async {
    final (fake, book) = await openSample();
    expect(book.isOpen, isTrue);
    expect(book.rows.map((r) => r.title), ['Prólogo', 'Capítulo 1: La torre', 'Interludio']);
    expect(book.fields['title'], 'El Archivista de Lunaria');
    expect(book.pages, 12);
    expect(book.png, isNotNull);
    expect(fake.sent.last, containsPair('cmd', 'pagina'));
    expect(fake.sent.last['args'], {'n': 1, 'ancho': pageWidth});
    expect(book.busy, isFalse);
  });

  test('una revisión trasladada se dice en la línea de estado', () async {
    final (_, book) = await openSample({'abrir': (args) => {...sampleBook(args['ruta'] as String), 'movida': true}});
    expect(book.status, contains('La revisión se trasladó'));
  });

  test('un cambio de fila sustituye solo las filas que devuelve el motor', () async {
    final (fake, book) = await openSample({
      'fila': (_) => {
            'filas': [{...sampleRows[1], 'kind': 'Quitar'}],
          },
    });
    final untouched = book.rows[0];
    await book.click('5');
    expect(fake.sent.last, {'id': fake.sent.last['id'], 'cmd': 'fila', 'args': {'item': '5'}});
    expect(book.rows[1].kind, 'Quitar');
    expect(identical(book.rows[0], untouched), isTrue);
  });

  test('atajo, tipo, renombrar y deshacer mandan su orden', () async {
    final (fake, book) = await openSample({
      'fila': (_) => {'filas': <Object>[]},
      'renombrar': (_) => {'filas': <Object>[]},
      'deshacer': (_) => {'filas': <Object>[]},
    });
    await book.shortcut('9', 'q');
    await book.setKind('9', 'Capítulo');
    await book.rename('9', 'Interludio: la carta');
    await book.undo();
    expect([for (final r in fake.sent.skip(fake.sent.length - 4)) [r['cmd'], r['args']]], [
      ['fila', {'item': '9', 'atajo': 'q'}],
      ['fila', {'item': '9', 'tipo': 'Capítulo'}],
      ['renombrar', {'item': '9', 'titulo': 'Interludio: la carta'}],
      ['deshacer', <String, Object?>{}],
    ]);
  });

  test('el progreso del trabajo en curso se ve, y «Cancelar» manda su id', () async {
    final fake = FakeProcess({...bookHandlers(), 'cancelar': (_) => <String, Object?>{}}..remove('abrir'));
    final book = BookModel(Puente(fake));
    final opening = book.openBook(r'C:\libros\Lunaria 1.pdf');
    await settle();
    final id = fake.sent.last['id'];
    expect(book.busy, isTrue);
    fake.event({'evento': 'progreso', 'id': id, 'hecho': 40, 'total': 80});
    await settle();
    expect(book.progress, 0.5);
    await book.cancel();
    expect(fake.sent.last['cmd'], 'cancelar');
    expect(fake.sent.last['args'], {'id': id});
    fake.reply({'id': id, 'ok': false, 'error': 'Cancelado.'});
    await expectLater(opening, throwsA(isA<EngineError>()));
    expect(book.busy, isFalse);
    expect(book.progress, isNull);
  });

  test('gana la última página pedida aunque la anterior llegue tarde', () async {
    final (fake, book) = await openSample();
    fake.handlers.remove('pagina');
    final two = book.showPage(2);
    final three = book.showPage(3);
    await settle();
    final asks = fake.sent.where((r) => r['cmd'] == 'pagina').toList();
    fake.reply({'id': asks[asks.length - 1]['id'], 'ok': true, 'result': {'png': onePixelPng}});
    await three;
    final shown = book.png;
    fake.reply({'id': asks[asks.length - 2]['id'], 'ok': true, 'result': {'png': 'AAAA'}});
    await two;
    expect(book.page, 3);
    expect(identical(book.png, shown), isTrue);
  });

  test('elegir una fila lleva a su página', () async {
    final (fake, book) = await openSample();
    await book.select('9');
    expect(book.selected, '9');
    expect(book.page, 9);
    expect(fake.sent.last['args'], containsPair('n', 9));
  });

  test('abrir que falla después del candado deja la app sin libro', () async {
    final (fake, book) = await openSample();
    fake.handlers['abrir'] = (_) => throw FakeError('El PDF está dañado.');
    fake.handlers['guardar'] = (_) => throw FakeError('No hay ningún libro abierto.');
    await expectLater(book.openBook(r'C:\libros\roto.pdf'), throwsA(isA<EngineError>()));
    expect(book.isOpen, isFalse);
    expect(book.rows, isEmpty);
  });

  test('abrir que falla antes del candado conserva el libro abierto', () async {
    final (fake, book) = await openSample();
    fake.handlers['abrir'] = (_) => throw FakeError('El libro está abierto en LightScriptor clásico.');
    await expectLater(book.openBook(r'C:\libros\otro.pdf'), throwsA(isA<EngineError>()));
    expect(book.path, r'C:\libros\Lunaria 1.pdf');
    expect(book.rows, hasLength(3));
  });

  test('datos: manda solo lo cambiado y muestra lo que limpió el motor', () async {
    final (fake, book) = await openSample({
      'datos': (args) => {
            'datos': {...sampleBook('')['datos'] as Map, 'date': '2024-05-01'},
            'portada': ['page', 0],
            'avisos': ['Fecha corregida.'],
            'salida': r'C:\libros\nuevo.epub',
          },
    });
    await book.saveFields({'date': '1/5/2024'}, cover: ['page', 0]);
    expect(fake.sent.last['args'], {'campos': {'date': '1/5/2024'}, 'portada': ['page', 0]});
    expect(book.fields['date'], '2024-05-01');
    expect(book.cover, ['page', 0]);
    expect(book.output, r'C:\libros\nuevo.epub');
    expect(book.status, 'Fecha corregida.');
  });

  test('generar devuelve la ruta y los problemas de check_epub', () async {
    final (fake, book) = await openSample({
      'generar': (args) => {'ruta': args['salida'], 'problemas': ['Falta una imagen.'], 'avisos': <String>[]},
    });
    final result = await book.generate(r'C:\libros\Lunaria 1.epub');
    expect(result.path, r'C:\libros\Lunaria 1.epub');
    expect(result.problems, ['Falta una imagen.']);
    expect(book.busy, isFalse);
  });

  test('«Abrir en LightScriptor clásico» suelta el libro y lanza la app con su ruta', () async {
    final launched = <List<String>>[];
    final fake = FakeProcess({
      ...bookHandlers(),
      'clasica': (_) => {'comando': [r'C:\dist\LightScriptor\LightScriptor.exe']},
    });
    final book = BookModel(Puente(fake), launch: (exe, args) async => launched.add([exe, ...args]));
    await book.openBook(r'C:\libros\Lunaria 1.pdf');
    await book.classic();
    expect(launched.single, [r'C:\dist\LightScriptor\LightScriptor.exe', r'C:\libros\Lunaria 1.pdf']);
    expect(book.isOpen, isFalse);
  });

  test('el motor caído se apunta y apaga el trabajo en curso', () async {
    final (fake, book) = await openSample();
    fake.die();
    await settle();
    expect(book.engineDown, isTrue);
    expect(book.busy, isFalse);
  });

  test('colores de las filas según el tema; el capítulo usa el del texto', () async {
    final (_, book) = await openSample();
    expect(book.colorFor('Quitar', false), const Color(0xFF737373));
    expect(book.colorFor('Quitar', true), const Color(0xFF96969E));
    expect(book.colorFor('Capítulo', false), isNull);
    expect(book.colorFor('Desconocido', false), isNull);
  });

  test('abrir que falla con el libro sin poder guardarse conserva el libro abierto', () async {
    final (fake, book) = await openSample();
    fake.handlers['abrir'] = (_) => throw FakeError('No se encuentra el archivo:\nC:\\x.pdf');
    fake.handlers['guardar'] = (_) => throw FakeError('No se pudo guardar: acceso denegado.');
    await expectLater(book.openBook(r'C:\x.pdf'), throwsA(isA<EngineError>()));
    expect(book.isOpen, isTrue);
  });

  test('generar mientras se abre otro libro se rechaza y no pierde el trabajo en curso', () async {
    final fake = FakeProcess({...bookHandlers()}..remove('abrir'));
    final book = BookModel(Puente(fake));
    final opening = book.openBook(r'C:\libros\Lunaria 1.pdf');
    await settle();
    final id = book.jobId;
    await expectLater(book.generate(r'C:\libros\x.epub'), throwsA(isA<EngineError>()));
    expect(fake.sent.where((r) => r['cmd'] == 'generar'), isEmpty);
    expect(book.jobId, id);
    fake.reply({'id': id, 'ok': true, 'result': sampleBook(r'C:\libros\Lunaria 1.pdf')});
    await opening;
  });

  test('si la app clásica no arranca, se avisa', () async {
    final fake = FakeProcess({
      ...bookHandlers(),
      'clasica': (_) => {'comando': [r'C:\no\existe.exe']},
    });
    final book = BookModel(Puente(fake), launch: (exe, args) async => throw const ProcessException('x', [], 'no está'));
    await book.openBook(r'C:\libros\Lunaria 1.pdf');
    await expectLater(book.classic(),
        throwsA(isA<EngineError>().having((e) => e.message, 'message', contains('no se pudo abrir LightScriptor clásico'))));
  });
}
