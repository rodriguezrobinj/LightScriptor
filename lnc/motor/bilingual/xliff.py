"""XLIFF 1.2, el formato que leen los programas de traducción (OmegaT, Trados, memoQ): los identificadores, las etiquetas y los estados
van y vuelven."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from lnc.util import sidefiles

from .project import APPROVED, FROM_XLIFF, LOCKED, NEW, PARA, REVIEWED

NS = "urn:oasis:names:tc:xliff:document:1.2"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
TO_STATE = {NEW: "translated", REVIEWED: "needs-review-translation", APPROVED: "signed-off", LOCKED: "final"}
FROM_STATE = {v: k for k, v in TO_STATE.items()}
CTYPES = {"i": "italic", "b": "bold", "u": "underlined"}
PIECE = re.compile(r"(</?[a-zA-Z][^<>]*>|⟦\d+⟧|\n)")
BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")  # no caben en un XML


def _q(name):
    return f"{{{NS}}}{name}"


def _fill(parent, text):
    """Escribe text con sus marcas: <i> y <b> como <g>; lo demás (un enlace, un icono, un salto de párrafo) como <x> con su equivalente."""
    stack, last, n = [parent], None, 0

    def say(piece):
        if last is None:
            stack[-1].text = (stack[-1].text or "") + piece
        else:
            last.tail = (last.tail or "") + piece
    for piece in PIECE.split(BAD.sub("", text)):
        if not piece:
            continue
        name = re.fullmatch(r"<(/?)([ibu])>", piece)
        if name and not name[1] and f"</{name[2]}>" in text:
            n += 1
            stack.append(ET.SubElement(stack[-1], _q("g"), id=str(n), ctype=CTYPES[name[2]]))
            last = None
        elif name and name[1] and len(stack) > 1 and stack[-1].get("ctype") == CTYPES[name[2]]:
            last = stack.pop()
        elif PIECE.fullmatch(piece):
            n += 1
            kind = {"\n": "x-paragraph"}.get(piece, "x-icon" if piece[0] == "⟦" else "x-tag")
            last = ET.SubElement(stack[-1], _q("x"), {"id": str(n), "ctype": kind, "equiv-text": "¶" if piece == "\n" else piece})
        else:
            say(piece)


def _read(element):
    """El texto de un <source> o <target> con sus marcas."""
    if element is None:
        return ""
    letters, out = {v: k for k, v in CTYPES.items()}, [element.text or ""]
    for child in element:
        tag = child.tag.rpartition("}")[2]
        if tag == "x":
            out.append(PARA if child.get("ctype") == "x-paragraph" else child.get("equiv-text") or "")
        elif tag == "g" and child.get("ctype") in letters:
            out.append(f"<{letters[child.get('ctype')]}>{_read(child)}</{letters[child.get('ctype')]}>")
        else:  # <mrk>, <g> de otro programa: vale lo de dentro
            out.append(_read(child))
        out.append(child.tail or "")
    return "".join(out)


def write_xliff(project, path):
    """Escribe el proyecto. Los párrafos de la traducción que no están en el original van con el original vacío."""
    ET.register_namespace("", NS)
    root = ET.Element(_q("xliff"), version="1.2")
    file = ET.SubElement(root, _q("file"), {
        "original": Path(project.source["path"]).name, "source-language": project.source["lang"], "target-language": project.target["lang"],
        "datatype": "plaintext"})
    header = ET.SubElement(file, _q("header"))
    ET.SubElement(header, _q("tool"), {"tool-id": "lightscriptor", "tool-name": "LightScriptor"})
    body, group, chapter = ET.SubElement(file, _q("body")), None, None
    for pair in project.pairs:
        if group is None or project.chapter(pair) != chapter:
            chapter = project.chapter(pair)
            group = ET.SubElement(body, _q("group"), resname=BAD.sub("", chapter) or "Inicio")
        unit = ET.SubElement(group, _q("trans-unit"), {"id": pair.id, "approved": "yes" if pair.state in (APPROVED, LOCKED) else "no",
                                                       **({"translate": "no"} if pair.state == LOCKED else {}),
                                                       "{http://www.w3.org/XML/1998/namespace}space": "preserve"})
        _fill(ET.SubElement(unit, _q("source")), project.original(pair))
        _fill(ET.SubElement(unit, _q("target"), {"state": TO_STATE[pair.state] if pair.text else "needs-translation"}), pair.text)
        for text, origin, _ in pair.history:
            other = ET.SubElement(unit, _q("alt-trans"), origin=BAD.sub("", origin))
            _fill(ET.SubElement(other, _q("target")), text)
    ET.indent(root, " ", 0) if not project.pairs else None  # con texto dentro, sangrar cambiaría los espacios
    data = ET.tostring(root, encoding="unicode", xml_declaration=False)
    sidefiles.write_text(Path(path), ('<?xml version="1.0" encoding="UTF-8"?>\n', data, "\n"))


def _parse(path):
    raw = Path(path).read_bytes()
    if b"<!DOCTYPE" in raw[:4096] or b"<!ENTITY" in raw:
        raise ValueError("El XLIFF trae definiciones propias (DOCTYPE): no se abre.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise ValueError(f"El XLIFF está dañado (línea {e.position[0]}).") from e
    if root.tag != _q("xliff") or not str(root.get("version", "")).startswith("1."):
        raise ValueError("No es un XLIFF 1.2. Si es de la versión 2, expórtalo como 1.2 en tu programa.")
    return root


def read_xliff(project, path):
    """Trae al proyecto lo cambiado fuera. Devuelve {"changed", "same", "locked", "unknown", "different"}: parejas cambiadas, iguales,
    bloqueadas que no se tocan, que no son de este proyecto, y cuyo original ya no es el mismo (tampoco se tocan)."""
    found, count = {p.id: n for n, p in enumerate(project.pairs)}, dict.fromkeys(("changed", "same", "locked", "unknown", "different"), 0)
    for unit in _parse(path).iter(_q("trans-unit")):
        n = found.get(unit.get("id"))
        if n is None:
            count["unknown"] += 1
            continue
        pair, target = project.pairs[n], unit.find(_q("target"))
        if " ".join(_read(unit.find(_q("source"))).split()) != " ".join(BAD.sub("", project.original(pair)).split()):
            count["different"] += 1
            continue
        text = PARA.join(" ".join(line.split()) for line in _read(target).split(PARA)).strip()
        state = FROM_STATE.get(target.get("state") if target is not None else None,
                               APPROVED if unit.get("approved") == "yes" else REVIEWED)
        if pair.state == LOCKED:
            count["same" if text == pair.text else "locked"] += 1
            continue
        said = text != pair.text and bool(text)
        for other in unit.findall(_q("alt-trans")):
            if other.get("origin") != "LightScriptor":
                project.offer(n, _read(other.find(_q("target"))), other.get("origin") or FROM_XLIFF)
        changed = said or state != pair.state and bool(pair.text)
        if said:
            project.put(n, text, FROM_XLIFF)
        if changed:
            pair.state = state
        count["changed" if changed else "same"] += 1
    return count
