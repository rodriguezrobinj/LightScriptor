"""La biblia de serie: personajes, términos y hechos de los tomos, con su procedencia. Une las fichas y el glosario de traducción
con los hechos fechados; al traductor solo pasan los hechos compartidos y confirmados de tomos anteriores."""
import csv
import io
import json
import re
import unicodedata
from pathlib import Path

from lnc.util import sidefiles

from .canon import notes_of
from .cards import LOCKED, PROPOSED, aliases, clean_cards
from .files import path_key
from .model import volume_number

KINDS = ("Suceso", "Personaje", "Relación", "Lugar", "Organización", "Habilidad", "Objeto", "Decisión editorial", "Terminología")
REJECTED = "rechazada"  # se guarda para no volver a proponerlo
STATES = {"": "Confirmado", PROPOSED: "Propuesto", REJECTED: "Rechazado", LOCKED: "Bloqueado"}
FACT, PERSON, TERM = "hecho", "personaje", "término"
EARLIER, NOW, LATER, UNKNOWN = "anterior", "actual", "posterior", "sin orden"
FIELDS = (("subject", 100), ("chapter", 160), ("fact", 500), ("aliases", 200), ("fragment", 300),
          # con quién es la relación; qué se sabe del personaje («edad») y cuánto vale; y cuándo pasa en la historia
          ("other", 100), ("attribute", 40), ("value", 120), ("moment", 60))
MANY = 12  # hechos por petición
# Lo que lleva un nombre compuesto y no es de nadie: «Kaito de Lunaria», «la princesa Elise»
COMMON = frozenset("de del la las el los y e von van der den le di da dos das san santa don doña señor señora rey reina príncipe princesa "
                   "lord lady sir the of and king queen prince princess master maestro maestra capitán capitana doctor doctora".split())
# Lo que en japonés va pegado detrás de un nombre sin ser parte de él
HONORIFICS = ("様", "殿", "君", "氏", "嬢", "卿", "先生", "先輩", "陛下", "殿下", "閣下", "達", "等", "王子", "王女", "姫", "師匠", "隊長", "団長",
              "部長", "会長", "将軍", "兄", "姉")
# Detrás de un nombre de una o dos letras en hiragana: «りんは» es Rin; «りんご», una manzana
PARTICLES = ("は", "が", "を", "に", "の", "も", "へ", "や", "さん", "ちゃん", "くん", "さま", "たち", "って", "です", "だ")
SIGNS = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "‐": "-", "‑": "-", "＝": "・", "=": "・", "\xad": None, "\u200b": None, "\u2060": None})


def clean(entries):
    result = []
    for raw in entries if isinstance(entries, list) else ():
        if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
            continue
        row = {k: " ".join(raw[k].split())[:limit] if isinstance(raw.get(k), str) else "" for k, limit in FIELDS}
        if row["subject"] and row["fact"]:
            row = {k: v for k, v in row.items() if v or k in ("subject", "chapter", "fact")}
            if raw.get("state") in (PROPOSED, REJECTED):
                row["state"] = raw["state"]
            if raw.get("meant") is True:  # contradice a otro a propósito: es un cambio de la historia
                row["meant"] = True
            result.append(dict(row, kind=raw["kind"], share=raw.get("share") is True))
    return result


def _script(char):
    """La escritura de una letra: dos seguidas de la misma son la misma palabra. "" si no es letra ni cifra."""
    if not char or not char.isalnum() and char != "ー":
        return ""
    if "぀" <= char <= "ゟ":
        return "hiragana"
    if "゠" <= char <= "ヿ" or "ㇰ" <= char <= "ㇿ":
        return "katakana"
    if "㐀" <= char <= "鿿" or char == "々" or char >= "\U00020000":
        return "kanji"
    return "hangul" if "가" <= char <= "힣" else "letras"


def _even(text, cased=False):
    """Un texto para buscar nombres: las letras compuestas, los apóstrofos y guiones de cada teclado y los saltos de línea, iguales."""
    text = " ".join(unicodedata.normalize("NFKC", text).translate(SIGNS).split())
    return text if cased else text.casefold()


