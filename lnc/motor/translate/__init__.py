"""Traducción automática del libro, párrafo a párrafo, sin interfaz: Google (gratis), DeepL o una IA.

engines y transport dicen con quién se habla y cómo; services y chat, las peticiones; machine, el glosario en los motores
que no son una IA; tasks, lo que se pide (traducir, revisar, proponer, ayudar en el editor); segments, checks y terms
miran el texto; canon trae los nombres de la serie.
Lo que las pruebas cambian se lee en su submódulo: transport._post, _get, _form y _sleep, y tasks._chat."""
from .canon import SeriesTerms, from_series
from .checks import ARTICLES, STRUCTURE, _stem, doubts, faults, quality
from .chat import _json, _Mismatch, _parse
from .crypto import _DPAPI_UI_FORBIDDEN, _Blob, _dpapi, kept_key, protect, unprotect
from .engines import AI, CHAPTER, CONTEXT, ENGINES, GATEWAY_TIP, LANG_NAMES, LANGS, VARIANTS
from .extras import (
    abort_requests,
    estimate_cost,
    export_glossary_csv,
    export_memory_tmx,
    extract_usage,
    format_usage,
    import_glossary_csv,
    import_memory_tmx,
    is_cancelled,
    register_response,
    report_usage,
    set_cancel_event,
    set_usage_sink,
    unregister_response,
)
from .prompts import CHAPTER_INTRO, _message, instructions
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
    translated_section,
    units,
)
from .services import DEEPL_TARGET, GOOGLE_TIP
from .tasks import REVIEW_CHAPTER, assist, models, propose, review, translate
from .terms import inconsistent, similar
from .transport import RETRIES, TranslateCancelled, TranslateError, _request
