import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:lightscriptor_flutter/main.dart';
import 'package:lightscriptor_flutter/puente.dart';
import 'package:material_ui/material_ui.dart';

import 'fakes.dart';

Future<void> idle(WidgetTester tester) async {
  for (var i = 0; i < 3; i++) {
    await tester.pump();
    await tester.runAsync(settle); // settle() usa Future.delayed, que en FakeAsync no avanza sin runAsync
  }
  await tester.pump();
}

Future<FakeProcess> startApp(WidgetTester tester, {Map<String, Handler>? extra, List<FakeProcess>? started}) async {
  tester.view.physicalSize = const Size(1600, 1000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  FakeProcess? first;
  await tester.pumpWidget(LightScriptorApp(startEngine: () async {
    final fake = FakeProcess({...bookHandlers(), ...?extra});
    // al cerrarse stdin en dispose(), el motor falso termina para no dejar pendiente el timer de close()
    fake.stdin.done.then((_) => fake.die()).catchError((Object _) {});
    first ??= fake;
    started?.add(fake);
    return Puente(fake);
  }));
  await idle(tester);
  return first!;
}

void main() {
  testWidgets('el inicio muestra los recientes y uno se abre con un clic', (tester) async {
    final fake = await startApp(tester);
    expect(find.text('Abrir libro…'), findsOneWidget);
    await tester.tap(find.text('Lunaria 1.pdf'));
    await idle(tester);
    expect(fake.sent.where((r) => r['cmd'] == 'abrir').single['args'], {'ruta': r'C:\libros\Lunaria 1.pdf'});
    expect(find.text('Generar EPUB…'), findsOneWidget);
    expect(find.text('Abrir en LightScriptor clásico'), findsOneWidget);
    expect(find.text('Capítulo 1: La torre'), findsOneWidget);
  });

  testWidgets('un libro abierto en la clásica se avisa y la app sigue en el inicio', (tester) async {
    await startApp(tester, extra: {'abrir': (_) => throw FakeError('El libro está abierto en LightScriptor clásico.')});
    await tester.tap(find.text('Lunaria 1.pdf'));
    await idle(tester);
    expect(find.text('El libro está abierto en LightScriptor clásico.'), findsOneWidget);
    expect(find.text('Generar EPUB…'), findsNothing);
  });

  testWidgets('el motor caído ofrece reiniciarlo', (tester) async {
    final started = <FakeProcess>[];
    final fake = await startApp(tester, started: started);
    fake.die();
    await idle(tester);
    expect(find.text(engineClosed), findsOneWidget);
    await tester.tap(find.text('Reiniciar el motor'));
    await idle(tester);
    expect(started, hasLength(2));
    expect(find.text('Abrir libro…'), findsOneWidget);
  });

  testWidgets('«Generar EPUB…» propone la salida del motor y enseña «EPUB listo»', (tester) async {
    final fake = await startApp(tester, extra: {
      'generar': (args) => {'ruta': args['salida'], 'problemas': ['Falta una imagen.'], 'avisos': <String>[]},
    });
    await tester.tap(find.text('Lunaria 1.pdf'));
    await idle(tester);
    await tester.tap(find.text('Generar EPUB…'));
    await idle(tester);
    expect(find.widgetWithText(TextField, r'C:\libros\El Archivista de Lunaria 1.epub'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, 'Generar'));
    await idle(tester);
    expect(fake.sent.last['args'], {'salida': r'C:\libros\El Archivista de Lunaria 1.epub'});
    expect(find.text('EPUB listo'), findsOneWidget);
    expect(find.text('Falta una imagen.'), findsOneWidget);
  });

  testWidgets('un EPUB que ya existe pide confirmación antes de reemplazarlo', (tester) async {
    final existing = await tester.runAsync(() async {
      final dir = await Directory.systemTemp.createTemp('lnepub-flutter-');
      addTearDown(() => dir.delete(recursive: true));
      return (await File('${dir.path}${Platform.pathSeparator}ya.epub').writeAsString('x')).path;
    });
    final fake = await startApp(tester, extra: {
      'generar': (args) => {'ruta': args['salida'], 'problemas': <String>[], 'avisos': <String>[]},
    });
    await tester.tap(find.text('Lunaria 1.pdf'));
    await idle(tester);
    await tester.tap(find.text('Generar EPUB…'));
    await idle(tester);
    await tester.enterText(find.byType(TextField).last, existing!);
    await tester.tap(find.widgetWithText(FilledButton, 'Generar'));
    await idle(tester);
    expect(find.textContaining('¿Reemplazarlo?'), findsOneWidget);
    await tester.tap(find.text('Cancelar'));
    await idle(tester);
    expect(fake.sent.where((r) => r['cmd'] == 'generar'), isEmpty);
  });

  testWidgets('el panel «Datos del libro» se pliega y se despliega', (tester) async {
    await startApp(tester);
    await tester.tap(find.text('Lunaria 1.pdf'));
    await idle(tester);
    expect(find.text('Volumen:'), findsOneWidget);
    await tester.tap(find.byTooltip('Datos del libro'));
    await idle(tester);
    expect(find.text('Volumen:'), findsNothing);
  });
}
