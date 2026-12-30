"""Comparación alineada por contenido entre PDF original/referencia y PDF de salida (Fase 8, sin Qt).

Alinea páginas por contenido (palabras, tripletas e imágenes) mediante programación dinámica monótona para evitar
falsos avisos de pérdida cuando cambian las paginaciones (por ejemplo, al insertar una página al principio), expone
enlaces dudosos con corrección manual y reutiliza lnc.motor.fidelity para diferencias visuales y superposición."""

from collections import Counter
from dataclasses import dataclass, field
import math
from pathlib import Path
import re
import unicodedata

from PIL import Image, ImageOps
import pymupdf

from lnc.motor import fidelity

VERIFIED_THRESHOLD = 0.58
DUBIOUS_THRESHOLD = 0.22
GAP_PENALTY = 0.14


@dataclass
class PageAlignment:
    """Emparejamiento de una página del PDF de salida con su correspondiente en el original/referencia."""
    out_page: int | None      # 0-based en el PDF de salida (None si falta en la salida)
    orig_page: int | None     # 0-based en el PDF de referencia (None si es página insertada)
    status: str               # "verified" | "dubious" | "inserted" | "missing" | "manual"
    content_score: float      # [0.0, 1.0]
    note: str = ""

    def to_dict(self):
        return {
            "out_page": self.out_page,
            "orig_page": self.orig_page,
            "status": self.status,
            "content_score": round(self.content_score, 3),
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d):
        return cls(
            out_page=d.get("out_page"),
            orig_page=d.get("orig_page"),
            status=str(d.get("status", "dubious")),
            content_score=float(d.get("content_score", 0.0)),
            note=str(d.get("note", "")),
        )


@dataclass
class ComparisonReport:
    """Resultado completo de alinear dos PDF por contenido."""
    orig_path: str
    out_path: str
    orig_count: int
    out_count: int
    alignments: list = field(default_factory=list)  # [PageAlignment]
    missing_orig_pages: list = field(default_factory=list)
    inserted_out_pages: list = field(default_factory=list)
    dubious_links: list = field(default_factory=list)
    is_reconstructed: bool = False
    reference_label: str = ""

    def to_dict(self):
        return {
            "orig_path": self.orig_path,
            "out_path": self.out_path,
            "orig_count": self.orig_count,
            "out_count": self.out_count,
            "alignments": [a.to_dict() for a in self.alignments],
            "missing_orig_pages": list(self.missing_orig_pages),
            "inserted_out_pages": list(self.inserted_out_pages),
            "dubious_links": [a.to_dict() for a in self.dubious_links],
            "is_reconstructed": self.is_reconstructed,
            "reference_label": self.reference_label,
        }

    @classmethod
    def from_dict(cls, d):
        if not d:
            return cls("", "", 0, 0)
        return cls(
            orig_path=str(d.get("orig_path", "")),
            out_path=str(d.get("out_path", "")),
            orig_count=int(d.get("orig_count", 0)),
            out_count=int(d.get("out_count", 0)),
            alignments=[PageAlignment.from_dict(a) for a in d.get("alignments", ())],
            missing_orig_pages=list(d.get("missing_orig_pages", ())),
            inserted_out_pages=list(d.get("inserted_out_pages", ())),
            dubious_links=[PageAlignment.from_dict(a) for a in d.get("dubious_links", ())],
            is_reconstructed=bool(d.get("is_reconstructed", False)),
            reference_label=str(d.get("reference_label", "")),
        )

    def pair_for_out(self, out_page):
        for al in self.alignments:
            if al.out_page == out_page:
                return al
        return None


def describe_reference_source(source_path, explicit_ref_pdf="", reconstructed_preview=""):
    """Identifica el documento de referencia disponible y si es original exacto o reconstruido."""
    if explicit_ref_pdf and Path(explicit_ref_pdf).is_file():
        return {
            "path": str(explicit_ref_pdf),
            "kind": "user_reference",
            "label": f"PDF de referencia elegido ({Path(explicit_ref_pdf).name})",
            "is_reconstructed": False,
        }
    if source_path and Path(source_path).is_file() and str(source_path).lower().endswith(".pdf"):
        return {
            "path": str(source_path),
            "kind": "original_pdf",
            "label": f"PDF original ({Path(source_path).name})",
            "is_reconstructed": False,
        }
    if reconstructed_preview and Path(reconstructed_preview).is_file():
        return {
            "path": str(reconstructed_preview),
            "kind": "reconstructed",
            "label": "Vista de origen reconstruida (no es un PDF original exacto)",
            "is_reconstructed": True,
        }
    return {
        "path": "",
        "kind": "none",
        "label": "Sin PDF original: elige un PDF de referencia para comparar",
        "is_reconstructed": False,
    }


