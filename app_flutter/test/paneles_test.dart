import 'package:flutter_test/flutter_test.dart';
import 'package:lightscriptor_flutter/libro.dart';
import 'package:lightscriptor_flutter/puente.dart';
import 'package:lightscriptor_flutter/widgets/datos_libro.dart';
import 'package:lightscriptor_flutter/widgets/vista_previa.dart';
import 'package:material_ui/material_ui.dart';

import 'fakes.dart';

Future<(FakeProcess, BookModel)> showPanel(WidgetTester tester, Widget Function(BookModel book) panel) async {
  final fake = FakeProcess({
    ...bookHandlers(),
    'datos': (args) => {
          'datos': {...sampleBook('')['datos'] as Map, ...(args['campos'] as Map)},
          'portada': args['portada'],
          'avisos': <String>[],
          'salida': r'C:\libros\x.epub',
        },
  });
  final book = BookModel(Puente(fake));
  await book.loadOptions();
  await book.openBook(r'C:\libros\Lunaria 1.pdf');
  await tester.pumpWidget(MaterialApp(home: Scaffold(body: panel(book))));
  await tester.pump();
  return (fake, book);
}

Future<void> idle(WidgetTester tester) async {
  await tester.pump();
  await tester.runAsync(settle); // settle() usa Future.delayed, que en FakeAsync no avanza sin runAsync
  await tester.pump();
}

void main() {
  testWidgets('◀ ▶ cambian de página y el zoom pide la página más ancha', (tester) async {
    final (fake, book) = await showPanel(tester, (book) => PagePreview(book: book, say: (_) {}));
    expect(find.text('Página 1 de 12'), findsOneWidget);
    expect(find.byTooltip('Página anterior').hitTestable(), findsOneWidget);
    await tester.tap(find.byTooltip('Página siguiente'));
    await idle(tester);
    expect(find.text('Página 2 de 12'), findsOneWidget);
    await tester.tap(find.byTooltip('Acercar'));
    await idle(tester);
    expect(fake.sent.last['args'], {'n': 2, 'ancho': 1125});
    expect(find.text('125 %'), findsOneWidget);
    expect(book.zoom, 1.25);
  });

  testWidgets('los datos se ven y un campo editado manda solo ese campo', (tester) async {
    final (fake, book) = await showPanel(tester, (book) => BookData(book: book, say: (_) {}));
    expect(find.text('Volumen:'), findsOneWidget);
    expect(find.widgetWithText(TextField, 'El Archivista de Lunaria'), findsOneWidget);
    await tester.enterText(find.widgetWithText(TextField, 'Autora Demo'), 'Otra Autora');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await idle(tester);
    expect(fake.sent.last['cmd'], 'datos');
    expect(fake.sent.last['args'], {'campos': {'author': 'Otra Autora'}});
    expect(book.fields['author'], 'Otra Autora');
  });

  testWidgets('la portada de la página mostrada usa el índice desde 0, como Qt', (tester) async {
    final (fake, _) = await showPanel(tester, (book) => BookData(book: book, say: (_) {}));
    await tester.tap(find.text('Página mostrada del original (1)'));
    await idle(tester);
    expect(fake.sent.last['args'], {'campos': <String, Object?>{}, 'portada': ['page', 0]});
    expect(find.text('Página 1 del original'), findsOneWidget);
  });

  test('describeCover', () {
    expect(describeCover(null), 'Automática');
    expect(describeCover(['page', 4]), 'Página 5 del original');
    expect(describeCover(['file', r'C:\fotos\portada final.jpg']), 'portada final.jpg');
    expect(describeCover(['image', 12]), 'Una ilustración del libro');
    expect(describeCover(['text', 'Moderno']), 'Portada con título');
  });
}
