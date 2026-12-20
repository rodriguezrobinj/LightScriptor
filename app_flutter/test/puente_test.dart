import 'package:flutter_test/flutter_test.dart';
import 'package:lightscriptor_flutter/puente.dart';

import 'fakes.dart';

void main() {
  test('las respuestas llegan por id aunque vengan fuera de orden', () async {
    final fake = FakeProcess();
    final puente = Puente(fake);
    final first = puente.ask('pagina', {'n': 1});
    final second = puente.ask('pagina', {'n': 2});
    await settle();
    fake.reply({'id': fake.sent[1]['id'], 'ok': true, 'result': {'png': 'b'}});
    fake.reply({'id': fake.sent[0]['id'], 'ok': true, 'result': {'png': 'a'}});
    expect((await first)['png'], 'a');
    expect((await second)['png'], 'b');
    expect(fake.sent[0], {'id': fake.sent[0]['id'], 'cmd': 'pagina', 'args': {'n': 1}});
  });

  test('un error del motor llega como EngineError con su texto', () async {
    final fake = FakeProcess({'abrir': (_) => throw FakeError('El libro está abierto en LightScriptor clásico.')});
    final puente = Puente(fake);
    await expectLater(puente.ask('abrir', {'ruta': 'x.pdf'}),
        throwsA(isA<EngineError>().having((e) => e.message, 'message', 'El libro está abierto en LightScriptor clásico.')));
  });

  test('los eventos van al stream y no a las respuestas', () async {
    final fake = FakeProcess();
    final puente = Puente(fake);
    final events = <Map<String, dynamic>>[];
    puente.events.listen(events.add);
    final reply = puente.ask('abrir', {'ruta': 'x.pdf'});
    await settle();
    fake.event({'evento': 'progreso', 'id': fake.sent[0]['id'], 'hecho': 40, 'total': 312});
    fake.reply({'id': fake.sent[0]['id'], 'ok': true, 'result': {'paginas': 3}});
    expect((await reply)['paginas'], 3);
    expect(events.single['hecho'], 40);
  });

  test('si el motor muere, lo pendiente y lo que venga falla con «El motor se cerró.»', () async {
    final fake = FakeProcess();
    final puente = Puente(fake);
    final events = <Map<String, dynamic>>[];
    puente.events.listen(events.add);
    final pending = puente.ask('abrir', {'ruta': 'x.pdf'});
    await settle();
    fake.die();
    await expectLater(pending, throwsA(isA<EngineError>().having((e) => e.message, 'message', engineClosed)));
    await expectLater(puente.ask('pagina'), throwsA(isA<EngineError>()));
    expect(puente.alive, isFalse);
    expect(events.last, {'evento': 'cerrado'});
  });

  test('ida y vuelta en UTF-8: tildes, eñes y espacios', () async {
    final fake = FakeProcess({'abrir': (args) => {'ruta': args['ruta']}});
    final puente = Puente(fake);
    final reply = await puente.ask('abrir', {'ruta': r'C:\Mis libros\canción ñ.pdf'});
    expect(reply['ruta'], r'C:\Mis libros\canción ñ.pdf');
  });

  test('una línea que no es JSON se ignora y el motor sigue', () async {
    final fake = FakeProcess({'guardar': (_) => <String, Object?>{}});
    final puente = Puente(fake);
    fake.reply({'basura': true});
    expect(await puente.ask('guardar'), isEmpty);
    expect(puente.alive, isTrue);
  });

  test('close cierra stdin y espera al motor', () async {
    final fake = FakeProcess();
    final puente = Puente(fake);
    final closing = puente.close();
    await settle();
    expect(fake.stdinClosed, isTrue);
    fake.die();
    await closing;
  });

  test('command: el motor junto a la carpeta flutter, o el Python del repositorio', () {
    final shipped = Puente.command(r'C:\dist\LightScriptor\flutter\LightScriptor Flutter.exe',
        {r'C:\dist\LightScriptor\LightScriptor.exe'}.contains)!;
    expect(shipped.exe, r'C:\dist\LightScriptor\LightScriptor.exe');
    expect(shipped.args, ['--puente']);
    expect(shipped.dir, isNull);
    final dev = Puente.command(r'C:\repo con espacio\app_flutter\build\windows\x64\runner\Debug\LightScriptor Flutter.exe',
        {r'C:\repo con espacio\lnc\puente\__init__.py'}.contains)!;
    expect(dev.exe, r'C:\repo con espacio\.venv\Scripts\python.exe');
    expect(dev.args, ['-m', 'lnc.puente']);
    expect(dev.dir, r'C:\repo con espacio');
    expect(Puente.command(r'C:\otro\x.exe', (_) => false), isNull);
  });

  test('una respuesta escrita justo antes de salir no se pierde', () async {
    final fake = FakeProcess();
    final puente = Puente(fake);
    final reply = puente.ask('guardar');
    await settle();
    fake.exitOnly();
    fake.reply({'id': fake.sent.single['id'], 'ok': true, 'result': {'guardado': true}});
    expect((await reply)['guardado'], isTrue);
  });
}