def _page_signature(page):
    text = unicodedata.normalize("NFKC", page.get_text("text")).casefold()
    tokens = [w for w in re.findall(r"\w+", text) if not w.isdigit()]
    words = Counter(tokens)
    shingles = set(zip(tokens, tokens[1:], tokens[2:])) if len(tokens) >= 3 else set()
    imgs = page.get_image_info()
    has_img = bool(imgs)
    thumb = fidelity.raster(page, 96) if (not words and has_img) else None
    return {
        "words": words,
        "norm": math.sqrt(sum(v * v for v in words.values())) if words else 0.0,
        "shingles": shingles,
        "has_img": has_img,
        "blank": not words and not has_img,
        "thumb": thumb,
    }


def _content_similarity(sig_a, sig_b):
    if sig_a["blank"] and sig_b["blank"]:
        return 0.45
    if sig_a["blank"] or sig_b["blank"]:
        return 0.0
    if sig_a["words"] and sig_b["words"]:
        wa, wb = sig_a["words"], sig_b["words"]
        common = set(wa) & set(wb)
        dot = sum(wa[w] * wb[w] for w in common)
        cos = dot / max(1e-9, sig_a["norm"] * sig_b["norm"])
        sa, sb = sig_a["shingles"], sig_b["shingles"]
        if sa and sb:
            sh = len(sa & sb) / max(1, len(sa | sb))
            return 0.65 * cos + 0.35 * sh
        return cos
    if sig_a["thumb"] is not None and sig_b["thumb"] is not None:
        return max(0.0, min(1.0, fidelity.similarity(sig_a["thumb"], sig_b["thumb"]) / 100.0))
    return 0.0