def _someone_else(text, start, end, own):
    """¿El nombre suelto de text[start:end] va con otro apellido o con otro nombre? «Ana Mariana» no es «Ana María», ni «Kenji Tanaka»,
    «Kaito Tanaka». own: las palabras del nombre completo."""
    if end - start > 1 and text[start:end].isupper():  # un grito: ahí todo va en mayúsculas
        return False
    after = re.match(r" (\w+)", text[end:end + 40])
    before = re.search(r"[\w,;] (\w+) $", text[max(0, start - 60):start])  # tras un punto, la mayúscula no dice nada
    return any(m and m[1][0].isupper() and m[1].casefold() not in own | COMMON for m in (after, before))


def appears(name, text):
    """name sale en text como palabra suya: «Ana» no está en «Anatomía», ni 空 en 空気. En chino no hay cómo saber dónde acaba una
    palabra: valen dos letras seguidas o más."""
    return bool(_places(_even(name), _even(text)))


def _places(name, text):
    """Dónde sale name como palabra en text, los dos ya pasados por _even: [(inicio, fin)]."""
    found = []
    if not name:
        return found
    if (at := text.find(name)) < 0:
        return found
    japanese = any("぀" <= c <= "ヿ" for c in text)
    first, last = _script(name[0]), _script(name[-1])
    while at >= 0:
        end = at + len(name)
        before, after = _script(text[at - 1:at]), _script(text[end:end + 1])
        if "kanji" in (first, last) and not japanese:
            free = len(name) > 1 or not (before or after)
        else:
            # detrás de un nombre en hiragana o hangul va su partícula, pegada
            free = (not first or first != before or first == "hiragana" and len(name) > 2) and (not last or last != after or last == "hangul" or
                                                       (last == "hiragana" and (len(name) > 2 or text.startswith(PARTICLES, end))) or
                                                       (last == "kanji" and text.startswith(HONORIFICS, end)))
        if free:
            found.append((at, end))
        at = text.find(name, at + 1)
    return found


def _present(rows, text):
    """Los nombres de rows que salen en text, como los da _even. «Ana» no cuenta donde pone «Ana María» si ese es otro nombre de la
    biblia, y de «Kaito Tanaka» vale también «Kaito» o «Tanaka» si no es de nadie más."""
    cased, text, whose = _even(text, cased=True), _even(text), {}
    cased = cased if len(cased) == len(text) else text  # «ß» se alarga al pasarla a minúsculas: sin las mayúsculas, como antes
    for row in rows:
        for name in _names(row):
            whose.setdefault(_even(name), set()).add(row["subject"].casefold())
    parts = {}
    for row in rows:
        words = _even(row["subject"]).replace("・", " ").split()
        if row["kind"] in ("Personaje", "Relación") and len(words) > 1:
            for word in words:
                if len(word) > 2 or _script(word[0]) in ("kanji", "katakana", "hangul"):
                    parts.setdefault(word, set()).add(row["subject"].casefold())
    taken, found = [], set()
    for name in sorted(whose, key=len, reverse=True):
        spots = [(a, b) for a, b in _places(name, text) if not any(x <= a and b <= y for x, y in taken)]
        taken += spots
        if spots:
            found.add(name)
    for word, people in parts.items():
        if len(people) == 1 and word not in whose and word not in COMMON:
            person = next(iter(people))
            own = set(_even(person).replace("・", " ").split())
            if any(not any(x <= a and b <= y for x, y in taken) and not _someone_else(cased, a, b, own) for a, b in _places(word, text)):
                found.add(person)
    return found


def _names(row):
    return [row["subject"], *aliases(row)]


def earlier(record, path, volume):
    """[(tomo, hecho)] de los tomos numerados antes de este. De uno sin número no se sabe si va antes: no entra."""
    number = volume_number(volume)
    if record is None or number is None:
        return []
    rows = []
    for ref in sorted(record.volumes, key=lambda v: v.number or 0):
        if ref.number is None or ref.number >= number or path_key(ref.path) == path_key(path):
            continue
        data = record.digests.get(path_key(ref.path), {})
        if volume_number(data.get("volume", "")) == ref.number:
            rows.extend((ref.volume, item) for item in clean(data.get("timeline")))
    return rows


