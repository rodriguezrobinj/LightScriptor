"""La plantilla importada en medidas de Word: la hoja, los márgenes, las separaciones y la letra capital. Deshace las cuentas
de design.reference_word, que las pasa a las del maquetador del PDF."""
from lnc.motor.convert.fonts import line_metrics

A4, MARGIN = (11906, 16838), 1417  # y 2,5 cm, en vigésimas de punto


def _drop(row, family):
    """Lo que baja en Word la línea base de una fila respecto a donde la pone el maquetador."""
    size = row.get("size", 11)
    return line_metrics(row.get("family") or family)[0] * size - ((row.get("leading", 1.2) - 1) * size / 2 + .8 * size)


def page_of(ref):
    """((ancho, alto), {borde: margen}, si alterna los márgenes) en vigésimas de punto."""
    body = ref.get("p", {})
    if not {"paper_width", "paper_height", "left", "right", "top", "bottom"} <= body.keys():
        return A4, dict.fromkeys(("top", "right", "bottom", "left"), MARGIN), False
    width, height, size = body["paper_width"], body["paper_height"], body.get("size", 11)
    rise = line_metrics(body.get("family", ""))[0] * size
    top = body["top"] * height - rise + .8 * size
    # las líneas que caben en una página del modelo, ni una más
    bottom = (body["top"] + body["bottom"]) * height - top - (body.get("leading", 1.2) - 1) * size
    edges = {"top": top, "right": body["right"] * width, "bottom": bottom, "left": body["left"] * width}
    return (round(width * 20), round(height * 20)), {side: max(0, round(v * 20)) for side, v in edges.items()}, "even_left" in body


def spaced(ref):
    """La plantilla con las separaciones que necesita Word para que cada línea caiga donde en el modelo."""
    body = ref.get("p")
    if not body:
        return ref
    family = body.get("family", "")
    drop = {role: _drop(ref[role], family) for role in ("p", "h1", "name", "h2", "break") if role in ref}
    # name: va dentro del título, tras un salto de línea
    last, out = drop.get("name", drop.get("h1", 0)), dict(ref)
    rule = "ornament" in ref and not ref["ornament"].get("above")  # queda entre el título y el texto
    if rule:
        out["ornament"] = ref["ornament"] | {"space_after": max(0, ref["ornament"].get("space_after", 0) - drop["p"])}
    for role in ("h1", "h2", "break"):
        if role in ref:
            row = out[role] = dict(ref[role])
            before = drop["p"] - drop[role] if role != "h1" else line_metrics(family)[0] * body.get("size", 11) - .8 * body.get("size", 11) - drop[role]
            after = last - (0 if rule else drop["p"]) if role == "h1" else drop[role] - drop["p"]
            for key, shift in (("space_before", before), ("space_after", after)):
                if key in row:
                    row[key] = max(0, row[key] + shift)
    return out
