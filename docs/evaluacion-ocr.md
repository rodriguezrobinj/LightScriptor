# Evaluación de motores de OCR y de preparación de imagen

Medido el 2026-12-29 en un portátil de 4 hilos, sin tarjeta gráfica dedicada. Hojas sintéticas a 250 ppp, con la hoja torcida 1,3° y la sombra del lomo a un lado. CER: errores por letra. WER: errores por palabra. Las hojas y la medida están en `tests/test_ocr.py`.

## Preparación de la imagen

| Hoja | Preparación | Tiempo | CER | WER |
|---|---|---|---|---|
| 1 columna | ninguna | 7 ms | 1,000 | 1,000 |
| 1 columna | Pillow (la de la aplicación) | 846 ms | 0,000 | 0,000 |
| 1 columna | OpenCV 5 | 382 ms | 0,000 | 0,000 |
| 2 columnas | Pillow (la de la aplicación) | 685 ms | 0,000 | 0,000 |
| 2 columnas | OpenCV 5 | 337 ms | 0,000 | 0,000 |

OpenCV ahorra medio segundo por hoja y lee lo mismo. Con NumPy ocupa 187 MB instalado. Por eso la aplicación usa Pillow.

## Motores

| Motor | Tamaño | Resultado |
|---|---|---|
| Tesseract, el de MuPDF | 2 a 4 MB por idioma | Es el que usa la aplicación. Español a dos columnas: CER 0,000. Japonés vertical: CER 0,037 |
| PaddleOCR | PaddlePaddle y sus modelos, cientos de MB | Sin medir: el encargo no permite descargar modelos grandes sin permiso |
| Manga OCR | PyTorch y un modelo de unos 400 MB | Sin medir, por lo mismo. Lee bocadillos sueltos, no hojas |

PaddleOCR y Manga OCR se pueden añadir como complemento de OCR sin cambiar la aplicación (ver `docs/complementos.md`).

## Lo que conviene saber

- MuPDF no da la confianza de Tesseract. La columna «Fiable» es una estimación: cada zona se lee dos veces, a dos tamaños, y vale la parte del renglón en que coinciden. Un error que se repite en las dos lecturas sale como fiable.
- La escritura vertical se lee girando la hoja: Tesseract entrena esos modelos con los renglones tumbados.
- La curva del lomo se mide igual en toda la altura de la hoja.
- No hay diferencia entre procesador y tarjeta gráfica: Tesseract solo usa el procesador.
