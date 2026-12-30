"""Traducción automática del libro, párrafo a párrafo, sin interfaz: Google (gratis), DeepL o una IA.

engines y transport dicen con quién se habla y cómo; services y chat, las peticiones; machine, el glosario en los motores
que no son una IA; tasks, lo que se pide (traducir, revisar, proponer, ayudar en el editor); segments, checks y terms
miran el texto; canon trae los nombres de la serie. Un trabajo entero: context dice qué ve la IA, plan reparte y calcula,
budget y limits deciden si algo sale, runner lo ejecuta y occurrences da a cada párrafo su identidad.
Lo que las pruebas cambian se lee en su submódulo: transport._post, _get, _form y _sleep, y tasks._chat."""
from .canon import SeriesTerms, from_series
from .capabilities import PRICES_DATE, capabilities, character_price
from .checks import ARTICLES, STRUCTURE, _stem, damage, doubts, faults, quality
from .meaning import converted, hints, meaning
from .budget import Budget, Gate
from .chat import Reply, _json, _Mismatch, _parse
from .context import PROFILES, digest, profile_name, relevant_notes, relevant_terms, short_line
from .crypto import _DPAPI_UI_FORBIDDEN, _Blob, _dpapi, kept_key, protect, unprotect
from .extract import estimate as estimate_facts, extract
from .engines import AI, CHAPTER, CONTEXT, ENGINES, GATEWAY_TIP, LANG_NAMES, LANGS, VARIANTS
from .extras import (
    abort_requests,
    count_tokens,
    estimate_cost,
    export_glossary_csv,
    export_memory_tmx,
    extract_cache,
    extract_usage,
    format_usage,
    import_glossary_csv,
    import_memory_tmx,
    is_cancelled,
    register_response,
    report_usage,
    set_cancel_event,
    set_gate,
    set_usage_sink,
    unregister_response,
)
from .limits import Limiter, forget_limiters, limiter_for
from .occurrences import Place, align, flat, fresh
from .plan import Chapter, Order, Plan, Unit, build, money, summary_line
from .prompts import CHAPTER_INTRO, REVIEW_CHAPTER, _message, instructions
from .runner import Runner, Sink
from .segments import (
    CJK,
    ICON_MARK,
    LETTER,
    LIMITS,
    NOTE_WORD,
    TAG,
    _fix,
    _hide_icons,
    _show_icons,
    _split,
    batches,
    key,
    pieces,
    translated_section,
    units,
    whole,
)
from .services import DEEPL_TARGET, GOOGLE_TIP, PLUGIN, use_plugins
from .tasks import assist, attempt, models, propose, review, summarize, translate
from .terms import inconsistent, similar
from .transport import RETRIES, TranslateCancelled, TranslateError, _request, failure, retry_after