def context(rows, text):
    """Lo que dice de cada tema el tomo más reciente que habla de él, solo si el tema sale en el fragmento. Dentro de un tomo no
    se sabe qué hecho va después: entran todos."""
    rows = [(volume, row) for volume, row in rows if row["share"] and not row.get("state")]
    latest, out, here = {}, [], _present([row for _, row in rows], text)
    for volume, row in reversed(rows):
        key = row["kind"], row["subject"].casefold()
        if latest.setdefault(key, volume_number(volume)) == volume_number(volume) and (
                here & {row["subject"].casefold(), *map(_even, _names(row))}):
            out.append(f"{row['subject']}: {row['kind']} (tomo {volume}) · {row['fact']}")
    return tuple(dict.fromkeys(out))[:MANY]


def rows_of(volume, when, vocab, timeline):
    """Todo lo que un tomo sabe, con una misma forma. source dice de dónde sale; at, su sitio en timeline si es un hecho."""
    cards = clean_cards(vocab.get("tr_cards"))
    made = {"volume": volume, "when": when, "chapter": "", "fragment": "", "aliases": "", "share": True, "state": "", "at": None,
            "other": "", "attribute": "", "value": "", "moment": ""}
    people = dict(notes_of(vocab.get("tr_notes") or ""))
    out = []
    for name in dict.fromkeys([*people, *cards.get("people", {})]):
        card = cards.get("people", {}).get(name, {})
        told = [card.get("gender"), card.get("manner") and f"trato: {card['manner']}", people.get(name)]
        same = dict(made, source=PERSON, subject=name, aliases=card.get("aliases", ""), state=card.get("state", ""))
        if any(told) or not card.get("relations"):
            out.append(dict(same, kind="Personaje", fact="; ".join(filter(None, told))))
        if card.get("relations"):
            out.append(dict(same, kind="Relación", fact=card["relations"]))
    known = {k.casefold(): k for k in KINDS}
    for source, target in vocab.get("tr_glossary") or ():
        card = cards.get("terms", {}).get(source.strip(), {})
        kind = card.get("kind", "")
        out.append(dict(made, source=TERM, subject=source, kind=known.get(kind.casefold(), "Terminología"), aliases=card.get("aliases", ""),
                        fact=target if kind.casefold() in known or not kind else f"{target} ({kind})", state=card.get("state", "")))
    return out + [{**made, "source": FACT, **row, "at": n} for n, row in enumerate(clean(timeline))]


def everything(record, path, volume, vocab, timeline):
    """Las filas de este tomo y las de los demás de la serie, cada una con su tomo y si va antes, después o no se sabe."""
    number, out = volume_number(volume), []
    for ref in record.volumes if record else ():
        data = record.digests.get(path_key(ref.path))
        if data is None or path_key(ref.path) == path_key(path):
            continue
        sure = None not in (number, ref.number) and number != ref.number and volume_number(data.get("volume", "")) == ref.number
        when = UNKNOWN if not sure else EARLIER if ref.number < number else LATER
        out += [(ref.number if ref.number is not None else 1e9, row)
                for row in rows_of(ref.volume or ref.label, when, data["vocab"], data.get("timeline"))]
    mine = [(number if number is not None else 1e9, row) for row in rows_of(volume or "actual", NOW, vocab, timeline)]
    return [row for _, row in sorted(out + mine, key=lambda p: p[0])]


def find(rows, query="", kind="", state=None, *, text=None, later=False):
    """Las filas que cumplen el filtro. text: solo lo que sale en ese texto. later: también los tomos posteriores y los que no se
    sabe si lo son, que cuentan lo que aún no ha pasado."""
    words = _bare(query).split()
    return [r for r in rows if (later or r["when"] in (EARLIER, NOW)) and (not kind or r["kind"] == kind)
            and (state is None or r["state"] == state)
            and all(w in _bare(" ".join((r["kind"], r["subject"], r["aliases"], r["fact"], r["chapter"], r["fragment"], r["other"], f"tomo {r['volume']}")))
                    for w in words)
            and (text is None or any(appears(n, text) for n in _names(r) + [r["fact"]] * (r["source"] == TERM)))]


def _bare(text):
    """En minúsculas y sin tildes, para buscar; los signos japoneses (が, パ) no pierden los suyos."""
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not "̀" <= c <= "ͯ")


def card_of(vocab, source, name):
    """(texto, ficha) de un personaje o término del tomo: su nota o su traducción, y lo demás."""
    part = "people" if source == PERSON else "terms"
    text = dict(notes_of(vocab["tr_notes"]) if source == PERSON else vocab["tr_glossary"]).get(name, "")
    return text, clean_cards(vocab["tr_cards"]).get(part, {}).get(name, {})


