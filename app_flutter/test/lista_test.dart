import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:lightscriptor_flutter/libro.dart';
import 'package:lightscriptor_flutter/puente.dart';
import 'package:lightscriptor_flutter/widgets/lista_capitulos.dart';
import 'package:material_ui/material_ui.dart';

import 'fakes.dart';

Future<(FakeProcess, BookModel)> showList(WidgetTester tester, List<String> said) async {
  final fake = FakeProcess({
    ...bookHandlers(),
    'fila': (args) {
      final row = sampleRows.firstWhere((r) => r['item'] == args['item']);
      return {
        'filas': [
          {...row, 'kind': args['atajo'] == 'q' || args['tipo'] == null ? 'Quitar' : args['tipo']},
        ],
      };
    },
    'renombrar': (args) {
      final row = sampleRows.firstWhere((r) => r['item'] == args['item']);
      return {
        'filas': [
          {...row, 'title': args['titulo']},
        ],
      };
    },
    'deshacer': (_) => {'filas': <Object>[]},
  });
  final book = BookModel(Puente(fake));
  await book.loadOptions();
  await book.openBook(r'C:\libros\Lunaria 1.pdf');
  await tester.pumpWidget(MaterialApp(home: Scaffold(body: ChapterList(book: book, say: said.add))));
  await tester.pump();
  return (fake, book);
}

Future<void> idle(WidgetTester tester) async {
  await tester.pump(kDoubleTapTimeout);
  await tester.pump();
  await tester.runAsync(settle); // settle() usa Future.delayed, que en FakeAsync no avanza sin runAsync
  await tester.pump();
}

void main() {
  testWidgets('columnas de la app Qt y una fila por título', (tester) async {
    await showList(tester, []);
    for (final header in ['Tipo', 'Título', 'Lectura', 'Página', '✓']) {
      expect(find.text(header), findsOneWidget);
    }
    expect(find.text('Capítulo 1: La torre'), findsOneWidget);
  });

  testWidgets('un clic en el tipo pasa al siguiente', (tester) async {
    final (fake, _) = await showList(tester, []);
    await tester.tap(find.byKey(const ValueKey('tipo-5')));
    await idle(tester);
    expect(fake.sent.last['cmd'], 'fila');
    expect(fake.sent.last['args'], {'item': '5'});
    expect(find.descendant(of: find.byKey(const ValueKey('tipo-5')), matching: find.text('Quitar')), findsOneWidget);
  });

  testWidgets('los atajos de la app Qt cambian la fila elegida', (tester) async {
    final (fake, book) = await showList(tester, []);
    await tester.tap(find.byKey(const ValueKey('titulo-5')));
    await idle(tester);
    expect(book.selected, '5');
    await tester.sendKeyEvent(LogicalKeyboardKey.keyQ);
    await idle(tester);
    expect(fake.sent.last['args'], {'item': '5', 'atajo': 'q'});
  });

  testWidgets('flechas mueven la fila elegida', (tester) async {
    final (_, book) = await showList(tester, []);
    await tester.tap(find.byKey(const ValueKey('titulo-0')));
    await idle(tester);
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await idle(tester);
    expect(book.selected, '5');
  });

  testWidgets('doble clic renombra en línea; Intro confirma', (tester) async {
    final (fake, _) = await showList(tester, []);
    final title = find.byKey(const ValueKey('titulo-9'));
    await tester.tap(title);
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(title);
    await idle(tester);
    await tester.enterText(find.byType(TextField).last, 'Interludio: la carta');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await idle(tester);
    expect(fake.sent.last['cmd'], 'renombrar');
    expect(fake.sent.last['args'], {'item': '9', 'titulo': 'Interludio: la carta'});
    expect(find.text('Interludio: la carta'), findsOneWidget);
  });

  testWidgets('Esc cancela el renombrado sin mandar nada', (tester) async {
    final (fake, _) = await showList(tester, []);
    final title = find.byKey(const ValueKey('titulo-9'));
    await tester.tap(title);
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(title);
    await idle(tester);
    final before = fake.sent.length;
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await idle(tester);
    expect(fake.sent.length, before);
    expect(find.text('Interludio'), findsOneWidget);
  });

  testWidgets('escribiendo un título, ni las letras ni Ctrl+Z son de la lista', (tester) async {
    final (fake, _) = await showList(tester, []);
    final title = find.byKey(const ValueKey('titulo-9'));
    await tester.tap(title);
    await tester.pump(const Duration(milliseconds: 50));
    await tester.tap(title);
    await idle(tester);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyC);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyZ);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await idle(tester);
    expect(fake.sent.where((r) => r['cmd'] == 'fila' || r['cmd'] == 'deshacer'), isEmpty);
  });

  testWidgets('Ctrl+Z deshace', (tester) async {
    final (fake, _) = await showList(tester, []);
    await tester.tap(find.byKey(const ValueKey('titulo-0')));
    await idle(tester);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyZ);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await idle(tester);
    expect(fake.sent.last['cmd'], 'deshacer');
  });

  testWidgets('el filtro deja solo los títulos que lo contienen', (tester) async {
    await showList(tester, []);
    await tester.enterText(find.byType(TextField).first, 'torre');
    await tester.pump();
    expect(find.text('Capítulo 1: La torre'), findsOneWidget);
    expect(find.text('Prólogo'), findsNothing);
  });

  testWidgets('un error del motor se dice, no rompe la lista', (tester) async {
    final said = <String>[];
    final (fake, _) = await showList(tester, said);
    fake.handlers['fila'] = (_) => throw FakeError('La fila 5 no admite el tipo «Ilustración».');
    await tester.tap(find.byKey(const ValueKey('tipo-5')));
    await idle(tester);
    expect(said, ['La fila 5 no admite el tipo «Ilustración».']);
  });
}
