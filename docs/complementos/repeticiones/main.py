"""Complemento de ejemplo «analyse»: párrafos seguidos que empiezan por la misma palabra."""
import json
import re
import sys

LEAST = 3


def look(paragraphs):
    issues, run, last = [], [], None

    def close():
        if len(run) >= LEAST:
            issues.append({"id": run[0], "level": "Menor", "title": f"{len(run)} párrafos seguidos empiezan por «{last}»",
                           "problem": "El mismo principio tantas veces se nota al leer.", "solution": "Cambia el arranque de alguno."})
    for p in paragraphs:
        word = re.search(r"\w+", re.sub(r"<[^>]+>", "", p["text"]))
        first = word.group().lower() if word and p["kind"] == "p" else None
        if first is None or first != last:
            close()
            run = []
        run.append(p["id"])
        last = first
    if last is not None:
        close()
    return issues


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        request = json.load(f)
    found = {"message": "Listo para buscar principios repetidos."} if request.get("probe") else {
        "issues": look(request["document"]["paragraphs"])}
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(found, f, ensure_ascii=False)