def put_card(vocab, source, name, text, card, old=""):
    """Escribe la ficha de name (su nota o traducción es text) en el sitio de old, y devuelve el vocab nuevo. Sin name, la quita."""
    vocab = {**vocab, "tr_glossary": [list(p) for p in vocab["tr_glossary"]], "tr_cards": clean_cards(vocab["tr_cards"])}
    if source == TERM:
        rows, names, new = vocab["tr_glossary"], [a for a, _ in vocab["tr_glossary"]], [name, text]
    else:
        rows = vocab["tr_notes"].splitlines()
        names, new = [dict(notes_of(line)) and notes_of(line)[0][0] for line in rows], f"{name}: {text}"
    for n in reversed([n for n, was in enumerate(names) if was and was in (old, name)]):
        at = n
        del rows[n]
    if name and text:
        rows.insert(at if old in names or name in names else len(rows), new)
    if source == PERSON:
        vocab["tr_notes"] = "\n".join(rows)
    cards = vocab["tr_cards"].setdefault("people" if source == PERSON else "terms", {})
    cards.pop(old, None)
    if name:
        cards[name] = card
    vocab["tr_cards"] = clean_cards(vocab["tr_cards"])
    return vocab


def decide(vocab, timeline, row, yes):
    """Confirma o rechaza una fila de este tomo; devuelve (vocab, timeline). Una ficha rechazada se quita; un hecho se guarda como
    rechazado, para no proponerlo otra vez."""
    timeline = clean(timeline)
    if row["source"] == FACT:
        fact = {k: v for k, v in timeline[row["at"]].items() if k != "state"}
        timeline[row["at"]] = fact if yes else fact | {"state": REJECTED, "share": False}
        return vocab, timeline
    name = row["subject"]
    text, card = card_of(vocab, row["source"], name)
    return put_card(vocab, row["source"], name if yes else "", text, {k: v for k, v in card.items() if k != "state"}, name), timeline


HEADINGS = (("volume", "Tomo"), ("chapter", "Capítulo"), ("kind", "Categoría"), ("subject", "Nombre o término"), ("aliases", "Otros nombres"),
            ("fact", "Hecho o traducción"), ("other", "Con quién"), ("attribute", "Atributo"), ("value", "Valor"), ("moment", "Cuándo"), ("fragment", "Fragmento"), ("state", "Estado"), ("share", "Compartido"))


def export(rows, path, title, *, private=False):
    """Escribe las filas en path (.md, .csv o .json). Sin private, los hechos privados y los rechazados se quedan fuera. Devuelve
    cuántas salieron."""
    path = Path(path)
    rows = [{**{k: r[k] for k, _ in HEADINGS}, "state": STATES[r["state"]]} for r in rows
            if private or r["share"] and r["state"] != REJECTED]
    if path.suffix.lower() == ".json":
        text = json.dumps({"format": "lightscriptor-bible-1", "series": title, "rows": rows}, ensure_ascii=False, indent=1)
    elif path.suffix.lower() == ".csv":
        out = io.StringIO()
        sheet = csv.writer(out, lineterminator="\n")
        sheet.writerow(name for _, name in HEADINGS)
        # Excel ejecuta como fórmula lo que empieza por uno de estos signos
        sheet.writerows([("Sí" if v else "No") if isinstance(v, bool) else "'" + v if v[:1] in "=+-@\t" and v else v for v in r.values()]
                        for r in rows)
        text = "\ufeff" + out.getvalue()
    else:
        lines = [f"# Biblia de serie: {title}"]
        for kind in KINDS:
            some = [r for r in rows if r["kind"] == kind]
            lines += ["", f"## {kind}", ""] if some else []
            for r in some:
                where = ", ".join(filter(None, [f"tomo {r['volume']}", r["chapter"], r["state"].lower() if r["state"] != "Confirmado" else ""]))
                lines.append(f"- **{r['subject']}**{' (' + r['aliases'] + ')' if r['aliases'] else ''}: {r['fact']} — {where}")
                lines += [f"  > {r['fragment']}"] if r["fragment"] else []
        text = "\n".join(lines) + "\n"
    sidefiles.write_text(path, (text,))
    return len(rows)