def align_pdf_documents(orig_path, out_path, manual_links=None, *, is_reconstructed=False, reference_label=""):
    """Alinea orig_path (referencia) y out_path (salida) priorizando correspondencias de contenido verificadas.

    manual_links: {out_page_0based: orig_page_0based | None} corrige emparejamientos manualmente.
    """
    manual = dict(manual_links or {})
    with pymupdf.open(orig_path) as orig_doc, pymupdf.open(out_path) as out_doc:
        m, n = len(orig_doc), len(out_doc)
        sig_orig = [_page_signature(orig_doc[i]) for i in range(m)]
        sig_out = [_page_signature(out_doc[j]) for j in range(n)]

    # Matriz de similitud de contenido M × N
    sim = [[_content_similarity(sig_orig[i], sig_out[j]) for j in range(n)] for i in range(m)]

    # Programación dinámica monótona (Needleman-Wunsch) para alinear secuencias de páginas con inserciones/borrados
    dp = [[0.0] * (n + 1) for _ in range(m + 1)]
    bt = [[0] * (n + 1) for _ in range(m + 1)]  # 1=match, 2=skip orig (missing), 3=skip out (inserted)
    for i in range(1, m + 1):
        dp[i][0] = dp[i - 1][0] - GAP_PENALTY
        bt[i][0] = 2
    for j in range(1, n + 1):
        dp[0][j] = dp[0][j - 1] - GAP_PENALTY
        bt[0][j] = 3

    for i in range(1, m + 1):
        for j in range(1, n + 1):
            s = sim[i - 1][j - 1]
            # Penalizar emparejar páginas con similitud casi nula para que queden como insertadas/faltantes
            match_val = dp[i - 1][j - 1] + (s if s >= DUBIOUS_THRESHOLD else -0.35)
            skip_orig = dp[i - 1][j] - GAP_PENALTY
            skip_out = dp[i][j - 1] - GAP_PENALTY
            if match_val >= skip_orig and match_val >= skip_out:
                dp[i][j], bt[i][j] = match_val, 1
            elif skip_orig >= skip_out:
                dp[i][j], bt[i][j] = skip_orig, 2
            else:
                dp[i][j], bt[i][j] = skip_out, 3

    # Reconstruir alineación automática
    auto_out_to_orig = {}
    matched_orig = set()
    i, j = m, n
    while i > 0 or j > 0:
        move = bt[i][j]
        if move == 1 and i > 0 and j > 0:
            s = sim[i - 1][j - 1]
            if s >= DUBIOUS_THRESHOLD:
                auto_out_to_orig[j - 1] = (i - 1, s)
                matched_orig.add(i - 1)
            else:
                auto_out_to_orig[j - 1] = (None, s)
            i -= 1
            j -= 1
        elif move == 2 and i > 0:
            i -= 1
        else:
            auto_out_to_orig[j - 1] = (None, 0.0)
            j -= 1

    # Aplicar correcciones manuales del usuario por encima del emparejamiento automático
    alignments = []
    used_orig = set()
    for out_idx in range(n):
        if out_idx in manual:
            target = manual[out_idx]
            if target is not None and 0 <= target < m:
                score = sim[target][out_idx]
                used_orig.add(target)
                alignments.append(PageAlignment(
                    out_page=out_idx, orig_page=target, status="manual", content_score=score,
                    note=f"Asociación manual: salida pág. {out_idx + 1} ↔ referencia pág. {target + 1} "
                         f"(contenido {score * 100:.0f} %).",
                ))
            else:
                alignments.append(PageAlignment(
                    out_page=out_idx, orig_page=None, status="manual", content_score=0.0,
                    note=f"Marcada manualmente sin página equivalente en la referencia (salida pág. {out_idx + 1}).",
                ))
            continue

        orig_idx, score = auto_out_to_orig.get(out_idx, (None, 0.0))
        if orig_idx is not None:
            used_orig.add(orig_idx)
            status = "verified" if score >= VERIFIED_THRESHOLD else "dubious"
            note = (f"Correspondencia verificada ({score * 100:.0f} % de contenido común)."
                    if status == "verified"
                    else f"Enlace dudoso ({score * 100:.0f} % de contenido común): comprueba o reasigna la página.")
            alignments.append(PageAlignment(out_page=out_idx, orig_page=orig_idx, status=status,
                                            content_score=score, note=note))
        else:
            alignments.append(PageAlignment(
                out_page=out_idx, orig_page=None, status="inserted", content_score=0.0,
                note=f"Página nueva o añadida en la salida (pág. {out_idx + 1}); no implica pérdida en las siguientes.",
            ))

    missing_orig = [idx for idx in range(m) if idx not in used_orig]
    for orig_idx in missing_orig:
        alignments.append(PageAlignment(
            out_page=None, orig_page=orig_idx, status="missing", content_score=0.0,
            note=f"Página {orig_idx + 1} de la referencia sin correspondencia en el PDF de salida.",
        ))

    inserted = [a.out_page for a in alignments if a.status == "inserted" and a.out_page is not None]
    dubious = [a for a in alignments if a.status == "dubious"]
    return ComparisonReport(
        orig_path=str(orig_path),
        out_path=str(out_path),
        orig_count=m,
        out_count=n,
        alignments=alignments,
        missing_orig_pages=missing_orig,
        inserted_out_pages=inserted,
        dubious_links=dubious,
        is_reconstructed=bool(is_reconstructed),
        reference_label=reference_label,
    )


def render_comparison_image(orig_doc, out_doc, orig_page, out_page, mode="diff", width=640):
    """Genera imagen RGB de comparación (diff en rojo, superposición, referencia o salida) usando lnc.motor.fidelity.

    Devuelve (width, height, rgb_bytes, visual_similarity_pct).
    """
    w = max(120, min(1400, int(width)))
    img_a = (fidelity.raster(orig_doc[orig_page], w)
             if orig_doc is not None and orig_page is not None and 0 <= orig_page < len(orig_doc)
             else Image.new("RGB", (w, w), "white"))
    img_b = (fidelity.raster(out_doc[out_page], w)
             if out_doc is not None and out_page is not None and 0 <= out_page < len(out_doc)
             else Image.new("RGB", (w, w), "white"))
    sim = fidelity.similarity(img_a, img_b) if (orig_page is not None and out_page is not None) else 0.0
    if mode == "diff":
        pic = ImageOps.colorize(fidelity.difference(img_a, img_b), "white", "red")
    elif mode == "overlay":
        pic = Image.blend(img_a, img_b, 0.5)
    elif mode == "orig":
        pic = img_a
    else:
        pic = img_b
    return pic.width, pic.height, pic.tobytes("raw", "RGB"), float(sim)
